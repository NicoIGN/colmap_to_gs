"""Repères d'un modèle géoréférencé et lecture d'un LiDAR LAS/LAZ dans ce repère.

Un modèle (COLMAP ou splat) est exprimé dans le repère de son `output_reference` :
- `local_ENU` : East/North/Up en mètres autour de `origin_lat_lon_height` ;
- `projected` : coordonnées du CRS projeté moins `origin_projected`.

Les altitudes LiDAR sont prises telles quelles (comme le viewer) : le LiDAR et le modèle
doivent partager la même référence verticale.
"""

import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.libs.python.crs import epsg_code, normalize_crs  # noqa: E402
from tools.libs.python.splat_metadata import load_gauge_reference  # noqa: E402

DEFAULT_CRS = "EPSG:2154"
# Bruit bas/haut (7, 18), artefacts (65) et points virtuels (66) du LiDAR HD.
EXCLUDED_CLASSES = (7, 18, 65, 66)
CHUNK_POINTS = 1_000_000


def enu_rotation(lat, lon):
    """Matrice (3,3) : ECEF -> ENU (lignes East, North, Up)."""
    phi, lam = np.radians(lat), np.radians(lon)
    sin_phi, cos_phi, sin_lam, cos_lam = np.sin(phi), np.cos(phi), np.sin(lam), np.cos(lam)
    return np.array([
        [-sin_lam, cos_lam, 0.0],
        [-sin_phi * cos_lam, -sin_phi * sin_lam, cos_phi],
        [cos_phi * cos_lam, cos_phi * sin_lam, sin_phi],
    ])


def load_reference(path, crs=None):
    """Retourne (reference, crs) depuis un metadata.json, un georef_stats.json ou un gauge.txt."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"Géoréférencement introuvable : {path}")
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        reference = data.get("output_reference", data.get("reference"))
        if not isinstance(reference, dict):
            raise ValueError(f"{path.name} : bloc output_reference absent")
    else:
        reference = load_gauge_reference(path, epsg_code(crs or DEFAULT_CRS))
    if crs is None:
        epsg = (reference.get("origin_projected") or {}).get("epsg") or reference.get("epsg")
        crs = normalize_crs(epsg) if epsg else DEFAULT_CRS
    return reference, normalize_crs(crs)


def find_reference(model_dir):
    """Cherche un géoréférencement à côté d'un modèle COLMAP (dossier, puis parent)."""
    for folder in (model_dir, model_dir.parent):
        for name in ("georef_stats.json", "gauge.txt"):
            if (folder / name).is_file():
                return folder / name
    return None


class ModelFrame:
    """Passage entre le CRS projeté du LiDAR (X, Y, altitude) et le repère du modèle."""

    def __init__(self, reference, crs):
        from pyproj import Transformer

        self.reference = reference
        self.crs = normalize_crs(crs)
        self.kind = reference.get("type")
        units = str(reference.get("units", "m")).strip().lower()
        if units not in ("m", "meter", "meters"):
            raise ValueError("Le repère du modèle doit être en mètres.")
        projected = reference.get("origin_projected") or {}
        if self.kind == "local_ENU":
            lat, lon, height = (float(v) for v in reference["origin_lat_lon_height"])
            if abs(lat) > 90 or abs(lon) > 180:
                raise ValueError("origin_lat_lon_height invalide")
            self.origin_geographic = (lat, lon, height)
            self._to_geographic = Transformer.from_crs(self.crs, 4979, always_xy=True)
            self._from_geographic = Transformer.from_crs(4979, self.crs, always_xy=True)
            self._geographic_to_ecef = Transformer.from_crs(4979, 4978, always_xy=True)
            self._ecef_to_geographic = Transformer.from_crs(4978, 4979, always_xy=True)
            self._ecef0 = np.array(self._geographic_to_ecef.transform(lon, lat, height))
            self._rotation = enu_rotation(lat, lon)
        elif self.kind == "projected":
            self.origin_projected = np.array([
                projected.get("origin_x", projected.get("x")),
                projected.get("origin_y", projected.get("y")),
                projected.get("origin_height", projected.get("h", 0.0)),
            ], dtype=np.float64)
            if not np.isfinite(self.origin_projected).all():
                raise ValueError("origin_projected x/y absents pour un repère projeté")
        else:
            raise ValueError(f"Type de référence non géré : {self.kind}")

    def from_lidar(self, points):
        points = np.asarray(points, dtype=np.float64)
        if self.kind == "projected":
            return points - self.origin_projected
        lon, lat, height = self._to_geographic.transform(points[:, 0], points[:, 1], points[:, 2])
        ecef = np.column_stack(self._geographic_to_ecef.transform(lon, lat, height))
        return (ecef - self._ecef0) @ self._rotation.T

    def to_lidar(self, points):
        points = np.asarray(points, dtype=np.float64)
        if self.kind == "projected":
            return points + self.origin_projected
        ecef = points @ self._rotation + self._ecef0
        lon, lat, height = self._ecef_to_geographic.transform(*ecef.T)
        x, y, z = self._from_geographic.transform(lon, lat, height)
        return np.column_stack((x, y, z))

    def shifted_reference(self, translation):
        """Référence dont l'origine est décalée de `translation` (repère du modèle).

        Un splat dont les points p étaient posés à origine + p se retrouve ainsi posé
        à origine + p + translation. Les axes ENU tournent de moins de 1e-6 rad pour
        quelques mètres : négligé.
        """
        translation = np.asarray(translation, dtype=np.float64)
        reference = json.loads(json.dumps(self.reference))
        projected = reference.setdefault("origin_projected", {})
        if self.kind == "projected":
            x, y, h = self.origin_projected + translation
        else:
            ecef = self._ecef0 + translation @ self._rotation
            lon, lat, height = self._ecef_to_geographic.transform(*ecef)
            reference["origin_lat_lon_height"] = [float(lat), float(lon), float(height)]
            x, y = self._from_geographic.transform(lon, lat, height)[:2]
            h = height
        for key, value in (("origin_x", x), ("origin_y", y), ("origin_height", h)):
            if self.kind == "projected" and key not in projected:
                key = {"origin_x": "x", "origin_y": "y", "origin_height": "h"}[key]
            projected[key] = float(value)
        projected.setdefault("epsg", epsg_code(self.crs))
        return reference


