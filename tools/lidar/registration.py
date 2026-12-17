"""Recalage ICP point-à-plan sur un nuage LiDAR : translation 3D seule ou similitude Sim(3).

Convention : points_recalés = scale * R @ points + translation.
"""

import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

PLANARITY_RATIO = 0.15
NORMAL_NEIGHBORS = 12
MIN_PLANAR_TARGETS = 1000
# Part minimale d'énergie des normales selon chaque direction de translation.
MIN_TRANSLATION_CONSTRAINT = 0.02
# Rapport minimal des valeurs singulières (colonnes normalisées) pour un Sim(3).
MIN_SIM3_CONSTRAINT = 5e-3
AXES = ("E", "N", "U")


def estimate_normals(points, neighbors=NORMAL_NEIGHBORS, chunk=200_000):
    """Normale (PCA des voisins) et indicateur de planéité pour chaque point."""
    tree = cKDTree(points)
    normals = np.empty_like(points)
    planar = np.empty(len(points), dtype=bool)
    for start in range(0, len(points), chunk):
        block = points[start:start + chunk]
        _, index = tree.query(block, k=neighbors)
        near = points[index]
        centered = near - near.mean(axis=1, keepdims=True)
        covariance = np.einsum("nki,nkj->nij", centered, centered) / neighbors
        values, vectors = np.linalg.eigh(covariance)
        normals[start:start + chunk] = vectors[:, :, 0]
        planar[start:start + chunk] = values[:, 0] <= PLANARITY_RATIO * values[:, 1]
    return normals, planar


class Target:
    """LiDAR de référence : arbre de recherche, normales et planéité."""

    def __init__(self, points):
        self.points = np.ascontiguousarray(points, dtype=np.float64)
        self.tree = cKDTree(self.points)
        self.normals, self.planar = estimate_normals(self.points)
        if int(self.planar.sum()) < MIN_PLANAR_TARGETS:
            raise ValueError("Trop peu de surfaces planes dans le LiDAR retenu : "
                             "recalage point-à-plan impossible")


def coarse_translation(source, target, *, radius, step, cap, count=1500, seed=0):
    """Recherche exhaustive d'une translation initiale dans [-radius, radius]^3.

    Score : moyenne des distances plus proches voisins plafonnées à `cap` (au carré).
    Retourne (translation, score, au_bord).
    """
    if radius <= 0:
        return np.zeros(3), None, False
    rng = np.random.default_rng(seed)
    sample = source[rng.choice(len(source), min(count, len(source)), replace=False)]
    offsets = np.unique(np.append(np.arange(-radius, radius + 1e-9, step), 0.0))
    best, best_score = np.zeros(3), np.inf
    for dx in offsets:
        for dy in offsets:
            for dz in offsets:
                shift = np.array([dx, dy, dz])
                distance = target.tree.query(sample + shift)[0]
                score = float(np.mean(np.minimum(distance, cap) ** 2))
                if score < best_score:
                    best, best_score = shift, score
    on_edge = bool(np.any(np.abs(best) >= radius - 1e-9))
    return best, best_score, on_edge


def _translation_step(moved, matched, normals):
    """Moindres carrés point-à-plan sur une translation : A d = b."""
    residual = np.einsum("ij,ij->i", normals, moved - matched)
    matrix = normals.T @ normals
    values = np.linalg.eigvalsh(matrix)
    ratio = values / max(values.sum(), 1e-30)
    if ratio[0] < MIN_TRANSLATION_CONSTRAINT:
        raise ValueError(
            "Translation insuffisamment contrainte : les surfaces du LiDAR sont trop planes "
            f"selon une direction (énergie des normales {ratio.round(3).tolist()}).")
    return -np.linalg.solve(matrix, normals.T @ residual), ratio


