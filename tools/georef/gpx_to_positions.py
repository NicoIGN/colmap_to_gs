#!/usr/bin/env python3
"""Produire un fichier de positions `image X Y Z` (format SFM_SP_POSITIONS) depuis une trace GPX.

Une trace GPX n'est pas liée aux images : ni horodatage, ni nom d'image. Ce script retrouve d'abord
quelle portion de la trace correspond à la trajectoire des caméras du sparse (forme de la trajectoire
ordonnée par `_fXXXXX`, recalage Sim(3), voir georef_colmap_from_gpx.py). Il attribue ensuite à chaque
image posée le point de cette portion de trace le plus proche de son centre recalé. Le fichier obtenu
passe ensuite par le recalage par positions commun (georef_gps.py --positions).

Usage :
  gpx_to_positions.py --gpx trace.gpx --sparse SFM/sparse/0 --output positions.txt [--report rapport.json]
"""

import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from georef_colmap_from_gpx import (apply_sim, discover_models, enu_to_wgs84, fit_model, load_image_metadata,  # noqa: E402
                                    model_format, read_gpx, smooth_polyline, window_points)
from georef_gps import write_positions  # noqa: E402

MAX_NORMALIZED_ERROR = 0.08
SNAP_SAMPLES = 5000


def fit_parameters(view_prefix):
    return argparse.Namespace(
        view_prefix=view_prefix or None, samples=100, min_gpx_fraction=0.08, scale_steps=24,
        position_steps=50, candidates=16, refine_iters=8, dtw_band=0.20, smooth_window=3)


def check_fit(stats, allow_uncertain):
    error = stats["normalized_ordered_rmse"]
    if not math.isfinite(error) or error < 0:
        raise ValueError("Erreur normalisée du recalage GPX invalide.")
    if stats["ambiguous"] or error > MAX_NORMALIZED_ERROR:
        if not allow_uncertain:
            raise ValueError(
                f"Recalage GPX ambigu ou erreur normalisée > {MAX_NORMALIZED_ERROR} : examiner le rapport. "
                "Corriger le GPX/GEOREF_VIEW_PREFIX dans un nouveau workspace, "
                "ou accepter explicitement avec GEOREF_ALLOW_UNCERTAIN=true.")
        print("[AVERTISSEMENT] Recalage GPX incertain explicitement accepté.", flush=True)


def gpx_positions(gpx, images, sim, best, smooth_window):
    """{image: (lat, lon, alt)} : point de la portion de trace appariée le plus proche de chaque centre recalé."""
    path = smooth_polyline(gpx["segments"][best["segment"]], smooth_window)
    if best["reverse"]:
        path = path[::-1]
    window = window_points(path, best["start"], best["span"], SNAP_SAMPLES)
    centers = apply_sim(np.array([image["center"] for image in images]), sim)
    distances, index = cKDTree(window).query(centers)
    geographic = enu_to_wgs84(window[index], gpx["origin"])
    gps = {image["name"]: (float(lat), float(lon), float(height))
           for image, (lon, lat, height) in zip(images, geographic)}
    return gps, distances


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gpx", type=Path, required=True)
    parser.add_argument("--sparse", type=Path, required=True, help="Dossier du modèle COLMAP (cameras/images/points3D).")
    parser.add_argument("--output", type=Path, required=True, help="Fichier de positions écrit.")
    parser.add_argument("--report", type=Path, help="Rapport JSON de l'appariement.")
    parser.add_argument("--view-prefix", default="", help="Préfixe des vues utilisées pour la trajectoire ; vide = auto.")
    parser.add_argument("--allow-uncertain", action="store_true", help="Accepter un appariement ambigu.")
    args = parser.parse_args()

    if not args.gpx.is_file() or not args.sparse.is_dir():
        parser.error("Vérifier --gpx et --sparse.")
    try:
        for name in ("rigs.bin", "rigs.txt", "frames.bin", "frames.txt"):
            if (args.sparse / name).exists():
                raise ValueError(f"Rigs/frames non pris en charge : {args.sparse / name}")
        if not discover_models(args.sparse) == [args.sparse]:
            raise ValueError(f"Modèle COLMAP attendu directement dans {args.sparse}.")
        gpx = read_gpx(args.gpx)
        images = load_image_metadata(args.sparse, model_format(args.sparse))
        params = fit_parameters(args.view_prefix)
        sim, stats, best = fit_model(images, gpx, params)
        check_fit(stats, args.allow_uncertain)
        gps, distances = gpx_positions(gpx, images, sim, best, params.smooth_window)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_positions(gps, args.output)
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"[ERREUR] Positions depuis le GPX : {exc}")

    print(f"[georef] GPX : {len(gps)} positions écrites dans {args.output} "
          f"(écart au tracé : médiane {np.median(distances):.2f} m, max {distances.max():.2f} m).", flush=True)
    if args.report:
        report = {"source_gpx": args.gpx.name, "positions": str(args.output), "images": len(gps),
                  "snap_distance_m": {"median": float(np.median(distances)), "max": float(distances.max())},
                  "match": stats}
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=float) + "\n")


if __name__ == "__main__":
    main()
