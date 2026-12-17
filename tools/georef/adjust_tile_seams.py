#!/usr/bin/env python3
"""Post-traitement du mode GRID : raccorde des dalles géoréférencées voisines par moindres carrés.

Entrées : le dossier des splats d'un GRID (`<dalle>.splat` et `<dalle>.metadata.json`) et le dossier colmap
rapatrié (`<dalle>/{cameras,images,points3D}.bin`, ou `<dalle>_model_N/` pour une dalle à plusieurs modèles SfM,
éventuellement en sous-dossiers de blocs ; toutes les images d'une dalle servent à la même correction).
Une image présente dans plusieurs dalles (marge de calcul) a une pose par dalle : l'écart entre ces poses mesure
le défaut de raccord. Chaque dalle reçoit une transformation (translation ; translation + lacet + échelle ; ou translation + rotation 3D) qui
minimise ces écarts sur l'ensemble des dalles, avec un terme faible vers la position géoréférencée d'origine.

Sorties (dossier --output) : splats corrigés, leur `.metadata.json` (bloc `seam_adjustment`) et `seam_report.json`.
Les rotations et échelles des splats ne changent qu'avec --model similarity ou rigid (rigid : rotation seule).
"""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import sys
import tempfile

import numpy as np
import pycolmap
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.export.filter_splat_by_bbox import enu_to_projected_function  # noqa: E402
from tools.export.filter_splats import SPLAT_DTYPE  # noqa: E402
from tools.libs.python.splat_metadata import build_metadata, splat_extent  # noqa: E402

MODELS = ("translation", "similarity", "rigid")
PARAMETER_COUNT = {"translation": 3, "similarity": 5, "rigid": 6}
BATCH = 1_000_000
LEVER_ARM = 100.0  # m : lacet (rad) et échelle (sans unité) sont rappelés comme un déplacement de cet ordre


def load_tiles(splat_dir, colmap_dir, epsg):
    tiles = {}
    for splat in sorted(Path(splat_dir).glob("*.splat")):
        metadata_path = splat.with_name(f"{splat.stem}.metadata.json")
        if not metadata_path.is_file():
            raise ValueError(f"Métadonnées absentes : {metadata_path.name}")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        reference = metadata.get("output_reference")
        if not isinstance(reference, dict):
            raise ValueError(f"{metadata_path.name} : bloc output_reference absent")
        # Une dalle à plusieurs modèles SfM : <dalle>/ ou <dalle>_model_N/, chacun éventuellement en blocs.
        roots = [Path(colmap_dir) / splat.stem, *sorted(Path(colmap_dir).glob(f"{splat.stem}_model_*"))]
        models = [path.parent for root in roots for path in sorted(root.rglob("images.bin"))]
        if not models:
            print(f"[AVERTISSEMENT] {splat.stem} : aucun sparse dans {colmap_dir}, dalle laissée telle quelle.",
                  flush=True)
        to_projected = enu_to_projected_function(reference, epsg)
        centers = {}
        for folder in models:
            model = pycolmap.Reconstruction(str(folder))
            for image in model.images.values():
                if image.has_pose:
                    centers.setdefault(image.name, []).append(np.asarray(image.projection_center(), dtype=float))
        names = sorted(centers)
        projected = to_projected(np.array([np.mean(centers[n], axis=0) for n in names])) if names else np.zeros((0, 3))
        tiles[splat.stem] = {"splat": splat, "metadata": metadata, "reference": reference, "to_projected": to_projected,
                             "cameras": dict(zip(names, projected))}
    if not tiles:
        raise ValueError(f"Aucun .splat dans {splat_dir}")
    return tiles


def shared_cameras(tiles, min_shared):
    """Pour chaque paire de dalles, les centres projetés des images présentes dans les deux."""
    by_name = defaultdict(list)
    for tile, data in tiles.items():
        for name in data["cameras"]:
            by_name[name].append(tile)
    pairs = defaultdict(list)
    for name, owners in by_name.items():
        for a in range(len(owners)):
            for b in range(a + 1, len(owners)):
                pairs[(owners[a], owners[b])].append((name, tiles[owners[a]]["cameras"][name],
                                                      tiles[owners[b]]["cameras"][name]))
    return {pair: rows for pair, rows in pairs.items() if len(rows) >= min_shared}


def parameter_layout(tile_ids, model):
    size = PARAMETER_COUNT[model]
    return {tile: slice(index * size, (index + 1) * size) for index, tile in enumerate(tile_ids)}, size


def design_row(point, center, model):
    """Dérivée de x' = x + t + yaw * (-(y-cy), (x-cx), 0) + ds * (x-c) par rapport aux paramètres.

    rigid : x' = x + t + ω × (x-c), rotation vectorielle ω linéarisée (petits angles)."""
    block = np.zeros((3, PARAMETER_COUNT[model]))
    block[:, :3] = np.eye(3)
    d = point - center
    if model == "similarity":
        block[:, 3] = [-d[1], d[0], 0.0]
        block[:, 4] = d
    elif model == "rigid":
        block[:, 3:6] = [[0, d[2], -d[1]], [-d[2], 0, d[0]], [d[1], -d[0], 0]]
    return block


