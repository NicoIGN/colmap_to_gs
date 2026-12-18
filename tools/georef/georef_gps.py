#!/usr/bin/env python3
"""Géoréférencer un sparse SfM en ENU local, à partir de deux sources.

Sans --positions : recalage sur les GPS EXIF des panoramas (projection équirectangulaire ou perspective).
Avec --positions : recalage sur un fichier de positions métriques `image X Y Z` (SFM_SP_POSITIONS),
écrit dans son en-tête `# origin_lat/lon/alt`. Sortie : sparse recalé, gauge.txt (positions seulement)
et georef_stats.json, lisibles comme un géoréférencement GPS.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import numpy as np
from pyproj import Geod
import pycolmap
from PIL import Image
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parent))
from georef_colmap_from_gpx import (apply_sim, enu_rotation, geodetic_to_ecef,
                                    projection_reference, robust_sim3)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prepare"))
from prepare_images import _gps_coordinate
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sfm" / "spirula"))
from gps_to_metric_positions import read_header_crs, read_header_origin, to_local_enu, write_gauge
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs" / "python"))
from crs import epsg_code  # noqa: E402


class InsufficientGeometryError(ValueError):
    pass


def _xmp_dms(value, positive, negative):
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?),(\d+(?:\.\d+)?)([A-Z])\s*", value)
    if not match or match.group(3) not in (positive, negative):
        raise ValueError(f"Coordonnée XMP GPS invalide : {value}")
    coordinate = float(match.group(1)) + float(match.group(2)) / 60
    return -coordinate if match.group(3) == negative else coordinate


def xmp_gps(path):
    """GPS du sidecar `<image>.xmp` (exif:GPSLatitude/Longitude/Altitude, ISO 16684-1), sinon None."""
    sidecar = path.with_name(path.name + ".xmp")
    if not sidecar.is_file():
        return None, None, None
    text = sidecar.read_text(encoding="utf-8", errors="replace")

    def attribute(name):
        match = re.search(rf'exif:{name}="([^"]*)"', text)
        return match.group(1) if match else None

    latitude, longitude = attribute("GPSLatitude"), attribute("GPSLongitude")
    if latitude is None or longitude is None:
        return None, None, None
    altitude = None
    if attribute("GPSAltitude") is not None:
        numerator, _, denominator = attribute("GPSAltitude").partition("/")
        altitude = float(numerator) / float(denominator or 1)
        if attribute("GPSAltitudeRef") == "1":
            altitude = -altitude
    return _xmp_dms(latitude, "N", "S"), _xmp_dms(longitude, "E", "W"), altitude


def image_gps(path, diagnostics=None):
    with Image.open(path) as image:
        gps = image.getexif().get_ifd(0x8825)

    lat = _gps_coordinate(gps, 1, 2, "N", "S", 90)
    lon = _gps_coordinate(gps, 3, 4, "E", "W", 180)

    if lat is None or lon is None:
        xmp = xmp_gps(path)
        xmp_lat, xmp_lon, xmp_altitude = xmp

        if xmp_lat is not None and xmp_lon is not None:
            if diagnostics is not None:
                diagnostics["xmp"] += 1
            return xmp_lat, xmp_lon, xmp_altitude

        if diagnostics is not None:
            diagnostics["absent"] += 1
        return None, None, None

    altitude = None
    try:
        value = float(gps[6])
        ref = gps.get(5, 0)
        if isinstance(ref, bytes):
            ref = int.from_bytes(ref, "big")
        if math.isfinite(value) and ref in (0, 1):
            altitude = -value if ref == 1 else value
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass

    if diagnostics is not None:
        diagnostics["exif"] += 1

    return lat, lon, altitude


def positions(projection, metadata_dir=None):
    root = Path(projection["source"])
    result = {}

    diagnostics = {
        "exif": 0,
        "xmp": 0,
        "absent": 0,
    }

    metadata_used = 0
    missing_coordinates = []
    missing_altitude = []

    for entry in projection["images"]:
        name = entry["name"]
        lat, lon, altitude = image_gps(root / name, diagnostics)
        if lat is None or lon is None:
            print(f"[GPS][DEBUG] {name} : coordonnées absentes EXIF/XMP", flush=True)
            
        if metadata_dir:
            path = metadata_dir / (Path(name).stem + ".json")
            if not path.is_file():
                raise ValueError(f"Métadonnées GPS absentes : {path}")

            data = json.loads(path.read_text())
            geometry = data.get("feature", {}).get("geometry", {})
            coordinates = geometry.get("coordinates", [])

            if geometry.get("type") == "Point" and len(coordinates) >= 2:
                lon, lat = coordinates[:2]
                metadata_used += 1

                if len(coordinates) >= 3 and coordinates[2] is not None:
                    altitude = coordinates[2]

                print(
                    f"[GPS][DEBUG] {name} : coordonnées JSON utilisées "
                    f"(lat={lat}, lon={lon}, altitude={altitude})",
                    flush=True
                )
            else:
                print(
                    f"[GPS][DEBUG] {name} : JSON sans géométrie Point exploitable "
                    f"(geometry_type={geometry.get('type')}, coordinates={coordinates})",
                    flush=True
                )

        if (isinstance(lat, bool) or isinstance(lon, bool) or
                not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or
                not math.isfinite(lat) or not math.isfinite(lon) or
                not -90 <= lat <= 90 or not -180 <= lon <= 180):
            result[name] = None
            missing_coordinates.append(name)
            continue

        if altitude is not None and (isinstance(altitude, bool) or
                                     not isinstance(altitude, (int, float)) or
                                     not math.isfinite(altitude)):
            raise ValueError(f"Altitude GPS invalide : {name}")

        result[name] = [
            float(lat),
            float(lon),
            None if altitude is None else float(altitude)
        ]

        if altitude is None:
            missing_altitude.append(name)

    total = len(result)
    located = total - len(missing_coordinates)

    print(
        f"[GPS] Images examinées : {total} | "
        f"EXIF : {diagnostics['exif']} | "
        f"XMP : {diagnostics['xmp']} | "
        f"Sans coordonnées EXIF/XMP : {diagnostics['absent']}"
    )

    if metadata_dir:
        print(f"[GPS] Coordonnées récupérées depuis les JSON : {metadata_used}")

    print(
        f"[GPS] Bilan final : {located}/{total} géolocalisées | "
        f"{len(missing_coordinates)} sans coordonnées | "
        f"{len(missing_altitude)} sans altitude"
    )

    if missing_coordinates:
        print("[GPS] Images sans coordonnées (20 premières) :")
        for name in missing_coordinates[:20]:
            print(f"  - {name}")

    if missing_altitude:
        print("[GPS] Images géolocalisées sans altitude (20 premières) :")
        for name in missing_altitude[:20]:
            print(f"  - {name}")

    return result


def write_positions(gps, path):
    """Écrit un fichier de positions ENU (`image X Y Z`) à partir de GPS {nom: (lat, lon, alt)}.

    Origine = moyenne des GPS (longitude en moyenne circulaire). L'altitude est obligatoire.
    """
    located = {name: value for name, value in gps.items() if value is not None}
    if len(located) < 3:
        raise ValueError(f"{len(located)} image(s) avec GPS : au moins 3 requises pour le recalage.")
    missing_altitude = [name for name, (_, _, altitude) in located.items() if altitude is None]
    if missing_altitude:
        raise ValueError(f"Altitude GPS absente pour {len(missing_altitude)} image(s) "
                         f"(exemples : {', '.join(missing_altitude[:3])}).")
    for name in located:
        if len(name.split()) != 1:
            raise ValueError(f"Nom d'image avec espace non supporté dans le fichier de positions : {name}")
    names = sorted(located)
    geographic = np.array([located[name] for name in names], dtype=float)
    origin = geographic.mean(axis=0)
    longitude = np.radians(geographic[:, 1])
    mean_sine, mean_cosine = np.mean(np.sin(longitude)), np.mean(np.cos(longitude))
    if math.hypot(mean_sine, mean_cosine) < 1e-6:
        raise ValueError("Positions GPS trop dispersées pour définir une origine locale.")
    origin[1] = math.degrees(math.atan2(mean_sine, mean_cosine))
    local = (geodetic_to_ecef(geographic[:, 0], geographic[:, 1], geographic[:, 2]) -
             geodetic_to_ecef(*origin)) @ enu_rotation(origin).T
    lines = [f"# origin_lat {origin[0]:.9f}", f"# origin_lon {origin[1]:.9f}", f"# origin_alt {origin[2]:.3f}",
             "# crs local_ENU"]
    lines += [f"{name} {x:.6f} {y:.6f} {z:.6f}" for name, (x, y, z) in zip(names, local)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def horizontal_fit(local, target, ups):
    up = np.mean(ups, axis=0)
    length = np.linalg.norm(up)
    if length < .8:
        raise ValueError("Orientations verticales des panoramas incohérentes : recalage horizontal impossible.")
    up /= length
    if np.min(np.asarray(ups) @ up) < .8:
        raise ValueError("Panoramas non redressés : recalage horizontal impossible.")
    level = Rotation.align_vectors([[0, 0, 1]], [up])[0].as_matrix()
    x = (local @ level.T)[:, :2]
    y = target[:, :2]
    x0, y0 = x.mean(axis=0), y.mean(axis=0)
    xc, yc = x - x0, y - y0
    for points in (xc, yc):
        singular = np.linalg.svd(points, compute_uv=False)
        if singular[0] <= 0 or singular[1] < singular[0] * 1e-6:
            raise InsufficientGeometryError("Trajectoire GPS ou SfM quasi rectiligne : recalage ambigu.")
    u, values, vt = np.linalg.svd(yc.T @ xc)
    signs = np.array([1., np.linalg.det(u @ vt)])
    yaw2 = u @ np.diag(signs) @ vt
    scale = float(np.dot(values, signs) / np.sum(xc * xc))
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("Échelle GPS invalide.")
    yaw = np.eye(3)
    yaw[:2, :2] = yaw2
    rotation = yaw @ level
    translation = np.r_[y0 - scale * yaw2 @ x0, -scale * np.mean((local @ rotation.T)[:, 2])]
    return scale, rotation, translation


def identity_projection(sparse, images):
    model = pycolmap.Reconstruction(sparse)
    names = sorted(image.name for image in model.images.values())
    return {"status": "complete",
            "inputs": {"source": str(images), "images": [{"name": name} for name in names],
                       "views": {name: name for name in names}}}


def run_exif(projection_path, sparse, output, epsg, metadata_dir=None, allow_missing=False, check=False,
             images=None):
    if projection_path is None:
        projection_file = identity_projection(sparse, images)
    else:
        projection_file = json.loads(projection_path.read_text())
    if projection_file.get("status") != "complete":
        raise ValueError("Projection incomplète.")
    projection = projection_file["inputs"]
    gps = positions(projection, metadata_dir)
    h = hashlib.sha256()
    h.update(json.dumps(["gps_enu_v1", projection_file, gps, epsg, allow_missing], sort_keys=True).encode())
    for name in ("cameras.bin", "images.bin", "points3D.bin", "rigs.bin", "frames.bin"):
        path = sparse / name
        h.update(name.encode())
        if name in ("rigs.bin", "frames.bin") and not path.is_file():
            continue
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(block)
    signature = h.hexdigest()
    marker = output / ".gps_georef.json"
    outputs = ("cameras.bin", "images.bin", "points3D.bin", "georef_stats.json", "gps_positions.json")

    def file_hash(path):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def finish():
        names = list(outputs) + [name for name in ("rigs.bin", "frames.bin") if (output / name).is_file()]
        hashes = {name: file_hash(output / name) for name in names}
        temporary = output / ".gps_georef.json.tmp"
        temporary.write_text(json.dumps({"signature": signature, "status": "complete",
                                         "outputs": hashes}) + "\n")
        temporary.replace(marker)

    if marker.is_file():
        existing = json.loads(marker.read_text())
        if existing.get("signature") != signature or existing.get("status") != "complete":
            raise ValueError("Géoréférencement GPS incompatible ou incomplet : choisir un nouveau workspace.")
        hashes = existing.get("outputs", {})
        if (not all(name in hashes for name in outputs) or
                not all((output / name).is_file() and file_hash(output / name) == expected
                        for name, expected in hashes.items())):
            raise ValueError("Modèle géoréférencé incomplet : choisir un nouveau workspace.")
        print(f"[GPS] Géoréférencement existant réutilisé : {output}", flush=True)
        return
    if output.exists() and any(output.iterdir()):
        raise ValueError("Sortie GPS non vide sans signature : choisir un nouveau workspace.")
    if check:
        raise ValueError("Géoréférencement GPS absent : lancer la préparation.")
    model = pycolmap.Reconstruction(sparse)
    centers, up_vectors = {}, {}
    for image in model.images.values():
        if not image.has_pose or image.name not in projection["views"]:
            continue
        original = projection["views"][image.name]
        centers.setdefault(original, []).append(image.projection_center())
        face = image.name.split("/", 1)[0]
        # Images perspectives : l'axe vertical est supposé être -Y caméra (caméra à l'horizontale).
        axis = {"up": (0, 0, 1), "down": (0, 0, -1)}.get(face, (0, -1, 0))
        up_vectors.setdefault(original, []).append(image.cam_from_world().rotation.matrix().T @ axis)
    names = sorted(name for name in centers if gps.get(name) is not None)

    reconstructed = len(centers)
    geolocated = len(names)
    without_gps = sorted(name for name in centers if gps.get(name) is None)

    print(
        f"[GPS][DEBUG] Images reconstruites : {reconstructed} | "
        f"avec coordonnées GPS : {geolocated} | "
        f"sans coordonnées GPS : {len(without_gps)}",
        flush=True
    )

    if without_gps:
        print(
            "[GPS][DEBUG] Images reconstruites sans GPS (20 premières) : "
            + ", ".join(without_gps[:20]),
            flush=True
        )

    output.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"signature": signature, "status": "partial"}) + "\n")
    (output / "gps_positions.json").write_text(json.dumps(gps, indent=2, allow_nan=False) + "\n")
    def unreferenced(reason):
        if not allow_missing:
            raise ValueError(reason)
        print(f"[AVERTISSEMENT] {reason} Modèle conservé dans son repère SfM non géoréférencé.", flush=True)
        model.write(output)
        (output / "georef_stats.json").write_text(json.dumps(
            {"status": "unreferenced", "gps_count": len(names), "reason": reason}, indent=2) + "\n")
        finish()

    if len(names) < 3:
        unreferenced("Moins de trois panoramas reconstruits avec GPS : recalage impossible.")
        return
    geographic = np.array([[*gps[name][:2], gps[name][2] if gps[name][2] is not None else 0]
                           for name in names])
    all_altitudes = all(gps[name][2] is not None for name in names)
    origin = geographic.mean(axis=0)
    longitude = np.radians(geographic[:, 1])
    mean_sine, mean_cosine = np.mean(np.sin(longitude)), np.mean(np.cos(longitude))
    if math.hypot(mean_sine, mean_cosine) < 1e-6:
        raise ValueError("Positions GPS trop dispersées pour définir une origine locale.")
    origin[1] = math.degrees(math.atan2(mean_sine, mean_cosine))
    target = (geodetic_to_ecef(geographic[:, 0], geographic[:, 1], geographic[:, 2]) -
              geodetic_to_ecef(*origin)) @ enu_rotation(origin).T
    local = np.array([np.median(centers[name], axis=0) for name in names])
    if all_altitudes:
        for points in (local, target):
            singular = np.linalg.svd(points - points.mean(axis=0), compute_uv=False)
            if singular[0] <= 0 or singular[1] < singular[0] * 1e-6:
                unreferenced("Trajectoire GPS ou SfM quasi rectiligne : recalage ambigu.")
                return
        sim = robust_sim3(local, target)
        mode = "3d"
    else:
        ups = np.array([np.mean(up_vectors[name], axis=0) for name in names])
        ups /= np.linalg.norm(ups, axis=1)[:, None]
        try:
            sim = horizontal_fit(local, target, ups)
        except InsufficientGeometryError as error:
            unreferenced(str(error))
            return
        mode = "horizontal"
        print("[AVERTISSEMENT] Altitudes GPS incomplètes : hauteur locale non géoréférencée ; "
              "orientation verticale estimée en supposant les panoramas redressés.", flush=True)
    residuals = np.linalg.norm((apply_sim(local, sim) - target)[:, :2 if mode == "horizontal" else 3], axis=1)
    rmse = float(np.sqrt(np.mean(residuals ** 2)))
    maximum = float(residuals.max())
    if not math.isfinite(rmse) or not math.isfinite(maximum) or maximum > 20:
        raise ValueError(f"Recalage GPS incohérent : erreur maximale {maximum:.2f} m (>20 m).")
    model.transform(pycolmap.Sim3d(sim[0], pycolmap.Rotation3d(sim[1]), sim[2]))
    model.write(output)
    projected = projection_reference(origin, epsg)
    projected["height_note"] = ("Hauteurs GPS brutes supposées ellipsoïdales WGS84 ; pas de correction géoïde."
                                if all_altitudes else "Altitude inconnue : origine verticale arbitraire.")
    ref = {"type": "local_ENU", "units": "meters", "axes": ["East", "North", "Up"],
           "origin_lat_lon_height": origin.tolist(), "origin_projected": projected,
           "altitude_georeferenced": all_altitudes}
    report = {"status": "georeferenced", "mode": mode, "gps_count": len(names),
              "rmse_m": rmse, "max_error_m": maximum,
              "output_reference": ref}
    (output / "georef_stats.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    finish()
    print(f"[GPS] Recalage {mode} : {len(names)} panoramas, RMS {rmse:.2f} m ; repère ENU local.", flush=True)


def read_positions(path):
    """Positions `image X Y Z` ; '#' commente, lignes vides ignorées."""
    positions = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 4:
            raise ValueError(f"{path}, ligne {number} : attendu `image X Y Z`")
        try:
            values = [float(v) for v in parts[1:]]
        except ValueError as error:
            raise ValueError(f"{path}, ligne {number} : {error}") from error
        if not all(math.isfinite(v) for v in values):
            raise ValueError(f"{path}, ligne {number} : valeur non finie")
        if parts[0] in positions:
            raise ValueError(f"{path}, ligne {number} : {parts[0]} en double")
        positions[parts[0]] = np.array(values)
    return positions


def match_position(image_name, positions):
    """Associe un nom du sparse à une position : chemin complet d'abord, puis nom de base (ou stem)."""
    if image_name in positions:
        return image_name
    base = image_name.rsplit("/", 1)[-1]
    for candidate in (base, Path(base).stem):
        if candidate in positions:
            return candidate
    return None


