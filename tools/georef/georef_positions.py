#!/usr/bin/env python3
"""Géoréférencer un sparse SfM (quel que soit le backend) sur un fichier de positions métriques.

Le fichier (SFM_SP_POSITIONS) contient `image X Y Z` en mètres ENU autour de l'origine
écrite dans son en-tête `# origin_lat/lon/alt`. Sortie : sparse recalé, gauge.txt à l'origine
et georef_stats.json, lisibles comme un géoréférencement GPS.
"""

import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np
import pycolmap

sys.path.insert(0, str(Path(__file__).resolve().parent))
from georef_colmap_from_gpx import apply_sim, projection_reference, robust_sim3
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sfm" / "spirula"))
from gps_to_metric_positions import read_header_crs, read_header_origin, to_local_enu, write_gauge
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs" / "python"))
from crs import epsg_code  # noqa: E402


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
# Translation maximale (m) du sparse par rapport aux positions d'entrée, en mode check.
# Consensus minimal (images sous --max-error) pour accepter le recalage : au moins MIN_INLIERS et
# MIN_INLIER_RATIO des images. Un échantillon de 3 positions définit toujours une similitude exacte,
# d'où un minimum supérieur à 3.
MIN_INLIERS = 4
MIN_INLIER_RATIO = 0.5
RANSAC_ITERATIONS = 200


def method_gap(local, free_sim, vertical_sim):
    """Écart maximal (m) entre les deux recalages appliqués aux centres SfM, et inclinaison de la verticale SfM."""
    gap = float(np.max(np.linalg.norm(apply_sim(local, free_sim) - apply_sim(local, vertical_sim), axis=1)))
    tilt = math.degrees(math.acos(min(1.0, max(-1.0, float(free_sim[1][2, 2])))))
    return gap, tilt


def ransac_inliers(local, target, fit, threshold):
    """Plus grand consensus (erreur ≤ threshold) obtenu depuis des échantillons de 3 positions."""
    rng = np.random.default_rng(0)
    best = np.zeros(len(local), dtype=bool)
    for _ in range(RANSAC_ITERATIONS):
        pick = rng.choice(len(local), 3, replace=False)
        try:
            sim = fit(local[pick], target[pick])
        except (ValueError, np.linalg.LinAlgError):
            continue
        mask = np.linalg.norm(apply_sim(local, sim) - target, axis=1) <= threshold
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


def run(sparse, output, positions_path, epsg, max_error, mode="check", sparse_origin="positions", max_shift=0.5):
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
        raise ValueError(f"{len(missing)} image(s) du sparse sans position dans {positions_path.name} "
                         f"(exemples : {', '.join(missing[:3])}). Toutes les images doivent être géoréférencées.")
    names = sorted(centers)
    if len(names) < 3:
        raise ValueError(f"{len(names)} image(s) du sparse trouvée(s) dans les positions (au moins 3 requises).")
    local = np.array([np.median(centers[name], axis=0) for name in names])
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
    else:
        alignment = "sim3"
        for points in (local, target):
            singular = np.linalg.svd(points - points.mean(axis=0), compute_uv=False)
            if singular[0] <= 0 or singular[1] < singular[0] * 1e-6:
                raise ValueError("Trajectoire des positions ou du SfM quasi rectiligne : recalage ambigu.")
        fit = robust_sim3
    consensus = ransac_inliers(local, target, fit, max_error)
    if int(consensus.sum()) < max(MIN_INLIERS, MIN_INLIER_RATIO * len(names)):
        raise ValueError(f"Recalage incohérent : {int(consensus.sum())} image(s) sous {max_error} m "
                         f"sur {len(names)} (minimum {max(MIN_INLIERS, MIN_INLIER_RATIO * len(names)):.0f} requises).")
    sim = fit(local[consensus], target[consensus])
    report_check = {}
    if alignment == "sim3":
        gap, tilt = method_gap(local[consensus], sim, fit_vertical_sim(local[consensus], target[consensus]))
        gap_ratio = float(gap / spread[0])
        report_check = {"method_gap_m": gap, "method_gap_ratio": gap_ratio, "vertical_tilt_deg": tilt,
                        "method_gap_alert": bool(gap_ratio > MAX_METHOD_GAP_RATIO)}
    residuals = np.linalg.norm(apply_sim(local, sim) - target, axis=1)
    inliers = residuals <= max_error
    outliers = [name for name, ok in zip(names, inliers) if not ok]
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
    if mode == "align" or fallback_applied:
        sim_model = (sim[0], sim[1], sim[2] + sim[0] * sim[1] @ offset)
        model.transform(pycolmap.Sim3d(sim_model[0], pycolmap.Rotation3d(sim_model[1]), sim_model[2]))
        discarded = [image for image in model.images.values()
                     if image.has_pose and match_position(image.name, positions) in outliers]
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
              "position_count": len(names), "inlier_count": int(inliers.sum()), "outlier_images": outliers,
              "rmse_m": rmse, "max_error_m": maximum, "shift_m": shift,
              "output_reference": ref, **report_check}
    (output / "georef_stats.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"[GPS] Recalage positions ({alignment}) : {int(inliers.sum())}/{len(names)} inliers, "
          f"RMS {rmse:.2f} m ; repère ENU local.", flush=True)
    if outliers:
        print(f"[GPS][ALERTE] {len(outliers)} image(s) au-delà de {max_error} m, exclues du contrôle : "
              f"{', '.join(outliers[:5])}{' ...' if len(outliers) > 5 else ''}", flush=True)
    if report_check.get("method_gap_alert"):
        print(f"[GPS][ALERTE] Recalage libre et recalage à verticale imposée divergent : écart "
              f"{report_check['method_gap_m']:.2f} m ({report_check['method_gap_ratio'] * 100:.1f} % de l'étalement), "
              f"verticale SfM inclinée de {report_check['vertical_tilt_deg']:.1f}° par rapport à l'ENU. "
              f"Vérifier que le SfM est gravité-aligné et que les positions sont cohérentes.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sparse", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="Sortie géoréférencée ; absente en contrôle seul")
    parser.add_argument("--positions", type=Path, required=True)
    parser.add_argument("--crs", dest="epsg", type=epsg_code, default=2154)
    parser.add_argument("--max-error", type=float, default=5.0,
                        help="Erreur admise par image (mètres) : au-delà, l'image est un outlier signalé")
    parser.add_argument("--max-shift", type=float, default=0.5,
                        help="check : décalage médian maximal (mètres) avant refus ; au-delà, sortie inchangée")
    parser.add_argument("--mode", choices=("check", "fallback", "align"), default="check",
                        help="check : refuse un SfM décalé au-delà de --max-shift, sortie inchangée ; "
                             "fallback : recale sans tolérance seulement un SfM non métrique (gauge.txt metric 0) ; "
                             "align : recale le SfM sur les positions")
    parser.add_argument("--sparse-origin", choices=("positions", "registered-mean"), default="positions",
                        help="positions : le sparse est déjà dans le repère des positions (SFM_SP_POSITIONS_MODE=gauge) ; "
                             "registered-mean : repère ENU de Spirula centré sur la moyenne des GPS des images "
                             "enregistrées (SFM_SP_POSITIONS_MODE=prior)")
    args = parser.parse_args()
    if args.mode in ("align", "fallback") and args.output is None:
        sys.exit(f"[ERREUR] --output requis en mode {args.mode}.")
    try:
        run(args.sparse, args.output, args.positions, args.epsg, args.max_error, args.mode, args.sparse_origin,
            args.max_shift)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"[ERREUR] Géoréférencement par positions : {error}")


if __name__ == "__main__":
    main()
