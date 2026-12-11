#!/usr/bin/env python3
"""EXPÉRIMENTAL : enrichissement synthétique du sol d'un sparse COLMAP géoréférencé (repère ENU, Z vers le haut).

Sol (conservateur) :
- échantillons : par cellule de SAMPLE_CELL m, le Z le plus bas des points, seulement si la cellule compte au moins
  SAMPLE_MIN_POINTS points et si ce Z n'est pas à plus de SAMPLE_OUTLIER_M sous la médiane de la cellule ;
- surface : polynôme de degré 2 (plan si moins de 6 échantillons) ajusté par moindres carrés (SFM_GROUND_SURFACE_MODEL=poly2),
  ou moyenne à noyau gaussien (SFM_GROUND_SURFACE_MODEL=gaussian, BANDWIDTH m). Elle peut dépasser [Zmin, Zmax] des
  échantillons : les points posés au-delà de SFM_GROUND_OVERSHOOT_TOLERANCE_M sont écartés.
  Elle ne se prolonge jamais hors de l'enveloppe convexe des échantillons en XY (triangulation de Delaunay).

Densification : dans l'enveloppe convexe, les cellules de CELL_FILL m contenant moins de MIN_BAND_POINTS points dans
la bande BAND_MIN..BAND_MAX au-dessus de la surface reçoivent DENSITY points/m² posés sur la surface.

Chaque point synthétique est projeté dans les images posées qui le voient (devant la caméra, dans le cadre, à moins
de MAX_DISTANCE m) ; chaque observation devient un point 2D de l'image et un élément du track du point, donc le
découpage le place selon ses images. Pas de test d'occultation.

Seuls --density (SFM_GROUND_DENSITY), --seed et le rayon --max-camera-distance (SFM_GROUND_MAX_CAMERA_DISTANCE_M)
sont pilotables ; le reste est fixé ci-dessous. Un point synthétique n'est ajouté que s'il se trouve à moins de ce
rayon planimétrique (XY, sans Z) d'au moins un centre de caméra posée.
Usage : enrich_ground.py --input SPARSE_DIR --output OUT_DIR --density D
"""

import argparse
import json
import shutil
from pathlib import Path

import numpy as np
import pycolmap
from scipy.spatial import Delaunay, QhullError, cKDTree

SAMPLE_CELL = 5.0
SAMPLE_MIN_POINTS = 3
SAMPLE_OUTLIER_M = 1.0
BANDWIDTH = 5.0
NEIGHBORS = 16
BAND_MIN = 0.3
BAND_MAX = 4.0
CELL_FILL = 2.0
MIN_BAND_POINTS = 5
MAX_DISTANCE = 30.0
PINHOLE_MODELS = ("PINHOLE", "SIMPLE_PINHOLE", "OPENCV", "RADIAL", "SIMPLE_RADIAL")


def ground_samples(xyz):
    """Un échantillon (x, y, z) par cellule SAMPLE_CELL, Z le plus bas, avec garde-fous contre les outliers bas."""
    origin = xyz[:, :2].min(axis=0)
    ij = np.floor((xyz[:, :2] - origin) / SAMPLE_CELL).astype(int)
    order = np.lexsort((ij[:, 1], ij[:, 0]))
    ij_sorted, z_sorted, xy_sorted = ij[order], xyz[order, 2], xyz[order, :2]
    change = np.r_[True, np.any(ij_sorted[1:] != ij_sorted[:-1], axis=1)]
    starts = np.flatnonzero(change)
    ends = np.r_[starts[1:], len(order)]
    samples = []
    for start, end in zip(starts, ends):
        if end - start < SAMPLE_MIN_POINTS:
            continue
        z = z_sorted[start:end]
        if np.median(z) - z.min() > SAMPLE_OUTLIER_M:
            continue
        samples.append((xy_sorted[start:end][np.argmin(z)], z.min()))
    if not samples:
        return None
    return np.array([np.r_[xy, z] for xy, z in samples])