# Étalement minimal (relatif au principal) des positions ENU. En dessous, roulis et tangage ne
# sont pas observables : la verticale SfM est alors supposée égale à la verticale ENU.
MIN_SPREAD_RATIO = 0.05
# Écart maximal (relatif à l'étalement principal) entre le recalage libre et le recalage à verticale
# imposée. Au-delà, la verticale du SfM n'est pas celle de l'ENU ou le recalage libre est instable.
MAX_METHOD_GAP_RATIO = 0.05
# Écart maximal entre l'échelle médiane des paires (positions/SfM) et 1 : au-delà, le SfM n'est pas métrique.
MAX_PAIR_SCALE_DEVIATION = 0.02
# Consensus minimal (images sous --max-error) pour accepter le recalage : au moins MIN_INLIERS et
# MIN_INLIER_RATIO des images. Un échantillon de 3 positions définit toujours une similitude exacte,
# d'où un minimum supérieur à 3.
MIN_INLIERS = 4
MIN_INLIER_RATIO = 0.5
RANSAC_ITERATIONS = 200
# Rayon (m) sous lequel des positions GPS comptent pour une seule dans le recalage (véhicule à l'arrêt).
STATIONARY_RADIUS = 0.25


def method_gap(local, free_sim, vertical_sim):
    """Écart maximal (m) entre les deux recalages appliqués aux centres SfM, et inclinaison de la verticale SfM."""
    gap = float(np.max(np.linalg.norm(apply_sim(local, free_sim) - apply_sim(local, vertical_sim), axis=1)))
    tilt = math.degrees(math.acos(min(1.0, max(-1.0, float(free_sim[1][2, 2])))))
    return gap, tilt