def voxel_sample(points, size):
    """Un point par voxel de `size` mètres (premier rencontré)."""
    if len(points) == 0:
        return points
    keys = np.floor(points / size).astype(np.int64)
    _, indices = np.unique(keys, axis=0, return_index=True)
    return points[np.sort(indices)]


def window_corners(frame, window, margin):
    """Emprise XY du modèle (xmin, ymin, xmax, ymax) -> emprise XY dans le CRS du LiDAR."""
    xmin, ymin, xmax, ymax = window
    xs = (xmin - margin, xmax + margin)
    ys = (ymin - margin, ymax + margin)
    zs = (-500.0, 500.0)
    corners = np.array([[x, y, z] for x in xs for y in ys for z in zs])
    projected = frame.to_lidar(corners)[:, :2]
    lower, upper = projected.min(axis=0), projected.max(axis=0)
    return np.concatenate([lower - margin, upper + margin])


def read_lidar(paths, frame, window, *, margin, classes=None, voxel=0.25, log=print):
    """Points LiDAR (repère du modèle) dans l'emprise XY `window` élargie de `margin`.

    Lecture par blocs : seuls les points de l'emprise sont transformés puis conservés,
    sous-échantillonnés par voxel. Retourne un tableau (N, 3).
    """
    import laspy

    xmin, ymin, xmax, ymax = window
    raw_box = window_corners(frame, window, margin)
    kept, total = [], 0
    for path in paths:
        with laspy.open(path) as reader:
            for chunk in reader.chunk_iterator(CHUNK_POINTS):
                x, y, z = np.asarray(chunk.x), np.asarray(chunk.y), np.asarray(chunk.z)
                mask = (x >= raw_box[0]) & (x <= raw_box[2]) & (y >= raw_box[1]) & (y <= raw_box[3])
                classification = np.asarray(chunk.classification)
                if classes is None:
                    mask &= ~np.isin(classification, EXCLUDED_CLASSES)
                else:
                    mask &= np.isin(classification, sorted(classes))
                if not mask.any():
                    continue
                total += int(mask.sum())
                local = frame.from_lidar(np.column_stack((x[mask], y[mask], z[mask])))
                inside = ((local[:, 0] >= xmin - margin) & (local[:, 0] <= xmax + margin)
                          & (local[:, 1] >= ymin - margin) & (local[:, 1] <= ymax + margin))
                if not np.isfinite(local).all():
                    raise ValueError(f"{path} : coordonnées LiDAR non finies")
                kept.append(voxel_sample(local[inside], voxel))
        log(f"[lidar] {Path(path).name} lu : {total} points dans l'emprise approchée", flush=True)
    points = np.concatenate(kept) if kept else np.empty((0, 3))
    points = voxel_sample(points, voxel)
    if len(points) < 100:
        raise ValueError("Emprises disjointes : moins de 100 points LiDAR dans l'emprise du modèle "
                         "(vérifier --lidar-crs, --lidar-classes et le géoréférencement)")
    return points


def robust_window(points, low=1.0, high=99.0):
    """Emprise XY (xmin, ymin, xmax, ymax) en percentiles : ignore les flottants lointains."""
    lower = np.percentile(points[:, :2], low, axis=0)
    upper = np.percentile(points[:, :2], high, axis=0)
    return [float(lower[0]), float(lower[1]), float(upper[0]), float(upper[1])]


def intersect_with_lidar(source, lidar):
    """Garde les points du modèle dans l'emprise XY du LiDAR retenu (l'intersection des 2 emprises)."""
    low, high = lidar[:, :2].min(axis=0), lidar[:, :2].max(axis=0)
    inside = ((source[:, :2] >= low) & (source[:, :2] <= high)).all(axis=1)
    if inside.sum() < 100:
        raise ValueError("Emprises disjointes : moins de 100 points du modèle dans l'emprise LiDAR")
    return source[inside]