def solve(tiles, pairs, model, anchor, robust, iterations=10):
    tile_ids = sorted(tiles)
    layout, size = parameter_layout(tile_ids, model)
    centers = {tile: (np.mean(list(tiles[tile]["cameras"].values()), axis=0) if tiles[tile]["cameras"]
                      else np.zeros(3)) for tile in tile_ids}
    count = size * len(tile_ids)
    weights = {pair: np.ones(len(rows)) for pair, rows in pairs.items()}
    params = np.zeros(count)
    for _ in range(iterations):
        rows, rhs = [], []
        for pair, observations in pairs.items():
            i, j = pair
            for weight, (_, pi, pj) in zip(weights[pair], observations):
                row = np.zeros((3, count))
                row[:, layout[i]] = design_row(pi, centers[i], model)
                row[:, layout[j]] = -design_row(pj, centers[j], model)
                rows.append(np.sqrt(weight) * row)
                rhs.append(np.sqrt(weight) * (pj - pi))
        for tile in tile_ids:
            prior = np.zeros((size, count))
            prior[:, layout[tile]] = np.diag([anchor] * 3 + [anchor * LEVER_ARM] * (size - 3))
            rows.append(prior)
            rhs.append(np.zeros(size))
        params = np.linalg.lstsq(np.vstack(rows), np.concatenate(rhs), rcond=None)[0]
        moved = False
        for pair, observations in pairs.items():
            i, j = pair
            for index, (_, pi, pj) in enumerate(observations):
                gap = np.linalg.norm(apply_point(pi, centers[i], params[layout[i]], model)
                                     - apply_point(pj, centers[j], params[layout[j]], model))
                weight = 1.0 if gap <= robust else robust / gap
                moved |= abs(weight - weights[pair][index]) > 1e-3
                weights[pair][index] = weight
        if not moved:
            break
    return {tile: params[layout[tile]] for tile in tile_ids}, centers


def transform_matrix(params, model):
    if model == "translation":
        return np.eye(3)
    if model == "rigid":
        return Rotation.from_rotvec(params[3:6]).as_matrix()
    yaw, ds = params[3], params[4]
    return (1.0 + ds) * Rotation.from_rotvec([0, 0, yaw]).as_matrix()


def apply_point(point, center, params, model):
    return center + transform_matrix(params, model) @ (point - center) + params[:3]


def pair_gaps(pairs, tiles, solution, centers, model):
    report = {}
    for (i, j), observations in pairs.items():
        before = np.array([pj - pi for _, pi, pj in observations])
        after = np.array([apply_point(pj, centers[j], solution[j], model) - apply_point(pi, centers[i], solution[i], model)
                          for _, pi, pj in observations])
        entry = {"shared_images": len(observations)}
        for label, gaps in (("before", before), ("after", after)):
            horizontal = np.hypot(gaps[:, 0], gaps[:, 1])
            entry[label] = {"median_xy_m": float(np.median(horizontal)), "p90_xy_m": float(np.percentile(horizontal, 90)),
                            "median_z_m": float(np.median(np.abs(gaps[:, 2]))),
                            "mean_gap_m": [float(v) for v in gaps.mean(axis=0)]}
        report[f"{i}|{j}"] = entry
    return report


def enu_jacobian(tile):
    """Matrice J (3x3) telle que projeté ≈ P0 + J @ enu, par différences finies au voisinage de l'origine."""
    convert = tile["to_projected"]
    step = 100.0
    origin = convert(np.zeros((1, 3)))[0]
    columns = [(convert(np.eye(3)[k:k + 1] * step)[0] - origin) / step for k in range(3)]
    return origin, np.column_stack(columns)