def position_error(moved, target, use_altitude=True):
    """Erreur (m) par position ; sans altitude, seule la composante horizontale compte."""
    delta = moved - target
    return np.linalg.norm(delta if use_altitude else delta[:, :2], axis=1)


def stationary_owners(names, target, radius=STATIONARY_RADIUS):
    """Pour chaque image, l'indice de l'image conservée dont elle est un doublon (elle-même sinon).

    Dans l'ordre des noms (numéros de frame), une image est un doublon si elle et la précédente sont à moins
    de `radius` mètres de la première image du bloc : un arrêt de 200 images ne pèse qu'une position dans
    le recalage. Un retour au même endroit plus tard dans la séquence n'est pas un arrêt.
    """
    order = sorted(range(len(names)), key=lambda i: [int(part) if part.isdigit() else part
                                                      for part in re.split(r"(\d+)", names[i])])
    owner = np.arange(len(names))
    anchor = previous = None
    for index in order:
        within = anchor is not None and np.linalg.norm(target[index] - target[anchor]) <= radius
        if within and np.linalg.norm(target[previous] - target[anchor]) <= radius:
            owner[index] = anchor
        else:
            anchor = index
        previous = index
    return owner


def frame_ranges(numbers):
    """« 12–20, 25 » pour des numéros de frame."""
    parts, start = [], None
    for number in sorted(numbers):
        if start is not None and number == previous + 1:
            previous = number
            continue
        if start is not None:
            parts.append(f"{start}–{previous}" if previous != start else str(start))
        start = previous = number
    if start is not None:
        parts.append(f"{start}–{previous}" if previous != start else str(start))
    return ", ".join(parts)


