#!/usr/bin/env python3
"""Recale un metadata.json de splat sur un LiDAR par une translation 3D.

Les points du splat sont comparés au LiDAR (ICP point-à-plan, translation seule) sur
l'intersection des deux emprises. La translation trouvée est ajoutée à l'origine du
`output_reference` du metadata.json : le splat lui-même n'est pas modifié.
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.export.merge_splats import Scene  # noqa: E402
from tools.lidar.common import (add_lidar_arguments, check_positive, initial_translation,  # noqa: E402
                                make_frame, prepare)
from tools.lidar.frames import voxel_sample  # noqa: E402
from tools.lidar.registration import icp, residual_stats  # noqa: E402

SPLAT_SUFFIXES = (".splat", ".ply")
CHUNK = 1_000_000
SPLIT_HALF_WARNING = 0.25


def read_splat_points(path, min_opacity, voxel):
    """Centres des splats opaques (repère du splat), un par voxel."""
    scene = Scene(path)
    kept = []
    for start in range(0, scene.count, CHUNK):
        records = scene.records(start, min(start + CHUNK, scene.count))
        xyz = np.column_stack([records[axis] for axis in "xyz"]).astype(np.float64)
        opacity = 1.0 / (1.0 + np.exp(-np.asarray(records["opacity"], dtype=np.float64)))
        mask = np.isfinite(xyz).all(axis=1) & (opacity >= min_opacity)
        kept.append(voxel_sample(xyz[mask], voxel))
    points = voxel_sample(np.concatenate(kept), voxel) if kept else np.empty((0, 3))
    if len(points) < 100:
        raise ValueError("Moins de 100 splats exploitables (voir --min-opacity)")
    return points


def split_half(source, target, translation, args):
    """Écart (m) entre les translations estimées sur deux moitiés indépendantes du splat."""
    results = []
    for part in (source[0::2], source[1::2]):
        _, _, shift, _ = icp(part, target, mode="translation", distance=args.max_distance,
                             min_overlap=args.min_overlap, initial_translation=translation)
        results.append(shift)
    return float(np.linalg.norm(results[0] - results[1]))


def update_metadata(data, frame, translation, report):
    data["output_reference"] = frame.shifted_reference(translation)
    reference = data["output_reference"]
    features = data.get("features") or []
    if features and features[0].get("geometry") and "origin_lat_lon_height" in reference:
        lat, lon, height = reference["origin_lat_lon_height"]
        features[0]["geometry"]["coordinates"] = [lon, lat, height]
    data.setdefault("lidar_alignments", []).append(report)


def run(args, splat, output=None):
    check_positive(args)
    metadata_path = args.metadata or splat.with_name(f"{splat.stem}.metadata.json")
    if not metadata_path.is_file():
        raise ValueError(f"metadata.json introuvable : {metadata_path}")
    data = json.loads(metadata_path.read_text(encoding="utf-8"))
    if "output_reference" not in data:
        raise ValueError(f"{metadata_path.name} : output_reference absent (splat non géoréférencé)")
    frame = make_frame(metadata_path, args.lidar_crs)

    source = read_splat_points(splat, args.min_opacity, args.voxel_size)
    print(f"[lidar] Splat : {len(source)} points ({splat.name})", flush=True)
    source, target, extent = prepare(source, frame, args)
    before = residual_stats(source, target, args.max_distance)

    start, warnings = initial_translation(source, target, args)
    _, _, translation, icp_report = icp(source, target, mode="translation",
                                        distance=args.max_distance, min_overlap=args.min_overlap,
                                        initial_translation=start)
    after = residual_stats(source + translation, target, args.max_distance)
    spread = split_half(source, target, translation, args)
    if spread > SPLIT_HALF_WARNING:
        warnings.append(f"Translation instable ({spread:.2f} m entre deux moitiés du splat) : "
                        "résultat à contrôler")

    report = {
        "method": "icp_point_to_plane_translation",
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "lidar": [path.name for path in args.lidar],
        "lidar_crs": frame.crs,
        "translation": [float(v) for v in translation],
        "horizontal_m": float(np.hypot(translation[0], translation[1])),
        "vertical_m": float(translation[2]),
        "split_half_difference_m": spread,
        "residual_before": before,
        "residual_after": after,
        "icp": icp_report,
        "extent": extent,
        "warnings": warnings,
    }
    print(f"[lidar] Translation (E, N, U) : {translation.round(3).tolist()} m "
          f"(horizontale {report['horizontal_m']:.2f} m, verticale {report['vertical_m']:+.2f} m)")
    print(f"[lidar] Distance au plan médiane : {before.get('median_signed_plane_distance', float('nan')):+.3f} m"
          f" -> {after.get('median_signed_plane_distance', float('nan')):+.3f} m ; "
          f"recouvrement {icp_report['overlap']:.0%} ; écart entre moitiés {spread:.3f} m")
    for warning in warnings:
        print(f"[lidar] ATTENTION : {warning}")

    update_metadata(data, frame, translation, report)
    reference = data["output_reference"]
    if "origin_lat_lon_height" in reference:
        print(f"[lidar] Nouvelle origine_lat_lon_height : {reference['origin_lat_lon_height']}")
    if args.dry_run:
        print("[lidar] --dry-run : aucun fichier écrit.")
        return report
    output = output or args.output or metadata_path
    if output == metadata_path:
        backup = metadata_path.with_name(metadata_path.name + ".bak")
        if not backup.exists():
            shutil.copy2(metadata_path, backup)
            print(f"[lidar] Sauvegarde : {backup}")
    output.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[lidar] metadata recalé : {output}")
    return report


def list_splats(folder):
    return sorted(path for path in folder.iterdir()
                  if path.is_file() and path.suffix.lower() in SPLAT_SUFFIXES
                  and not path.name.startswith("."))


def run_folder(args):
    splats = list_splats(args.splat)
    if not splats:
        raise ValueError(f"Aucun splat (.splat/.ply) dans {args.splat}")
    if args.output:
        if args.output.resolve() == args.splat.resolve():
            raise ValueError("--output doit différer du dossier de splats (les originaux restent intacts)")
        if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
            raise ValueError(f"Le dossier de sortie doit être vierge : {args.output}")
        if not args.dry_run:
            args.output.mkdir(parents=True, exist_ok=True)
    done, failed = [], []
    for splat in splats:
        print(f"\n[lidar] === {splat.name} ===", flush=True)
        if not splat.with_name(f"{splat.stem}.metadata.json").is_file():
            print(f"[lidar] Ignoré : {splat.stem}.metadata.json absent")
            continue
        try:
            run(args, splat, args.output / f"{splat.stem}.metadata.json" if args.output else None)
            if not args.dry_run:
                link = args.output / splat.name
                if link.is_symlink() or link.exists():
                    link.unlink()
                link.symlink_to(splat.resolve())
            done.append(splat.name)
        except (OSError, ValueError, KeyError) as error:
            print(f"[ERREUR] {splat.name} : {error}")
            failed.append(splat.name)
    print(f"\n[lidar] Dossier : {len(done)} recalé(s), {len(failed)} en échec")
    if failed:
        raise ValueError("Échec : " + ", ".join(failed))


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--splat", type=Path, required=True, help="Splat .splat/.ply (repère du metadata.json) ou dossier de splats : chaque "
                             "splat est recalé indépendamment avec son <nom>.metadata.json")
    parser.add_argument("--metadata", type=Path,
                        help="metadata.json à recaler ; défaut : <splat>.metadata.json")
    parser.add_argument("--output", type=Path,
                        help="metadata.json de sortie ; défaut : écrase l'entrée (copie .bak du fichier d'origine). "
                             "Avec un dossier de splats : dossier de sortie, contenant les metadata recalés "
                             "et des liens symboliques vers les splats inchangés")
    parser.add_argument("--min-opacity", type=float, default=0.3,
                        help="Opacité minimale des splats comparés au LiDAR")
    parser.add_argument("--dry-run", action="store_true", help="Calcule et affiche sans écrire")
    add_lidar_arguments(parser)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.splat.is_dir():
            if args.metadata:
                raise ValueError("--metadata ne s'utilise pas avec un dossier")
            if not args.output and not args.dry_run:
                raise ValueError("--output (dossier de sortie) requis avec un dossier de splats")
            run_folder(args)
        else:
            if args.output and not args.output.name.endswith("metadata.json"):
                raise ValueError(f"--output doit avoir l'extension metadata.json : {args.output.name}")
            run(args, args.splat)
    except (OSError, ValueError, ImportError, KeyError) as error:
        parser.exit(1, f"[ERREUR] Recalage metadata/LiDAR : {error}\n")


if __name__ == "__main__":
    main()
