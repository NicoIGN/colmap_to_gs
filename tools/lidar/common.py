"""Étapes communes aux recalages LiDAR : arguments, emprise commune, cible ICP, recherche initiale."""

import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.lidar.frames import (ModelFrame, intersect_with_lidar, load_reference,  # noqa: E402
                                read_lidar, robust_window)
from tools.lidar.registration import Target, coarse_translation  # noqa: E402

MAX_SOURCE_POINTS = 300_000


def add_lidar_arguments(parser):
    parser.add_argument("--lidar", type=Path, nargs="+", required=True,
                        help="Fichier(s) LAS/LAZ ; plusieurs dalles acceptées")
    parser.add_argument("--lidar-crs", default=None,
                        help="CRS projeté du LiDAR (défaut : EPSG de la référence, sinon EPSG:2154)")
    parser.add_argument("--lidar-classes",
                        help="Classes LAS retenues, séparées par des virgules ; défaut : toutes "
                             "sauf bruit (7, 18), artefacts (65) et points virtuels (66)")
    parser.add_argument("--voxel-size", type=float, default=0.25,
                        help="Pas de sous-échantillonnage (m) du LiDAR et du modèle")
    parser.add_argument("--max-distance", type=float, default=2.0,
                        help="Distance max d'appariement (m) ; l'ICP la réduit à /2 puis /4")
    parser.add_argument("--search-radius", type=float, default=10.0,
                        help="Rayon (m) de la recherche initiale de translation ; 0 la désactive")
    parser.add_argument("--search-step", type=float, default=1.0,
                        help="Pas (m) de la recherche initiale de translation")
    parser.add_argument("--min-overlap", type=float, default=0.2,
                        help="Part minimale de points du modèle appariés au LiDAR")


def parse_classes(text):
    if text is None:
        return None
    try:
        classes = {int(part) for part in text.split(",")}
    except ValueError as error:
        raise ValueError(f"--lidar-classes invalide : {text!r}") from error
    if not classes or any(code < 0 or code > 255 for code in classes):
        raise ValueError("--lidar-classes : codes entiers entre 0 et 255 attendus")
    return classes


def check_positive(args):
    for name in ("voxel_size", "max_distance", "search_step"):
        value = getattr(args, name)
        if not np.isfinite(value) or value <= 0:
            raise ValueError(f"--{name.replace('_', '-')} doit être fini et > 0")
    if not np.isfinite(args.search_radius) or args.search_radius < 0:
        raise ValueError("--search-radius doit être fini et >= 0")
    if not 0 < args.min_overlap <= 1:
        raise ValueError("--min-overlap doit être dans ]0, 1]")


def make_frame(georef_path, lidar_crs):
    reference, crs = load_reference(georef_path, lidar_crs)
    return ModelFrame(reference, crs)


def prepare(source, frame, args, log=print):
    """Emprise commune modèle/LiDAR : retourne (source retenue, Target, rapport d'emprise)."""
    window = robust_window(source)
    margin = args.search_radius + args.max_distance
    lidar = read_lidar(args.lidar, frame, window, margin=margin,
                       classes=parse_classes(args.lidar_classes), voxel=args.voxel_size, log=log)
    source = intersect_with_lidar(source, lidar)
    if len(source) > MAX_SOURCE_POINTS:
        pick = np.random.default_rng(0).choice(len(source), MAX_SOURCE_POINTS, replace=False)
        source = source[np.sort(pick)]
    log(f"[lidar] Emprise commune : {len(source)} points du modèle, {len(lidar)} points LiDAR", flush=True)
    target = Target(lidar)
    extent = {
        "model_window_xy": window,
        "lidar_min": [float(v) for v in lidar.min(axis=0)],
        "lidar_max": [float(v) for v in lidar.max(axis=0)],
    }
    return source, target, extent


def initial_translation(source, target, args, log=print):
    """Translation initiale (grille 3D) et avertissements associés."""
    shift, score, on_edge = coarse_translation(source, target, radius=args.search_radius,
                                               step=args.search_step, cap=args.max_distance)
    warnings = []
    if score is not None:
        log(f"[lidar] Recherche initiale : {shift.round(2).tolist()} (E, N, U en m)", flush=True)
        if score >= 0.99 * args.max_distance ** 2:
            warnings.append("Recherche initiale sans recouvrement : élargir --search-radius ou --max-distance")
        if on_edge:
            warnings.append("Translation initiale en bordure de --search-radius : l'augmenter")
    return shift, warnings


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_lidar(path, origin, stride=1, bbox=None, classes=None, max_points=None):
    import laspy

    if stride < 1:
        raise ValueError("Stride LiDAR attendu >= 1")
    clouds = []
    offset = 0
    selected_count = 0
    with laspy.open(path) as reader:
        for chunk in reader.chunk_iterator(200000):
            points = np.column_stack((chunk.x, chunk.y, chunk.z)) - origin
            if not np.isfinite(points).all():
                raise ValueError("Coordonnées LiDAR non finies")
            if classes is not None:
                points = points[np.isin(np.asarray(chunk.classification), sorted(classes))]
            if bbox is not None:
                points = points[((points >= bbox[:3]) & (points <= bbox[3:])).all(axis=1)]
            start = (-offset) % stride
            offset += len(points)
            clouds.append(points[start::stride].copy() if stride > 1 else points)
            selected_count += len(clouds[-1])
            if max_points is not None and selected_count > max_points:
                raise ValueError(f"Plus de {max_points} points LiDAR sélectionnés : "
                                 "préparer une emprise LAZ plus petite pour borner la RAM")
    points = np.concatenate(clouds) if clouds else np.empty((0, 3))
    if len(points) < 3:
        raise ValueError("Moins de trois points LiDAR sélectionnés")
    return points

def write_report(path, report):
    with path.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")