class GroundSurface:
    """Moyenne gaussienne des échantillons voisins : dans [Zmin, Zmax] des échantillons."""

    def __init__(self, samples):
        self.samples = samples
        self.tree = cKDTree(samples[:, :2])
        self.zmin, self.zmax = samples[:, 2].min(), samples[:, 2].max()
        self.hull = Delaunay(samples[:, :2])

    def height(self, xy):
        return self.gaussian_height(xy)

    def gaussian_height(self, xy):
        k = min(NEIGHBORS, len(self.samples))
        dist, idx = self.tree.query(xy, k=k, distance_upper_bound=3 * BANDWIDTH)
        valid = np.isfinite(dist)
        weight = np.where(valid, np.exp(-(np.where(valid, dist, 0.0) / BANDWIDTH) ** 2), 0.0)
        total = weight.sum(axis=1)
        z = self.samples[np.where(valid, idx, 0), 2]
        value = (weight * z).sum(axis=1) / np.maximum(total, 1e-300)
        inside = self.hull.find_simplex(xy) >= 0
        return np.where((total > 1e-12) & inside, value, np.nan)


class PolynomialGroundSurface(GroundSurface):
    """Polynôme de degré 2 (plan si moins de 6 échantillons) ajusté aux échantillons par moindres carrés."""

    def __init__(self, samples):
        super().__init__(samples)
        self.center = samples[:, :2].mean(axis=0)
        self.scale = max(float(np.ptp(samples[:, :2], axis=0).max()) / 2.0, 1e-3)
        self.degree = 2 if len(samples) >= 6 else 1
        design = self.features(samples[:, :2])
        self.coefficients, *_ = np.linalg.lstsq(design, samples[:, 2], rcond=None)

    def features(self, xy):
        u, v = ((xy - self.center) / self.scale).T
        columns = [np.ones_like(u), u, v]
        if self.degree == 2:
            columns += [u * u, u * v, v * v]
        return np.column_stack(columns)

    def height(self, xy):
        z = self.features(xy) @ self.coefficients
        inside = self.hull.find_simplex(xy) >= 0
        return np.where(inside, z, np.nan)


def make_surface(samples, model="poly2"):
    if model == "gaussian":
        return GroundSurface(samples)
    return PolynomialGroundSurface(samples)


def near_camera_mask(points, centers, radius):
    """Vrai pour les points à moins de radius (distance planimétrique XY) d'un centre de caméra."""
    if len(centers) == 0 or len(points) == 0:
        return np.zeros(len(points), dtype=bool)
    dist, _ = cKDTree(centers[:, :2]).query(points[:, :2], k=1)
    return dist <= radius


def observations(model, point):
    """Images posées qui voient le point : [(image, pixel_xy)]."""
    seen = []
    for image in model.images.values():
        if not image.has_pose:
            continue
        cam = image.camera
        if np.linalg.norm(point - image.projection_center()) > MAX_DISTANCE:
            continue
        if cam.model.name in PINHOLE_MODELS and (image.cam_from_world() * point)[2] <= 0:
            continue
        pixel = np.asarray(image.project_point(point), dtype=float)
        if np.all(np.isfinite(pixel)) and 0 <= pixel[0] < cam.width and 0 <= pixel[1] < cam.height:
            seen.append((image, pixel))
    return seen