def duplicate_blocks(names, owner, limit=10, minimum=5):
    """Lignes décrivant les arrêts (blocs d'au moins `minimum` doublons) puis les doublons isolés."""
    lines, isolated = [], 0
    for kept in sorted(set(owner[owner != np.arange(len(names))])):
        members = np.flatnonzero((owner == kept) & (np.arange(len(names)) != kept))
        if len(members) < minimum:
            isolated += len(members)
            continue
        numbers = [re.findall(r"\d+", Path(names[i]).stem) for i in members]
        label = (f"images {frame_ranges(int(n[-1]) for n in numbers)}" if all(numbers) else f"{len(members)} image(s)")
        lines.append(f"arrêt : {label} ({len(members)}), conservée : {names[kept]}")
    if len(lines) > limit:
        lines = lines[:limit] + [f"... et {len(lines) - limit} autre(s) arrêt(s)"]
    if isolated:
        lines.append(f"{isolated} doublon(s) isolé(s) (moins de {minimum} images consécutives à l'arrêt, "
                     f"déplacement lent)")
    return lines


def ransac_inliers(local, target, fit, threshold, num_iterations, use_altitude=True):
    """Plus grand consensus (erreur ≤ threshold) obtenu depuis des échantillons de 3 positions."""
    rng = np.random.default_rng(0)
    best = np.zeros(len(local), dtype=bool)
    for _ in range(num_iterations):
        pick = rng.choice(len(local), 3, replace=False)
        try:
            sim = fit(local[pick], target[pick])
        except (ValueError, np.linalg.LinAlgError):
            continue
        mask = position_error(apply_sim(local, sim), target, use_altitude) <= threshold
        if mask.sum() > best.sum():
            best = mask
    return best


def fit_vertical_sim(local, target):
    """Similitude avec Z SfM = Z ENU : estime échelle, lacet et translation seulement."""
    lxy = local[:, :2] - local[:, :2].mean(axis=0)
    txy = target[:, :2] - target[:, :2].mean(axis=0)
    if not np.any(lxy) or not np.any(txy):
        raise ValueError("Positions confondues : recalage impossible.")
    angle = math.atan2(float(np.sum(lxy[:, 0] * txy[:, 1] - lxy[:, 1] * txy[:, 0])),
                       float(np.sum(lxy * txy)))
    cos, sin = math.cos(angle), math.sin(angle)
    rotation_xy = np.array([[cos, -sin], [sin, cos]])
    scale = float(np.sum((lxy @ rotation_xy.T) * txy) / np.sum(lxy * lxy))
    translation_xy = target[:, :2].mean(axis=0) - scale * rotation_xy @ local[:, :2].mean(axis=0)
    translation_z = float(np.mean(target[:, 2] - scale * local[:, 2]))
    rotation = np.eye(3)
    rotation[:2, :2] = rotation_xy
    return scale, rotation, np.append(translation_xy, translation_z)


def fit_tilt_sim(local, target):
    """Comme fit_vertical_sim, plus l'inclinaison longitudinale du SfM (rotation autour de l'axe horizontal
    perpendiculaire à la trajectoire), estimée par la pente de l'écart d'altitude le long de la trajectoire.
    Le roulis reste supposé nul : sur une trajectoire quasi rectiligne, il n'est pas observable."""
    scale, rotation, translation = fit_vertical_sim(local, target)
    moved = apply_sim(local, (scale, rotation, translation))
    centroid = moved.mean(axis=0)
    xy = moved[:, :2] - centroid[:2]
    axis = np.linalg.svd(xy, full_matrices=False)[2][0]
    along = xy @ axis
    variance = float(np.sum(along ** 2))
    if variance <= 0:
        raise ValueError("Trajectoire ponctuelle : inclinaison inestimable.")
    slope = float(np.sum(along * (target[:, 2] - moved[:, 2])) / variance)
    angle = -math.atan(slope)
    lateral = np.array([-axis[1], axis[0], 0.0])
    lateral_cross = np.array([[0, -lateral[2], lateral[1]], [lateral[2], 0, -lateral[0]], [-lateral[1], lateral[0], 0]])
    tilt = np.eye(3) + math.sin(angle) * lateral_cross + (1 - math.cos(angle)) * lateral_cross @ lateral_cross
    rotation = tilt @ rotation
    translation = tilt @ (translation - centroid) + centroid
    translation[2] += float(np.mean(target[:, 2] - apply_sim(local, (scale, rotation, translation))[:, 2]))
    return scale, rotation, translation


def read_gauge_metric(sparse):
    """`metric` de gauge.txt à côté du sparse : True (repère métrique), False (non métrique), None (absent)."""
    gauge = Path(sparse) / "gauge.txt"
    if not gauge.is_file():
        return None
    for raw in gauge.read_text(encoding="utf-8").splitlines():
        parts = raw.split()
        if len(parts) >= 2 and parts[0] == "metric" and not raw.lstrip().startswith("#"):
            return parts[1] == "1"
    return None


def pair_scale_ratio(local, target, max_pairs=20000):
    """Échelle GPS/SfM robuste : médiane des rapports |Δtarget| / |Δlocal| sur les paires d'images.

    Indépendante de l'origine et du recalage. ≈ 1 si le SfM est métrique ; sans contrainte verticale.
    """
    count = len(local)
    rng = np.random.default_rng(0)
    if count * (count - 1) // 2 > max_pairs:
        i, j = rng.integers(0, count, (2, max_pairs))
        keep = i != j
        i, j = i[keep], j[keep]
    else:
        i, j = np.triu_indices(count, k=1)
    d_local = np.linalg.norm(local[i] - local[j], axis=1)
    d_target = np.linalg.norm(target[i] - target[j], axis=1)
    valid = d_local > 1e-9
    ratios = d_target[valid] / d_local[valid]
    p10, p50, p90 = np.percentile(ratios, [10, 50, 90])
    return {"median": float(p50), "p10": float(p10), "p90": float(p90), "pairs": int(len(ratios))}


def model_centers(model, positions, positions_path, allow_missing=False):
    """Noms appariés et centres caméra médians ; les images sans position sont éventuellement ignorées."""
    centers, missing = {}, []
    for image in model.images.values():
        if not image.has_pose:
            continue
        name = match_position(image.name, positions)
        if name is None:
            missing.append(image.name)
        else:
            centers.setdefault(name, []).append(image.projection_center())

    if missing:
        message = (f"{len(missing)} image(s) du sparse sans position dans {positions_path.name} "
                   f"(exemples : {', '.join(missing[:3])}).")
        if not allow_missing:
            raise ValueError(message + " Toutes les images doivent être géoréférencées.")
        print(f"[GPS][AVERTISSEMENT] {message} Elles sont conservées dans le modèle "
              "mais exclues du recalage.", flush=True)

    names = sorted(centers)
    if len(names) < 3:
        raise ValueError(f"{len(names)} image(s) du sparse trouvée(s) dans les positions "
                         "(au moins 3 requises).")
    return names, np.array([np.median(centers[name], axis=0) for name in names])