def _sim3_step(moved, matched, normals):
    """Moindres carrés point-à-plan sur [translation, rotation, échelle] autour du centroïde."""
    centre = moved.mean(axis=0)
    offset = moved - centre
    residual = np.einsum("ij,ij->i", normals, moved - matched)
    jacobian = np.column_stack((normals, np.cross(offset, normals),
                                np.einsum("ij,ij->i", normals, offset)))
    norms = np.maximum(np.sqrt(np.mean(jacobian ** 2, axis=0)), 1e-12)
    solution, _, _, singular = np.linalg.lstsq(jacobian / norms, -residual, rcond=None)
    ratio = singular[-1] / singular[0]
    if ratio < MIN_SIM3_CONSTRAINT:
        raise ValueError(
            "Sim(3) insuffisamment contraint par le LiDAR (surfaces trop planes ou trop peu "
            f"étendues ; rapport des valeurs singulières {ratio:.1e}) : utiliser la translation seule.")
    return solution / norms, centre, ratio


def icp(source, target, *, mode, distance, iterations=30, trim=0.8, min_overlap=0.2,
        initial_translation=None):
    """ICP point-à-plan avec seuils décroissants (distance, /2, /4) et rejet des 1-trim pires.

    mode : "translation" ou "sim3". Retourne (scale, rotation, translation, rapport).
    """
    if mode not in ("translation", "sim3"):
        raise ValueError(f"Mode inconnu : {mode}")
    scale, rotation = 1.0, np.eye(3)
    translation = np.zeros(3) if initial_translation is None else np.array(initial_translation, float)
    constraint = None
    for number, gate in enumerate((distance, distance / 2, distance / 4)):
        required = min_overlap if number == 0 else min_overlap / 2
        for _ in range(iterations):
            moved = scale * source @ rotation.T + translation
            dist, near = target.tree.query(moved)
            usable = (dist <= gate) & target.planar[near]
            count = int(usable.sum())
            if count < max(6, int(np.ceil(required * len(source)))):
                raise ValueError("Recouvrement insuffisant : élargir --max-distance ou "
                                 "--search-radius, ou vérifier le géoréférencement")
            index = np.flatnonzero(usable)
            normals = target.normals[near[index]]
            matched = target.points[near[index]]
            plane = np.abs(np.einsum("ij,ij->i", normals, moved[index] - matched))
            index = index[np.argsort(plane)[:max(6, int(len(index) * trim))]]
            normals, matched = target.normals[near[index]], target.points[near[index]]
            if mode == "translation":
                delta, constraint = _translation_step(moved[index], matched, normals)
                translation = translation + delta
                change = float(np.linalg.norm(delta))
            else:
                delta, centre, constraint = _sim3_step(moved[index], matched, normals)
                step_scale = 1.0 + delta[6]
                step_rotation = Rotation.from_rotvec(delta[3:6]).as_matrix()
                scale = step_scale * scale
                rotation = step_rotation @ rotation
                translation = step_scale * step_rotation @ (translation - centre) + centre + delta[:3]
                change = float(np.linalg.norm(delta[:3]) + np.linalg.norm(delta[3:6]) * 10
                               + abs(delta[6]) * 100)
            if change < 1e-4:
                break
    moved = scale * source @ rotation.T + translation
    dist, near = target.tree.query(moved)
    inliers = (dist <= distance / 2) & target.planar[near]
    if inliers.mean() < min_overlap / 2:
        raise ValueError("Recouvrement final insuffisant : recalage non fiable")
    report = {
        "mode": mode,
        "source_points": int(len(source)),
        "target_points": int(len(target.points)),
        "overlap": float(inliers.mean()),
        "inlier_distance": float(distance / 2),
        "constraint": [float(v) for v in np.atleast_1d(constraint)],
    }
    return scale, rotation, translation, report


def residual_stats(points, target, distance):
    """Distances aux surfaces LiDAR des points appariés à moins de `distance`."""
    dist, near = target.tree.query(points)
    matched = (dist <= distance) & target.planar[near]
    if not matched.any():
        return {"matched": 0.0}
    plane = np.einsum("ij,ij->i", target.normals[near[matched]],
                      points[matched] - target.points[near[matched]])
    return {
        "matched": float(matched.mean()),
        "median_signed_plane_distance": float(np.median(plane)),
        "rms_plane_distance": float(np.sqrt(np.mean(plane ** 2))),
    }


def describe_rotation(rotation):
    """Angle total (degrés) et angles d'Euler xyz."""
    rot = Rotation.from_matrix(rotation)
    return float(np.degrees(rot.magnitude())), [float(v) for v in rot.as_euler("xyz", degrees=True)]