def write_adjusted_splat(tile, params, center, model, output):
    source = np.memmap(tile["splat"], dtype=SPLAT_DTYPE, mode="r")
    origin, jacobian = enu_jacobian(tile)
    inverse = np.linalg.inv(jacobian)
    matrix = transform_matrix(params, model)
    if model == "rigid":
        # Rotation du repère projeté ramenée dans le repère ENU de la dalle (convergence des méridiens comprise).
        u, _, vt = np.linalg.svd(inverse @ matrix @ jacobian)
        yaw = Rotation.from_matrix(u @ vt)
    else:
        yaw = Rotation.from_rotvec([0, 0, params[3] if model == "similarity" else 0.0])
    scale = float(np.cbrt(np.linalg.det(matrix)))
    fd, temporary = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            for start in range(0, len(source), BATCH):
                chunk = np.array(source[start:start + BATCH])
                enu = chunk["position"].astype(np.float64)
                projected = origin + enu @ jacobian.T
                displaced = center + (projected - center) @ matrix.T + params[:3]
                chunk["position"] = (enu + (displaced - projected) @ inverse.T).astype(np.float32)
                if model != "translation":
                    quats = (chunk["rotation"].astype(np.float64) - 128) / 128  # w, x, y, z
                    turned = (yaw * Rotation.from_quat(quats[:, [1, 2, 3, 0]])).as_quat()[:, [3, 0, 1, 2]]
                    chunk["rotation"] = np.clip(np.round(turned * 128 + 128), 0, 255).astype(np.uint8)
                    chunk["scale"] = (chunk["scale"].astype(np.float64) * scale).astype(np.float32)
                stream.write(chunk.tobytes())
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_metadata(tile, output, params, model, links):
    source = tile["metadata"]
    stats = {"output_reference": tile["reference"], "coordinate_frame": source.get("coordinate_frame"),
             "status": "georeferenced"}
    metadata = build_metadata(output, "adjust_tile_seams", stats, splat_extent(output))
    if "filter" in source:
        metadata["filter"] = source["filter"]
    metadata["seam_adjustment"] = {
        "model": model, "translation_projected_m": [float(v) for v in params[:3]],
        "yaw_deg": float(np.degrees(params[3])) if model == "similarity" else 0.0,
        "scale": float(1.0 + params[4]) if model == "similarity" else 1.0,
        "rotation_vector_deg": [float(v) for v in np.degrees(params[3:6])] if model == "rigid" else [0.0, 0.0, 0.0],
        "neighbors": sorted(links), "source": tile["splat"].name,
    }
    output.with_name(f"{output.stem}.metadata.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(splat_dir, colmap_dir, output_dir, epsg, model="translation", min_shared=5, anchor=0.05, robust=0.3,
        overwrite=False):
    tiles = load_tiles(splat_dir, colmap_dir, epsg)
    pairs = shared_cameras(tiles, min_shared)
    if not pairs:
        raise ValueError(f"Aucune paire de dalles avec au moins {min_shared} images communes : rien à raccorder.")
    output_dir = Path(output_dir)
    existing = [tile for tile in tiles if (output_dir / tiles[tile]["splat"].name).exists()]
    if existing and not overwrite:
        raise ValueError(f"Sortie existante : {existing[0]}.splat (utiliser --overwrite)")
    output_dir.mkdir(parents=True, exist_ok=True)
    solution, centers = solve(tiles, pairs, model, anchor, robust)
    report = pair_gaps(pairs, tiles, solution, centers, model)
    links = defaultdict(set)
    for i, j in pairs:
        links[i].add(j)
        links[j].add(i)
    for tile, data in tiles.items():
        params = solution[tile]
        output = output_dir / data["splat"].name
        write_adjusted_splat(data, params, centers[tile], model, output)
        write_metadata(data, output, params, model, links[tile])
    summary = {"model": model, "min_shared": min_shared, "anchor": anchor, "robust_m": robust, "pairs": report,
               "tiles": {tile: {"translation_projected_m": [float(v) for v in solution[tile][:3]],
                                "extra_parameters": [float(v) for v in solution[tile][3:]],
                                "neighbors": sorted(links[tile])} for tile in tiles}}
    (output_dir / "seam_report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                                 encoding="utf-8")
    for pair, entry in report.items():
        print(f"[raccord] {pair} : {entry['shared_images']} image(s) communes, écart XY médian "
              f"{entry['before']['median_xy_m']:.2f} -> {entry['after']['median_xy_m']:.2f} m "
              f"(p90 {entry['before']['p90_xy_m']:.2f} -> {entry['after']['p90_xy_m']:.2f} m), "
              f"Z médian {entry['before']['median_z_m']:.2f} -> {entry['after']['median_z_m']:.2f} m", flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--splats", type=Path, required=True, help="dossier des .splat géoréférencés (GRID_OUTPUT_DIR/splats)")
    parser.add_argument("--colmap", type=Path, required=True, help="dossier colmap rapatrié (GRID_OUTPUT_DIR/colmap)")
    parser.add_argument("--output", type=Path, required=True, help="dossier des splats corrigés")
    parser.add_argument("--crs", default="EPSG:2154", help="CRS projeté commun aux dalles")
    parser.add_argument("--model", choices=MODELS, default="translation",
                        help="translation : 3 paramètres par dalle ; similarity : + lacet et échelle autour du centre de la dalle ; "
                             "rigid : + rotation 3D (tangage et roulis compris, sans échelle) autour du centre de la dalle ; "
                             "demande des images communes non alignées, sinon la rotation autour de la rue est rappelée vers 0")
    parser.add_argument("--min-shared", type=int, default=5, help="images communes minimales pour retenir une paire de dalles")
    parser.add_argument("--anchor-weight", type=float, default=0.05,
                        help="poids du rappel vers la position géoréférencée d'origine (translation, par dalle)")
    parser.add_argument("--robust", type=float, default=0.3,
                        help="seuil Huber (mètres) : au-delà, une image commune pèse moins dans l'ajustement")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    try:
        from tools.libs.python.crs import epsg_code
        run(args.splats, args.colmap, args.output, int(epsg_code(args.crs)), args.model, args.min_shared,
            args.anchor_weight, args.robust, args.overwrite)
    except (ValueError, OSError) as error:
        print(f"[ERREUR] adjust_tile_seams : {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