VERTICAL_METHODS = {"fit": None, "tilt": None, "manhattan-world": "MANHATTAN-WORLD", "image-orientation": "IMAGE-ORIENTATION"}


def standin_pinhole(model):
    """Copie des poses avec une caméra PINHOLE : COLMAP refuse EQUIRECTANGULAR dans model_orientation_aligner.

    IMAGE-ORIENTATION n'utilise que les rotations des images, donc le modèle de caméra n'a pas d'effet.
    """
    camera = next(iter(model.cameras.values()))
    width, height = camera.width, camera.height
    pinhole = pycolmap.Camera(model="PINHOLE", width=width, height=height,
                              params=[width / 2, width / 2, width / 2, height / 2], camera_id=1)
    standin = pycolmap.Reconstruction()
    standin.add_camera_with_trivial_rig(pinhole)
    for image in model.images.values():
        if image.has_pose:
            stand_image = pycolmap.Image(name=image.name, camera_id=1, image_id=image.image_id,
                                         keypoints=np.array([[width / 2, height / 2]]))
            standin.add_image_with_trivial_frame(stand_image, image.cam_from_world())
    return standin


def colmap_error(text):
    """Lignes utiles d'une sortie COLMAP en échec : erreurs glog, `what()` et `Check failed`."""
    lines = [line.strip() for line in text.splitlines()
             if line.startswith("E") or "what()" in line or "Check failed" in line]
    return " ; ".join(lines[-3:]) or " ".join(text.strip().splitlines()[:1])


def gravity_oriented_model(model, colmap_bin, method, image_dir, work_dir):
    """Oriente le SfM sur la gravité avec `colmap model_orientation_aligner` (rotation pure, sans GPS).

    Avec EQUIRECTANGULAR, COLMAP reçoit une copie PINHOLE (poses seules) ; la rotation trouvée est appliquée
    au modèle d'origine pour conserver les points 3D et les tracks.
    """
    source, destination = Path(work_dir) / "in", Path(work_dir) / "out"
    source.mkdir(parents=True)
    destination.mkdir()
    equirectangular = any(camera.model.name == "EQUIRECTANGULAR" for camera in model.cameras.values())
    if equirectangular and method == "manhattan-world":
        raise ValueError("manhattan-world exige des images géométriques : COLMAP ne le supporte pas avec "
                         "EQUIRECTANGULAR. Utiliser GEOREF_VERTICAL_METHOD=image-orientation ou fit.")
    input_model = standin_pinhole(model) if equirectangular else model
    input_model.write(str(source))
    command = [colmap_bin, "model_orientation_aligner", "--image_path", str(image_dir),
               "--input_path", str(source), "--output_path", str(destination),
               "--method", VERTICAL_METHODS[method]]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not (destination / "images.bin").is_file():
        raise ValueError(f"model_orientation_aligner ({method}) a échoué : "
                         f"{colmap_error(result.stderr + result.stdout)}")
    oriented = pycolmap.Reconstruction(str(destination))
    if not equirectangular:
        return upright_model(oriented)
    rotation, translation = rigid_between_poses(input_model, oriented)
    model.transform(pycolmap.Sim3d(1.0, pycolmap.Rotation3d(rotation), translation))
    return upright_model(model)


def rigid_between_poses(source, target):
    """Rotation (et translation des centres) qui amène le repère de `source` sur celui de `target`.

    Estimée sur les orientations des caméras (Procrustes), pas sur les centres seuls : une trajectoire
    droite ne fixe pas la rotation autour de son axe, mais les orientations des caméras si.
    COLMAP ne fait que tourner le monde : cam_from_world_out = cam_from_world_in · Gᵀ.
    """
    by_name = {image.name: image for image in target.images.values()}
    accumulated = np.zeros((3, 3))
    centres_in, centres_out = [], []
    for image in source.images.values():
        if not image.has_pose or image.name not in by_name:
            continue
        other = by_name[image.name]
        accumulated += image.cam_from_world().rotation.matrix().T @ other.cam_from_world().rotation.matrix()
        centres_in.append(image.projection_center())
        centres_out.append(other.projection_center())
    u, _, vt = np.linalg.svd(accumulated)
    transposed = u @ np.diag([1.0, 1.0, np.linalg.det(u @ vt)]) @ vt
    rotation = transposed.T
    before, after = np.mean(centres_in, axis=0), np.mean(centres_out, axis=0)
    return rotation, after - rotation @ before


def upright_model(model):
    """Tourne le SfM pour que la gravité (axe bas moyen des caméras) pointe vers -Z ENU ; le lacet reste libre.

    COLMAP place la gravité sur un axe de son repère (Y), pas sur Z : on la relit depuis les caméras.
    """
    downs = []
    for image in model.images.values():
        if image.has_pose:
            downs.append(image.cam_from_world().rotation.matrix().T @ np.array([0.0, 1.0, 0.0]))
    down = np.mean(downs, axis=0)
    down /= np.linalg.norm(down)
    rotation = Rotation.align_vectors([[0.0, 0.0, -1.0]], [down])[0].as_matrix()
    model.transform(pycolmap.Sim3d(1.0, pycolmap.Rotation3d(rotation), np.zeros(3)))
    return model


# Décalage temporel GPS/images : plage explorée (en images), pas fin, et amélioration minimale du RMS
# tronqué pour l'adopter (sinon 0).
TIME_OFFSET_RANGE = 5.0
TIME_OFFSET_STEP = 0.1
TIME_OFFSET_MIN_GAIN = 0.1
TIME_OFFSET_KEPT_FRACTION = 0.8


def frame_runs(names):
    """Séquences continues d'images : indices (dans `names`) triés par numéro de frame, avec leurs numéros.

    Le numéro de frame est le dernier groupe de chiffres du nom ; une rupture de numérotation
    (écart supérieur à 1,5 fois l'écart médian) ou un nom sans numéro ouvre une nouvelle séquence.
    """
    numbered = []
    for index, name in enumerate(names):
        groups = re.findall(r"\d+", Path(name).stem)
        if groups:
            natural = [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]
            numbered.append((natural, index, int(groups[-1])))
    numbered.sort(key=lambda item: item[0])
    steps = [b[2] - a[2] for a, b in zip(numbered, numbered[1:]) if b[2] > a[2]]
    limit = 1.5 * float(np.median(steps)) if steps else 0.0
    runs, current = [], []
    for item in numbered:
        if current and not 0 < item[2] - current[-1][2] <= limit:
            runs.append(current)
            current = []
        current.append(item)
    if current:
        runs.append(current)
    return [(np.array([item[1] for item in run]), np.array([item[2] for item in run], float))
            for run in runs if len(run) >= 2]


def shift_positions(runs, target, offset):
    """Position GPS lue `offset` images plus tard (interpolation linéaire, prolongée par la pente des extrémités).

    Renvoie aussi un masque des images dont la position décalée reste dans leur séquence (non extrapolée).
    """
    shifted = target.copy()
    inside = np.ones(len(target), dtype=bool)
    for indices, frames in runs:
        inside[indices] = (frames + offset >= frames[0]) & (frames + offset <= frames[-1])
        wanted = frames + offset
        for axis in range(target.shape[1]):
            values = target[indices, axis]
            column = np.interp(wanted, frames, values)
            before, after = wanted < frames[0], wanted > frames[-1]
            column[before] += (wanted[before] - frames[0]) * (values[1] - values[0]) / (frames[1] - frames[0])
            column[after] += (wanted[after] - frames[-1]) * (values[-1] - values[-2]) / (frames[-1] - frames[-2])
            shifted[indices, axis] = column
    return shifted, inside


