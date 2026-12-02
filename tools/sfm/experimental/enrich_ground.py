#!/usr/bin/env python3
"""EXPÉRIMENTAL : enrichissement synthétique du sol d'un sparse COLMAP géoréférencé (repère ENU, Z vers le haut).

1. Surface du sol : par cellule (CELL m), percentile PERCENTILE des Z ; lissage gaussien normalisé (SMOOTH cellules).
2. Zones à compléter : cellules couvertes par la surface où moins de MIN_POINTS points sont dans la bande
   BAND_MIN..BAND_MAX mètres au-dessus du sol.
3. Dans ces cellules, DENSITY points/m² posés sur la surface lisse.
4. Chaque point synthétique est projeté dans les images posées qui le voient (devant la caméra, dans le cadre,
   à moins de MAX_DISTANCE m). Chaque observation devient un point 2D de l'image et un élément du track du point.
   Le découpage affecte donc le point au bloc de ses images, comme pour les points SfM.

Limite : pas de test d'occultation (un point derrière un bâtiment reste observé).
Usage : enrich_ground.py --input SPARSE_DIR --output OUT_DIR [options]
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pycolmap
from scipy.ndimage import gaussian_filter, map_coordinates

PINHOLE_MODELS = ("PINHOLE", "SIMPLE_PINHOLE", "OPENCV", "RADIAL", "SIMPLE_RADIAL")


def ground_surface(xy, z, origin, cell, percentile, min_points, smooth):
    """Grille de Z du sol (NaN hors support) ; support = cellules proches d'au moins un échantillon."""
    ij = np.floor((xy - origin) / cell).astype(int)
    shape = tuple(ij.max(axis=0) + 1)
    flat = np.ravel_multi_index((ij[:, 0], ij[:, 1]), shape)
    order = np.argsort(flat, kind="stable")
    flat_sorted, z_sorted = flat[order], z[order]
    starts = np.flatnonzero(np.r_[True, flat_sorted[1:] != flat_sorted[:-1]])
    ends = np.r_[starts[1:], len(flat_sorted)]
    low = np.zeros(shape[0] * shape[1])
    valid = np.zeros(shape[0] * shape[1])
    for start, end in zip(starts, ends):
        if end - start >= min_points:
            low[flat_sorted[start]] = np.percentile(z_sorted[start:end], percentile)
            valid[flat_sorted[start]] = 1.0
    low, valid = low.reshape(shape), valid.reshape(shape)
    if not valid.any():
        return None
    if smooth > 0:
        num = gaussian_filter(low * valid, smooth, mode="constant")
        den = gaussian_filter(valid, smooth, mode="constant")
        return np.where(den > 1e-3, num / np.maximum(den, 1e-12), np.nan)
    return np.where(valid > 0, low, np.nan)


def sample_surface(surface, origin, cell, xy):
    """Z du sol aux positions xy, interpolation bilinéaire sur les cellules valides ; NaN hors support."""
    coords = np.stack([(xy[:, 0] - origin[0]) / cell - 0.5, (xy[:, 1] - origin[1]) / cell - 0.5])
    known = np.isfinite(surface).astype(float)
    values = map_coordinates(np.nan_to_num(surface), coords, order=1, mode="nearest")
    weight = map_coordinates(known, coords, order=1, mode="nearest")
    return np.where(weight > 0.5, values, np.nan)


def synthetic_ground(xyz, surface, origin, cell, band_min, band_max, min_points, density, rng):
    ground = sample_surface(surface, origin, cell, xyz[:, :2])
    height = xyz[:, 2] - ground
    in_band = (height >= band_min) & (height <= band_max)
    ij = np.floor((xyz[in_band, :2] - origin) / cell).astype(int)
    count = np.zeros(surface.shape, dtype=int)
    np.add.at(count, (ij[:, 0], ij[:, 1]), 1)
    targets = np.argwhere(np.isfinite(surface) & (count < min_points))
    per_cell = max(1, int(round(density * cell * cell)))
    cells = np.repeat(targets, per_cell, axis=0)
    xy = origin + (cells + rng.random((len(cells), 2))) * cell
    z = sample_surface(surface, origin, cell, xy)
    keep = np.isfinite(z)
    return np.column_stack([xy[keep], z[keep]]), len(targets)


