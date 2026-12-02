#!/usr/bin/env python3
"""EXPÉRIMENTAL : enrichissement synthétique du sol d'un sparse COLMAP géoréférencé (repère ENU, Z vers le haut).

1. Surface du sol : par cellule (CELL m), percentile PERCENTILE des Z ; lissage gaussien normalisé (SMOOTH cellules).
2. Zones à compléter : cellules couvertes par la surface où moins de MIN_POINTS points sont dans la bande
   BAND_MIN..BAND_MAX mètres au-dessus du sol.
3. Dans ces cellules, DENSITY points/m² posés sur la surface lisse, en gris, sans track.

Les points ajoutés n'ont pas de track : ils servent à l'initialisation de l'entraînement, pas au découpage.
cameras.bin et images.bin sont copiés tels quels ; seul points3D.bin est écrit.
Usage : enrich_ground.py --input SPARSE_DIR --output OUT_DIR [options]
"""

import argparse
import json
import shutil
import struct
from pathlib import Path

import numpy as np
import pycolmap
from scipy.ndimage import gaussian_filter, map_coordinates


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
        support = den > 1e-3
        surface = np.where(support, num / np.maximum(den, 1e-12), np.nan)
    else:
        surface = np.where(valid > 0, low, np.nan)
    return surface


def sample_surface(surface, origin, cell, xy):
    """Z du sol aux positions xy, interpolation bilinéaire sur les cellules valides ; NaN hors support."""
    coords = np.stack([(xy[:, 0] - origin[0]) / cell - 0.5, (xy[:, 1] - origin[1]) / cell - 0.5])
    known = np.isfinite(surface).astype(float)
    values = map_coordinates(np.nan_to_num(surface), coords, order=1, mode="nearest")
    weight = map_coordinates(known, coords, order=1, mode="nearest")
    return np.where(weight > 0.5, values, np.nan)


def enrich(xyz, surface, origin, cell, band_min, band_max, min_points, density, rng):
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


def write_points3d(path, points):
    """points : liste de (xyz, rgb, error, track[(image_id, point2D_idx)]), identifiants 1..N."""
    chunks = [struct.pack("<Q", len(points))]
    for index, (xyz, rgb, error, track) in enumerate(points, start=1):
        chunks.append(struct.pack("<Qddd3BdQ", index, *xyz, *rgb, error, len(track)))
        for image_id, point2d in track:
            chunks.append(struct.pack("<II", image_id, point2d))
    path.write_bytes(b"".join(chunks))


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
    added, targets = enrich(xyz, surface, origin, args.cell, args.band_min, args.band_max,
                            args.min_points, args.density, np.random.default_rng(args.seed))

    args.output.mkdir(parents=True, exist_ok=True)
    for name in ("cameras.bin", "images.bin"):
        shutil.copy(args.input / name, args.output / name)
    existing = [
        (p.xyz, p.color, p.error if p.has_error else 0.0,
         [(e.image_id, e.point2D_idx) for e in p.track.elements])
        for p in points
    ]
    synthetic = [(row[:3], (128, 128, 128), 0.0, []) for row in added]
    write_points3d(args.output / "points3D.bin", existing + synthetic)

    stats = {
        "input_points": len(points), "added_points": len(added), "completed_cells": int(targets),
        "cell_m": args.cell, "percentile": args.percentile, "smooth_cells": args.smooth,
        "band_m": [args.band_min, args.band_max], "min_points": args.min_points,
        "density_per_m2": args.density,
        "ground_z_min": float(np.nanmin(surface)), "ground_z_max": float(np.nanmax(surface)),
    }
    (args.output / "ground_enrich.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(f"[sol] {len(points)} points existants, {len(added)} ajoutés dans {targets} cellules "
          f"({args.cell} m, {args.density}/m²) -> {args.output}", flush=True)


if __name__ == "__main__":
    main()