def estimate_time_offset(names, local, target, fit, use_altitude=True, sampled=None):
    """Décalage (images) entre GPS et images minimisant le RMS tronqué du recalage ; 0 si le gain est insuffisant.

    Renvoie (décalage, RMS sans décalage, RMS avec décalage).
    """
    runs = frame_runs(names)

    def cost(offset):
        shifted, inside = shift_positions(runs, target, offset)
        if sampled is not None:
            inside = inside & sampled
        try:
            sim = fit(local[inside], shifted[inside])
        except (ValueError, np.linalg.LinAlgError):
            return math.inf
        residuals = np.sort(position_error(apply_sim(local[inside], sim), shifted[inside], use_altitude))
        kept = residuals[:max(3, int(TIME_OFFSET_KEPT_FRACTION * len(residuals)))]
        return float(np.sqrt(np.mean(kept ** 2)))

    reference = cost(0.0)
    if not runs or not math.isfinite(reference):
        return 0.0, reference, reference
    coarse = np.arange(-TIME_OFFSET_RANGE, TIME_OFFSET_RANGE + 1e-9, 0.5)
    best = min(coarse, key=cost)
    fine = np.arange(best - 0.5, best + 0.5 + 1e-9, TIME_OFFSET_STEP)
    best = float(min(fine, key=cost))
    best_cost = cost(best)
    if abs(best) >= TIME_OFFSET_RANGE or best_cost > (1 - TIME_OFFSET_MIN_GAIN) * reference:
        return 0.0, reference, reference
    return round(best, 2), reference, best_cost


ALIGN_METHODS = ("consensus", "offset-mode")
COARSE_ERROR = 3.0
MODE_BANDWIDTH = 0.5


def mode_shift(vectors):
    """Mode (mean-shift gaussien, largeur MODE_BANDWIDTH) des écarts GPS - SfM : la translation que la majorité soutient."""
    center = np.median(vectors, axis=0)
    for _ in range(200):
        weights = np.exp(-0.5 * (np.linalg.norm(vectors - center, axis=1) / MODE_BANDWIDTH) ** 2)
        if weights.sum() <= 0:
            break
        moved = (weights[:, None] * vectors).sum(axis=0) / weights.sum()
        done = np.linalg.norm(moved - center) < 1e-4
        center = moved
        if done:
            break
    return center


def write_debug_geojson(directory, names, sfm, gps, residuals, status, origin):
    """Écrit gps.geojson (positions GPS après décalage temporel), sfm.geojson (centres recalés, toutes images)
    et links.geojson (segment GPS -> SfM) en WGS84, avec statut inlier/outlier/doublon et résidu."""
    geod = Geod(ellps="GRS80")
    lat0, lon0 = origin[0], origin[1]

    def lonlat(point):
        lon, lat, _ = geod.fwd(lon0, lat0, math.degrees(math.atan2(point[0], point[1])), math.hypot(point[0], point[1]))
        return [round(lon, 8), round(lat, 8)]

    layers = {"gps": [], "sfm": [], "links": []}
    for name, a, b, residual, state in zip(names, gps, sfm, residuals, status):
        number = re.findall(r"\d+", Path(name).stem)
        props = {"name": name, "frame": int(number[-1]) if number else None, "status": str(state),
                 "residual_m": round(float(residual), 3), "dz_m": round(float(b[2] - a[2]), 3)}
        layers["gps"].append({"type": "Feature", "properties": props, "geometry": {"type": "Point", "coordinates": lonlat(a)}})
        layers["sfm"].append({"type": "Feature", "properties": props, "geometry": {"type": "Point", "coordinates": lonlat(b)}})
        layers["links"].append({"type": "Feature", "properties": props,
                                "geometry": {"type": "LineString", "coordinates": [lonlat(a), lonlat(b)]}})
    directory.mkdir(parents=True, exist_ok=True)
    for layer, features in layers.items():
        (directory / f"{layer}.geojson").write_text(
            json.dumps({"type": "FeatureCollection", "features": features}, allow_nan=False) + "\n")
    print(f"[GPS] GeoJSON de diagnostic écrits dans {directory}", flush=True)