def observations(model, point, max_distance):
    """Images posées qui voient le point : [(image, pixel_xy)]."""
    seen = []
    for image in model.images.values():
        if not image.has_pose:
            continue
        cam = image.camera
        if np.linalg.norm(point - image.projection_center()) > max_distance:
            continue
        if cam.model.name in PINHOLE_MODELS and (image.cam_from_world() * point)[2] <= 0:
            continue
        pixel = np.asarray(image.project_point(point), dtype=float)
        if np.all(np.isfinite(pixel)) and 0 <= pixel[0] < cam.width and 0 <= pixel[1] < cam.height:
            seen.append((image, pixel))
    return seen


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cell", type=float, default=2.0, help="Taille de cellule (m)")
    parser.add_argument("--percentile", type=float, default=5.0, help="Percentile des Z par cellule pour le sol")
    parser.add_argument("--min-ground-points", type=int, default=3, help="Points minimum par cellule pour le sol")
    parser.add_argument("--smooth", type=float, default=3.0, help="Lissage gaussien de la surface (cellules)")
    parser.add_argument("--band-min", type=float, default=0.3, help="Bas de la bande au-dessus du sol (m)")
    parser.add_argument("--band-max", type=float, default=4.0, help="Haut de la bande au-dessus du sol (m)")
    parser.add_argument("--min-points", type=int, default=5, help="Points en bande sous lesquels une cellule est complétée")
    parser.add_argument("--density", type=float, default=4.0, help="Points synthétiques par m² dans les cellules complétées")
    parser.add_argument("--max-distance", type=float, default=30.0, help="Distance max caméra-point pour une observation (m)")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    model = pycolmap.Reconstruction(str(args.input))
    points = list(model.points3D.values())
    if not points:
        raise SystemExit("[ERREUR] points3D vides : enrichissement impossible.")
    xyz = np.array([p.xyz for p in points], dtype=float)
    origin = xyz[:, :2].min(axis=0)
    surface = ground_surface(xyz[:, :2], xyz[:, 2], origin, args.cell,
                             args.percentile, args.min_ground_points, args.smooth)
    if surface is None:
        raise SystemExit("[ERREUR] Aucune cellule de sol : augmenter --cell ou baisser --min-ground-points.")
    added, targets = synthetic_ground(xyz, surface, origin, args.cell, args.band_min, args.band_max,
                                      args.min_points, args.density, np.random.default_rng(args.seed))

    created = skipped = 0
    for row in added:
        point = np.asarray(row, dtype=float)
        seen = observations(model, point, args.max_distance)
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
        point_id = model.add_point3D(point, track, np.array([128, 128, 128], dtype=np.uint8))
        for image, index in slots:
            image.set_point3D_for_point2D(index, point_id)
        created += 1

    args.output.mkdir(parents=True, exist_ok=True)
    model.write(str(args.output))
    stats = {
        "input_points": len(points), "candidate_points": len(added), "added_points": created,
        "skipped_single_view": skipped, "completed_cells": int(targets), "cell_m": args.cell,
        "percentile": args.percentile, "smooth_cells": args.smooth, "band_m": [args.band_min, args.band_max],
        "min_points": args.min_points, "density_per_m2": args.density, "max_distance_m": args.max_distance,
        "ground_z_min": float(np.nanmin(surface)), "ground_z_max": float(np.nanmax(surface)),
    }
    (args.output / "ground_enrich.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(f"[sol] {len(points)} points existants, {created} ajoutés avec observations "
          f"({skipped} écartés, <2 vues) dans {targets} cellules -> {args.output}", flush=True)


if __name__ == "__main__":
    main()
