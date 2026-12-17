#!/usr/bin/env python3
"""Recale un modèle COLMAP géoréférencé sur un LiDAR par une similitude Sim(3).

Les points 3D du modèle sont comparés au LiDAR (ICP point-à-plan, échelle + rotation +
translation) sur l'intersection des deux emprises. Le modèle recalé reste dans le même
repère géoréférencé (même origine) : le géoréférencement d'entrée reste valable.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.lidar.common import (add_lidar_arguments, check_positive, initial_translation,  # noqa: E402
                                make_frame, prepare, write_json)
from tools.lidar.frames import find_reference  # noqa: E402
from tools.lidar.registration import describe_rotation, icp, residual_stats  # noqa: E402

REFERENCE_FILES = ("gauge.txt", "georef_stats.json")


def check_limits(scale, rotation, args):
    angle, _ = describe_rotation(rotation)
    if abs(scale - 1) > args.max_scale_deviation or angle > args.max_rotation:
        raise ValueError(
            f"Correction Sim(3) hors limites (échelle {scale:.4f}, rotation {angle:.2f}°) : "
            "le géoréférencement d'origine est trop éloigné du LiDAR pour un simple recalage ; "
            "relever --max-scale-deviation / --max-rotation après contrôle")


def run(args):
    import pycolmap

    check_positive(args)
    model_dir = args.model
    if not model_dir.is_dir():
        raise ValueError(f"Modèle COLMAP introuvable : {model_dir}")
    georef = args.georef or find_reference(model_dir)
    if georef is None:
        raise ValueError("Géoréférencement introuvable : fournir --georef "
                         "(metadata.json, georef_stats.json ou gauge.txt)")
    if args.output.exists() and any(args.output.iterdir()):
        raise ValueError(f"Sortie non vide : {args.output}")
    frame = make_frame(georef, args.lidar_crs)

    model = pycolmap.Reconstruction(str(model_dir))
    if not model.is_valid():
        raise ValueError("Modèle COLMAP incohérent")
    source = np.array([point.xyz for point in model.points3D.values()], dtype=np.float64)
    source = source[np.isfinite(source).all(axis=1)]
    if len(source) < 100:
        raise ValueError("Au moins 100 points 3D finis requis")
    print(f"[lidar] Modèle : {len(source)} points 3D, repère {georef.name}", flush=True)

    used, target, extent = prepare(source, frame, args)
    before = residual_stats(used, target, args.max_distance)
    start, warnings = initial_translation(used, target, args)
    scale, rotation, translation, icp_report = icp(
        used, target, mode="sim3", distance=args.max_distance,
        min_overlap=args.min_overlap, initial_translation=start)
    check_limits(scale, rotation, args)
    after = residual_stats(scale * used @ rotation.T + translation, target, args.max_distance)
    angle, euler = describe_rotation(rotation)

    report = {
        "method": "icp_point_to_plane_sim3",
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": str(model_dir),
        "georef": str(georef),
        "lidar": [path.name for path in args.lidar],
        "lidar_crs": frame.crs,
        "convention": "p_recale = scale * R @ p + translation (repère du géoréférencement)",
        "scale": float(scale),
        "rotation": rotation.tolist(),
        "rotation_degrees": angle,
        "rotation_euler_xyz_degrees": euler,
        "translation": [float(v) for v in translation],
        "residual_before": before,
        "residual_after": after,
        "icp": icp_report,
        "extent": extent,
        "warnings": warnings,
    }
    print(f"[lidar] Sim(3) : échelle {scale:.5f}, rotation {angle:.3f}° {np.round(euler, 3).tolist()}, "
          f"translation {translation.round(3).tolist()} m")
    print(f"[lidar] Distance au plan médiane : {before.get('median_signed_plane_distance', float('nan')):+.3f} m"
          f" -> {after.get('median_signed_plane_distance', float('nan')):+.3f} m ; "
          f"recouvrement {icp_report['overlap']:.0%}")
    for warning in warnings:
        print(f"[lidar] ATTENTION : {warning}")
    if args.dry_run:
        print("[lidar] --dry-run : aucun fichier écrit.")
        return report

    model.transform(pycolmap.Sim3d(scale, pycolmap.Rotation3d(rotation), translation))
    if not model.is_valid():
        raise ValueError("Modèle recalé incohérent : aucune sortie écrite")
    args.output.mkdir(parents=True, exist_ok=True)
    model.write(str(args.output))
    for name in REFERENCE_FILES:
        if (model_dir / name).is_file():
            shutil.copy2(model_dir / name, args.output / name)
    write_json(args.output / "lidar_alignment.json", report)
    print(f"[lidar] Modèle recalé : {args.output}")
    return report


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True,
                        help="Dossier du modèle COLMAP (cameras/images/points3D, .bin ou .txt)")
    parser.add_argument("--output", type=Path, required=True, help="Dossier du modèle recalé (vide ou absent)")
    parser.add_argument("--georef", type=Path,
                        help="metadata.json, georef_stats.json ou gauge.txt du repère du modèle ; "
                             "défaut : gauge.txt/georef_stats.json du dossier du modèle ou de son parent")
    parser.add_argument("--max-scale-deviation", type=float, default=0.1,
                        help="Écart d'échelle max accepté, |s - 1|")
    parser.add_argument("--max-rotation", type=float, default=10.0,
                        help="Rotation max acceptée (degrés)")
    parser.add_argument("--dry-run", action="store_true", help="Calcule et affiche sans écrire")
    add_lidar_arguments(parser)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, ValueError, ImportError, RuntimeError, KeyError) as error:
        parser.exit(1, f"[ERREUR] Recalage COLMAP/LiDAR : {error}\n")


if __name__ == "__main__":
    main()