def synthetic_points(xyz, surface, density, rng, overshoot_tolerance=0.02):
    """Points posés sur la surface dans l'enveloppe convexe, là où la bande au-dessus est vide."""
    existing_ground = surface.height(xyz[:, :2])
    band = (xyz[:, 2] - existing_ground >= BAND_MIN) & (xyz[:, 2] - existing_ground <= BAND_MAX)
    origin = surface.samples[:, :2].min(axis=0)
    span = np.ceil((surface.samples[:, :2].max(axis=0) - origin) / CELL_FILL).astype(int) + 1
    band_ij = np.floor((xyz[band, :2] - origin) / CELL_FILL).astype(int)
    count = np.zeros(span, dtype=int)
    np.add.at(count, (band_ij[:, 0], band_ij[:, 1]), 1)
    centers = np.argwhere(np.ones(span, dtype=bool))
    centers_xy = origin + (centers + 0.5) * CELL_FILL
    in_hull = surface.hull.find_simplex(centers_xy) >= 0
    targets = centers[in_hull & (count[centers[:, 0], centers[:, 1]] < MIN_BAND_POINTS)]
    per_cell = max(1, int(round(density * CELL_FILL * CELL_FILL)))
    cells = np.repeat(targets, per_cell, axis=0)
    xy = origin + (cells + rng.random((len(cells), 2))) * CELL_FILL
    xy = xy[surface.hull.find_simplex(xy) >= 0]
    z = surface.height(xy)
    # Une surface peut dépasser l'intervalle Z des échantillons : on écarte les points au-delà de la tolérance.
    keep = np.isfinite(z) & (z >= surface.zmin - overshoot_tolerance) & (z <= surface.zmax + overshoot_tolerance)
    xy, z = xy[keep], z[keep]
    return np.column_stack([xy, z]), len(targets)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--density", type=float, required=True, help="Points synthétiques par m² (SFM_GROUND_DENSITY)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--surface-model", choices=("poly2", "gaussian"), default="poly2",
                        help="Surface du sol (SFM_GROUND_SURFACE_MODEL)")
    parser.add_argument("--overshoot-tolerance", type=float, default=0.02,
                        help="Dépassement toléré (m) au-delà de Zmin/Zmax des échantillons (SFM_GROUND_OVERSHOOT_TOLERANCE_M)")
    parser.add_argument("--max-camera-distance", type=float, default=4.0,
                        help="Distance max (m) entre un point synthétique et un centre de caméra (SFM_GROUND_MAX_CAMERA_DISTANCE_M)")
    args = parser.parse_args()

    model = pycolmap.Reconstruction(str(args.input))
    points = list(model.points3D.values())
    if not points:
        raise SystemExit("[ERREUR] points3D vides : enrichissement impossible.")
    xyz = np.array([p.xyz for p in points], dtype=float)
    samples = ground_samples(xyz)
    if samples is None or len(samples) < 3:
        raise SystemExit("[ERREUR] Pas assez d'échantillons de sol fiables : enrichissement annulé.")
    try:
        surface = make_surface(samples, args.surface_model)
    except QhullError:
        raise SystemExit("[ERREUR] Échantillons de sol colinéaires : enrichissement annulé.")

    added, targets = synthetic_points(xyz, surface, args.density, np.random.default_rng(args.seed),
                                      args.overshoot_tolerance)
    centers = np.array([image.projection_center() for image in model.images.values() if image.has_pose], dtype=float)
    near = near_camera_mask(added, centers, args.max_camera_distance)
    far = int(len(added) - near.sum())
    added = added[near]

    created = skipped = 0
    for row in added:
        seen = observations(model, row)
        if len(seen) < 2:
            skipped += 1
            continue
        track = pycolmap.Track()
        slots = []
        for image, pixel in seen:
            image.points2D.append(pycolmap.Point2D(pixel))
            index = len(image.points2D) - 1
            slots.append((image, index))
            track.add_element(image.image_id, index)
        point_id = model.add_point3D(row, track, np.array([128, 128, 128], dtype=np.uint8))
        for image, index in slots:
            image.set_point3D_for_point2D(index, point_id)
        created += 1

    args.output.mkdir(parents=True, exist_ok=True)
    model.write(str(args.output))
    for optional in ("gauge.txt", "rigs.bin", "frames.bin"):
        if (args.input / optional).is_file():
            shutil.copyfile(args.input / optional, args.output / optional)
    stats = {
        "input_points": len(points), "ground_samples": len(samples), "added_points": created,
        "skipped_single_view": skipped, "skipped_far_from_camera": far, "max_camera_distance_m": args.max_camera_distance,
        "filled_cells": int(targets), "density_per_m2": args.density,
        "ground_z_bounds": [float(surface.zmin), float(surface.zmax)],
    }
    (args.output / "ground_enrich.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(f"[sol] {len(points)} points existants, {len(samples)} échantillons de sol, {created} points ajoutés "
          f"({skipped} écartés, <2 vues ; {far} écartés, hors rayon caméra) dans {targets} cellules -> {args.output}",
          flush=True)


if __name__ == "__main__":
    main()