def run_positions(sparse, output, positions_path, epsg, max_error, mode="check", sparse_origin="positions",
                  max_shift=0.5, vertical_method="fit", colmap_bin="colmap", image_dir=None, time_offset=False,
                  use_altitude=True, debug_geojson=None, align_method="offset-mode",
                  use_non_geolocalized_images=False):
    origin = read_header_origin(positions_path)
    if origin is None:
        raise ValueError(f"En-tête origin_lat/origin_lon/origin_alt absent : {positions_path}")
    if output is not None and (output / "georef_stats.json").is_file():
        print(f"[GPS] Géoréférencement existant réutilisé : {output}", flush=True)
        return
    crs = read_header_crs(positions_path)
    metric_frame = read_gauge_metric(sparse)
    positions = {name: np.array(to_local_enu(xyz, crs, origin)) for name, xyz in read_positions(positions_path).items()}
    model = pycolmap.Reconstruction(str(sparse))
    names, local = model_centers(model, positions, positions_path, allow_missing=use_non_geolocalized_images)
    target = np.array([positions[name] for name in names])
    # Spirula (mode prior) centre son repère ENU sur la moyenne des GPS de ses images enregistrées,
    # pas sur celle de tout le jeu : on ramène les centres dans le repère des positions avant le recalage.
    offset = target.mean(axis=0) if sparse_origin == "registered-mean" else np.zeros(3)
    local = local + offset
    spread = np.linalg.svd(target - target.mean(axis=0), compute_uv=False)
    if spread[0] <= 0:
        raise ValueError("Positions confondues : recalage impossible.")
    if spread[1] < MIN_SPREAD_RATIO * spread[0] or spread[2] < MIN_SPREAD_RATIO * spread[0]:
        alignment = "vertical"
        fit = fit_vertical_sim
        if vertical_method == "tilt":
            alignment = "tilt"
            fit = fit_tilt_sim
            if spread[1] < MIN_SPREAD_RATIO * spread[0]:
                # Trajectoire quasi rectiligne : le roulis autour de la route n'est pas observable par les positions.
                try:
                    if image_dir is None or not Path(image_dir).is_dir():
                        raise ValueError("dossier d'images (--images) absent")
                    with tempfile.TemporaryDirectory() as work_dir:
                        model = gravity_oriented_model(model, colmap_bin, "image-orientation", image_dir, work_dir)
                        names, local = model_centers(model, positions, positions_path, allow_missing=use_non_geolocalized_images)
                    target = np.array([positions[name] for name in names])
                    local = local + offset
                    alignment, fit = "vertical", fit_vertical_sim
                    print("[GPS][ALERTE] Trajectoire quasi rectiligne : le roulis du SfM n'est pas observable par les "
                          "positions ; verticale issue de l'orientation des images (image-orientation) à la place de tilt.",
                          flush=True)
                except ValueError as error:
                    print("[GPS][ALERTE] Trajectoire quasi rectiligne : le roulis du SfM n'est pas observable par les "
                          f"positions et l'orientation par les images a échoué ({error}) ; tilt conservé, la verticale "
                          "du modèle peut être penchée autour de la route.", flush=True)
        elif vertical_method != "fit":
            # Repli : la verticale vient de COLMAP (orientation par gravité), pas de l'hypothèse Z SfM = Z ENU.
            if image_dir is None or not Path(image_dir).is_dir():
                raise ValueError(f"GEOREF_VERTICAL_METHOD={vertical_method} exige le dossier d'images (--images).")
            with tempfile.TemporaryDirectory() as work_dir:
                model = gravity_oriented_model(model, colmap_bin, vertical_method, image_dir, work_dir)
                names, local = model_centers(model, positions, positions_path, allow_missing=use_non_geolocalized_images)
            target = np.array([positions[name] for name in names])
            local = local + offset
    else:
        alignment = "sim3"
        for points in (local, target):
            singular = np.linalg.svd(points - points.mean(axis=0), compute_uv=False)
            if singular[0] <= 0 or singular[1] < singular[0] * 1e-6:
                raise ValueError("Trajectoire des positions ou du SfM quasi rectiligne : recalage ambigu.")
        fit = robust_sim3
    owner = stationary_owners(names, target)
    sampled = owner == np.arange(len(names))
    frame_offset = 0.0
    if time_offset:
        frame_offset, rms_before, rms_after = estimate_time_offset(names, local, target, fit, use_altitude, sampled)
        if frame_offset:
            target = shift_positions(frame_runs(names), target, frame_offset)[0]
            print(f"[GPS] Décalage temporel GPS/images : {frame_offset:+.1f} image(s) appliqué "
                  f"(RMS tronqué {rms_before:.2f} -> {rms_after:.2f} m).", flush=True)
        else:
            print("[GPS] Décalage temporel GPS/images : aucun (gain insuffisant ou séquences non numérotées).",
                  flush=True)
    num_iterations = min(5000, max(500, len(names) * 2))
    sample = np.flatnonzero(sampled)
    # mode : recalage grossier à seuil large (rotation, échelle, pente), la translation vient du mode des écarts.
    coarse_error = max(max_error, COARSE_ERROR) if align_method == "offset-mode" else max_error
    sample_consensus = ransac_inliers(local[sample], target[sample], fit, coarse_error, num_iterations, use_altitude)
    minimum = max(MIN_INLIERS, MIN_INLIER_RATIO * len(sample))
    if int(sample_consensus.sum()) < minimum:
        raise ValueError(f"Recalage incohérent : {int(sample_consensus.sum())} position(s) distincte(s) sous {coarse_error} m "
                         f"sur {len(sample)} (minimum {minimum:.0f} requises).")
    consensus = np.zeros(len(names), dtype=bool)
    consensus[sample[sample_consensus]] = True
    sim = fit(local[consensus], target[consensus])
    mode_offset = np.zeros(3)
    if align_method == "offset-mode":
        # Rotation et échelle sont réajustées sur les positions proches du mode, puis la translation est le mode lui-même.
        for _ in range(3):
            mode_offset = mode_shift(target[sampled] - apply_sim(local[sampled], sim))
            near = sampled & (np.linalg.norm(target - apply_sim(local, sim) - mode_offset, axis=1) <= 2 * MODE_BANDWIDTH)
            if near.sum() < MIN_INLIERS:
                break
            sim = fit(local[near], target[near])
        mode_offset = mode_shift(target[sampled] - apply_sim(local[sampled], sim))
        sim = (sim[0], sim[1], sim[2] + mode_offset)
    report_check = {}
    if alignment == "sim3":
        gap, tilt = method_gap(local[consensus], sim, fit_vertical_sim(local[consensus], target[consensus]))
        gap_ratio = float(gap / spread[0])
        report_check = {"method_gap_m": gap, "method_gap_ratio": gap_ratio, "vertical_tilt_deg": tilt,
                        "method_gap_alert": bool(gap_ratio > MAX_METHOD_GAP_RATIO)}
    scale_check = pair_scale_ratio(local[consensus], target[consensus])
    scale_check["alert"] = bool(abs(scale_check["median"] - 1.0) > MAX_PAIR_SCALE_DEVIATION)
    report_check["scale_check"] = scale_check
    residuals = position_error(apply_sim(local, sim), target, use_altitude)
    inliers = sampled & (residuals <= max_error)
    outliers = [name for name, ok, own in zip(names, inliers, sampled) if own and not ok]
    duplicates = [name for name, own in zip(names, sampled) if not own]
    rmse = float(np.sqrt(np.mean(residuals[inliers] ** 2)))
    maximum = float(residuals[inliers].max())
    # Déplacement médian des caméras par le recalage : la translation seule dépend de l'origine ENU
    # et surestime un lacet faible loin de cette origine.
    shift = float(np.median(np.linalg.norm(apply_sim(local[consensus], sim) - local[consensus], axis=1)))
    # fallback : seul un SfM au repère non métrique (gauge.txt metric != 1) est recalé sans tolérance ;
    # un SfM métrique reste soumis au contrôle, comme en check.
    fallback_applied = mode == "fallback" and metric_frame is False
    if mode in ("check", "fallback") and not fallback_applied and shift >= max_shift:
        raise ValueError(f"SfM décalé de {shift:.2f} m par rapport aux positions (≥ {max_shift} m) : "
                         "passer GEOREF_POSITIONS_MODE=align pour recaler.")
    if debug_geojson is not None:
        status = np.where(~sampled, "doublon", np.where(inliers, "inlier", "outlier"))
        write_debug_geojson(Path(debug_geojson), names, apply_sim(local, sim), target, residuals, status, origin)
    if mode == "align" or fallback_applied:
        sim_model = (sim[0], sim[1], sim[2] + sim[0] * sim[1] @ offset)
        model.transform(pycolmap.Sim3d(sim_model[0], pycolmap.Rotation3d(sim_model[1]), sim_model[2]))
        # offset-mode : le SfM est quasi rigide et le GPS peut dériver ; les images écartées du GPS restent dans le modèle.
        removed = duplicates if align_method == "offset-mode" else outliers + duplicates
        discarded = [image for image in model.images.values()
                     if image.has_pose and match_position(image.name, positions) in removed]
        for image in discarded:
            model.deregister_frame(image.frame_id)
    elif output is not None and sparse_origin == "registered-mean":
        # SfM accepté sans recalage : son repère est centré sur les positions Spirula ; seule cette
        # translation le ramène dans le repère ENU de gauge.txt (sinon gauge.txt et points divergent).
        model.transform(pycolmap.Sim3d(1.0, pycolmap.Rotation3d(np.eye(3)), offset))
    if output is None:
        print(f"[GPS] Contrôle positions : décalage {shift:.2f} m, RMS {rmse:.2f} m.", flush=True)
        return
    output.mkdir(parents=True, exist_ok=True)
    model.write(str(output))
    write_gauge(output / "gauge.txt", origin)
    ref = {"type": "local_ENU", "units": "meters", "axes": ["East", "North", "Up"],
           "origin_lat_lon_height": list(origin), "origin_projected": projection_reference(list(origin), epsg),
           "altitude_georeferenced": True}
    report = {"status": "georeferenced", "mode": mode, "fallback_applied": fallback_applied,
              "metric_frame": metric_frame, "alignment": alignment,
              "position_count": len(names), "distinct_position_count": int(sampled.sum()),
              "inlier_count": int(inliers.sum()), "outlier_images": outliers, "duplicate_images": duplicates,
              "rmse_m": rmse, "max_error_m": maximum, "shift_m": shift, "vertical_method": vertical_method,
              "align_method": align_method, "mode_offset_m": [float(v) for v in mode_offset],
              "time_offset_frames": frame_offset, "use_altitude": use_altitude,
              "output_reference": ref, **report_check}
    (output / "georef_stats.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"[GPS] Recalage positions ({alignment}) : {int(inliers.sum())}/{int(sampled.sum())} inliers, "
          f"RMS {rmse:.2f} m ; repère ENU local.", flush=True)
    if duplicates:
        removed = mode == "align" or fallback_applied
        print(f"[GPS] Véhicule à l'arrêt : {len(duplicates)} image(s) {'retirée(s)' if removed else 'ignorée(s)'} "
              f"(GPS à moins de {STATIONARY_RADIUS * 100:.0f} cm d'une image conservée, doublon) ; "
              f"hors des seuils de cohérence du SfM.", flush=True)
        for line in duplicate_blocks(names, owner):
            print(f"[GPS]   {line}", flush=True)
    if outliers:
        outcome = "conservées dans le modèle (dérive GPS tolérée)" if align_method == "offset-mode" else "exclues du contrôle"
        print(f"[GPS][ALERTE] {len(outliers)} image(s) au-delà de {max_error} m, {outcome} : "
              f"{', '.join(outliers[:5])}{' ...' if len(outliers) > 5 else ''}", flush=True)
    if report_check["scale_check"]["alert"] and (mode == "align" or fallback_applied):
        print(f"[GPS] Échelle SfM/positions : médiane des paires {report_check['scale_check']['median']:.4f} ; "
              f"corrigée par le recalage (échelle appliquée ×{sim[0]:.4f}).", flush=True)
    elif report_check["scale_check"]["alert"]:
        print(f"[GPS][ALERTE] Échelle SfM/positions : médiane des paires {report_check['scale_check']['median']:.4f} "
              f"(écart > {MAX_PAIR_SCALE_DEVIATION * 100:.0f} %). Le SfM n'est pas métrique au regard des positions.",
              flush=True)
    if report_check.get("method_gap_alert"):
        print(f"[GPS][ALERTE] Recalage libre et recalage à verticale imposée divergent : écart "
              f"{report_check['method_gap_m']:.2f} m ({report_check['method_gap_ratio'] * 100:.1f} % de l'étalement), "
              f"verticale SfM inclinée de {report_check['vertical_tilt_deg']:.1f}° par rapport à l'ENU. "
              f"Vérifier que le SfM est gravité-aligné et que les positions sont cohérentes.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sparse", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="Sortie géoréférencée ; requise sauf contrôle --positions")
    parser.add_argument("--crs", dest="epsg", type=epsg_code, default=2154)
    parser.add_argument("--positions", type=Path,
                        help="Positions métriques `image X Y Z` ; sans ce fichier, recalage sur les GPS EXIF")
    parser.add_argument("--max-error", type=float, default=5.0,
                        help="--positions : erreur admise par image (mètres) ; au-delà, l'image est un outlier signalé")
    parser.add_argument("--max-shift", type=float, default=0.5,
                        help="--positions, check : décalage médian maximal (mètres) avant refus")
    parser.add_argument("--mode", choices=("check", "fallback", "align"), default="check",
                        help="--positions : check refuse un SfM décalé au-delà de --max-shift, sortie inchangée ; "
                             "fallback recale sans tolérance seulement un SfM non métrique (gauge.txt metric 0) ; "
                             "align recale le SfM sur les positions")
    parser.add_argument("--sparse-origin", choices=("positions", "registered-mean"), default="positions",
                        help="--positions : positions, le sparse est déjà dans le repère des positions "
                             "(SFM_SP_POSITIONS_MODE=gauge) ; registered-mean, repère ENU de Spirula centré sur la "
                             "moyenne des GPS des images enregistrées (SFM_SP_POSITIONS_MODE=prior)")
    parser.add_argument("--vertical-method", choices=tuple(VERTICAL_METHODS), default="fit",
                        help="--positions, repli si l'étalement ne fixe pas la verticale : fit suppose Z SfM = Z ENU ; "
                             "tilt ajoute au recalage vertical la pente longitudinale du SfM (roulis supposé nul) ; manhattan-world et image-orientation orientent le SfM sur la gravité (colmap "
                             "model_orientation_aligner, --images requis)")
    parser.add_argument("--colmap-bin", default="colmap", help="binaire COLMAP pour --vertical-method image-orientation")
    parser.add_argument("--time-offset", choices=("true", "false"), default="false",
                        help="--positions : estimer et corriger le décalage temporel GPS/images (en nombre d'images, "
                             "d'après le numéro de frame du nom) avant le recalage")
    parser.add_argument("--use-altitude", choices=("true", "false"), default="true",
                        help="--positions : false évalue consensus, décalage temporel, inliers et RMS en horizontal "
                             "seulement (l'altitude GPS reste utilisée pour la translation verticale du recalage)")
    parser.add_argument("--use-non-geolocalized-images", choices=("true", "false"), default="false",
                         help="--positions : conserver dans le modèle les images reconstruites sans position GPS, "
                            "en les excluant du recalage")
    parser.add_argument("--align-method", choices=ALIGN_METHODS, default="offset-mode",
                        help="--positions : consensus = translation moyenne des inliers du RANSAC (seuil --max-error) ; "
                             "offset-mode = rotation/échelle sur un consensus large (3 m), translation = mode des écarts GPS - SfM")
    parser.add_argument("--debug-geojson", type=Path,
                        help="--positions : dossier où écrire gps/sfm/links.geojson (diagnostic, WGS84)")
    parser.add_argument("--projection", type=Path,
                        help="EXIF : projection équirectangulaire ; sans ce fichier, les images sont traitées en perspective.")
    parser.add_argument("--images", type=Path, help="EXIF : dossier des images, requis sans --projection.")
    parser.add_argument("--metadata", type=Path, help="EXIF : dossier des métadonnées.")
    parser.add_argument("--allow-missing", action="store_true", help="EXIF : conserver le SfM si le recalage échoue.")
    parser.add_argument("--check", action="store_true", help="EXIF : vérifier la sortie existante sans la recalculer.")
    args = parser.parse_args()
    try:
        if args.positions is not None:
            if args.mode in ("align", "fallback") and args.output is None:
                parser.error(f"--output requis en mode {args.mode}.")
            run_positions(args.sparse, args.output, args.positions, args.epsg, args.max_error, args.mode,
                          args.sparse_origin, args.max_shift, args.vertical_method, args.colmap_bin, args.images,
                          args.time_offset == "true", args.use_altitude == "true", args.debug_geojson, args.align_method,
                          args.use_non_geolocalized_images == "true")
            return
        if args.output is None:
            parser.error("--output requis sans --positions")
        if args.projection is None and args.images is None:
            parser.error("--images est requis sans --projection")
        run_exif(args.projection, args.sparse, args.output, args.epsg, args.metadata,
                 args.allow_missing, args.check, args.images)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"[ERREUR] Géoréférencement GPS : {error}")


if __name__ == "__main__":
    main()
