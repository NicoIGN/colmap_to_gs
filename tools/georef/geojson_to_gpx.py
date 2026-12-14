#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convertit un GeoJSON en trajectoire GPX, avec reprojection vers WGS84.

Le CRS du GeoJSON source est défini par --crs (EPSG:4326 par défaut).
Les coordonnées sont reprojetées en EPSG:4326 pour le GPX. Les géométries
Point, MultiPoint, LineString, MultiLineString, Polygon, MultiPolygon,
FeatureCollection et GeometryCollection sont prises en charge.
Avec --order path, tous les sommets sont réordonnés géométriquement.
"""

import argparse
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

try:
    from pyproj import CRS, Transformer
except ImportError:  # pragma: no cover - message affiché à l'utilisateur
    CRS = Transformer = None

GPX_NAMESPACE = "http://www.topografix.com/GPX/1/1"
EARTH_RADIUS_M = 6_371_008.8


def collect_coordinates(obj, output):
    """Ajoute récursivement les coordonnées d'une géométrie ou d'un GeoJSON."""
    if obj is None:
        return
    kind = obj.get("type")
    if kind == "FeatureCollection":
        for feature in obj.get("features", []):
            collect_coordinates(feature, output)
    elif kind == "Feature":
        collect_coordinates(obj.get("geometry"), output)
    elif kind == "GeometryCollection":
        for geometry in obj.get("geometries", []):
            collect_coordinates(geometry, output)
    elif kind in {"Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}:
        def visit(value):
            if (isinstance(value, (list, tuple)) and len(value) >= 2
                    and isinstance(value[0], (int, float))
                    and isinstance(value[1], (int, float))):
                x, y = float(value[0]), float(value[1])
                altitude = float(value[2]) if len(value) >= 3 and value[2] is not None else None
                if not (math.isfinite(x) and math.isfinite(y)):
                    raise ValueError(f"Coordonnée non finie : {value}")
                output.append((x, y, altitude))
            elif isinstance(value, (list, tuple)):
                for child in value:
                    visit(child)
        visit(obj.get("coordinates"))
    else:
        raise ValueError(f"Type GeoJSON non pris en charge : {kind!r}")


def reproject_coordinates(coordinates, source_crs):
    """Reprojette les coordonnées du CRS source vers WGS84 (EPSG:4326)."""
    if Transformer is None:
        raise RuntimeError(
            "La bibliothèque pyproj est nécessaire pour gérer --crs. "
            "Installe-la avec : pip install pyproj"
        )

    try:
        source = CRS.from_user_input(source_crs)
        target = CRS.from_epsg(4326)
        transformer = Transformer.from_crs(source, target, always_xy=True)
    except Exception as error:
        raise ValueError(f"CRS invalide ({source_crs!r}) : {error}") from error

    transformed = []
    for x, y, altitude in coordinates:
        try:
            if altitude is None:
                lon, lat = transformer.transform(x, y, errcheck=True)
                z = None
            else:
                lon, lat, z_out = transformer.transform(x, y, altitude, errcheck=True)
                # Certaines transformations 2D renvoient le Z inchangé ; on le conserve.
                z = float(z_out) if z_out is not None and math.isfinite(z_out) else altitude
        except Exception as error:
            raise ValueError(f"Échec de reprojection pour la coordonnée {(x, y, altitude)} : {error}") from error

        if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError(
                f"Coordonnée géographique invalide après reprojection : {(lon, lat)}. "
                f"Vérifie le CRS source ({source_crs})."
            )
        transformed.append((float(lon), float(lat), z))
    return transformed


def local_xy(points):
    """Projection locale équirectangulaire en mètres, adaptée aux zones locales."""
    coords = np.asarray(points, dtype=float)
    lon0 = math.radians(float(coords[:, 0].mean()))
    lat0 = math.radians(float(coords[:, 1].mean()))
    lon = np.radians(coords[:, 0])
    lat = np.radians(coords[:, 1])
    x = EARTH_RADIUS_M * (lon - lon0) * math.cos(lat0)
    y = EARTH_RADIUS_M * (lat - lat0)
    return np.column_stack((x, y))


def nearest_neighbour_order(points, start=0):
    n = len(points)
    visited = np.zeros(n, dtype=bool)
    order = [start]
    visited[start] = True
    for _ in range(n - 1):
        delta = points - points[order[-1]]
        distances = np.linalg.norm(delta, axis=1)
        distances[visited] = np.inf
        nxt = int(np.argmin(distances))
        order.append(nxt)
        visited[nxt] = True
    return np.asarray(order, dtype=int)


def two_opt(points, order, max_passes=100):
    """Améliore un chemin ouvert en inversant les segments qui le raccourcissent."""
    order = np.asarray(order, dtype=int).copy()
    n = len(order)
    for _ in range(max_passes):
        improved = False
        for i in range(-1, n - 2):
            a = points[order[i]] if i >= 0 else None
            b = points[order[i + 1]]
            for j in range(i + 2, n):
                c = points[order[j]]
                if j + 1 < n:
                    d = points[order[j + 1]]
                    removed = np.linalg.norm(c - d)
                    added = np.linalg.norm(b - d)
                else:
                    removed = added = 0.0
                if i >= 0:
                    removed += np.linalg.norm(a - b)
                    added += np.linalg.norm(a - c)
                elif j == n - 1:
                    # Inverser tout le chemin ne change pas sa longueur.
                    continue
                if added < removed - 1e-9:
                    order[i + 1:j + 1] = order[i + 1:j + 1][::-1]
                    improved = True
                    break
            if improved:
                break
        if not improved:
            break
    return order


def order_points(points, method):
    if method == "input" or len(points) < 3:
        return np.arange(len(points))
    xy = local_xy(points)
    # Plusieurs départs limitent la dépendance au premier point choisi.
    centre = xy.mean(axis=0)
    starts = list(dict.fromkeys([
        int(np.argmax(np.linalg.norm(xy - centre, axis=1))),
        int(np.argmin(np.linalg.norm(xy - centre, axis=1))),
        0,
    ]))
    best = None
    best_length = float("inf")
    for start in starts:
        candidate = two_opt(xy, nearest_neighbour_order(xy, start))
        length = np.linalg.norm(np.diff(xy[candidate], axis=0), axis=1).sum()
        if length < best_length:
            best, best_length = candidate, length
    return best


def simplify_polyline(points, tolerance):
    """Masque Douglas-Peucker : écart maximal à la corde inférieur à tolerance."""
    if len(points) <= 2 or tolerance <= 0:
        return np.ones(len(points), dtype=bool)
    xy = local_xy(points)
    keep = np.zeros(len(points), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last <= first + 1:
            continue
        segment = xy[last] - xy[first]
        inner = xy[first + 1:last] - xy[first]
        length2 = float(segment @ segment)
        if length2 > 0:
            along = np.clip(inner @ segment / length2, 0.0, 1.0)
            distances = np.linalg.norm(inner - np.outer(along, segment), axis=1)
        else:
            distances = np.linalg.norm(inner, axis=1)
        k = int(np.argmax(distances))
        if distances[k] > tolerance:
            index = first + 1 + k
            keep[index] = True
            stack.extend([(first, index), (index, last)])
    return keep


def path_length(points):
    """Longueur horizontale géodésique approximée par la projection locale."""
    if len(points) < 2:
        return 0.0
    xy = local_xy(points)
    return float(np.linalg.norm(np.diff(xy, axis=0), axis=1).sum())


def write_gpx(path, coordinates, name):
    ET.register_namespace("", GPX_NAMESPACE)
    root = ET.Element(f"{{{GPX_NAMESPACE}}}gpx", {
        "version": "1.1", "creator": "geojson_to_gpx"
    })
    track = ET.SubElement(root, f"{{{GPX_NAMESPACE}}}trk")
    ET.SubElement(track, f"{{{GPX_NAMESPACE}}}name").text = name
    segment = ET.SubElement(track, f"{{{GPX_NAMESPACE}}}trkseg")
    for lon, lat, altitude in coordinates:
        point = ET.SubElement(segment, f"{{{GPX_NAMESPACE}}}trkpt", {
            "lat": f"{lat:.10f}", "lon": f"{lon:.10f}"
        })
        if altitude is not None:
            ET.SubElement(point, f"{{{GPX_NAMESPACE}}}ele").text = f"{altitude:.3f}"
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def build_track(source, method="path", tolerance=0.0, source_crs="EPSG:4326"):
    with source.open("r", encoding="utf-8") as stream:
        geojson = json.load(stream)
    coordinates = []
    collect_coordinates(geojson, coordinates)
    if len(coordinates) < 2:
        raise ValueError("Le GeoJSON doit contenir au moins deux coordonnées.")

    # Toutes les coordonnées sont converties en longitude/latitude WGS84
    # avant le calcul de la trajectoire et l'écriture du GPX.
    coordinates = reproject_coordinates(coordinates, source_crs)
    points = np.asarray([[p[0], p[1]] for p in coordinates], dtype=float)
    order = order_points(points, method)
    ordered = [coordinates[i] for i in order]
    ordered_xy = np.asarray([[p[0], p[1]] for p in ordered], dtype=float)
    if tolerance > 0:
        keep = simplify_polyline(ordered_xy, tolerance)
        ordered = [point for point, selected in zip(ordered, keep) if selected]
        ordered_xy = ordered_xy[keep]
    return ordered, path_length(ordered_xy), len(ordered)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Fichier GeoJSON source.")
    parser.add_argument("--output", type=Path, help="GPX de sortie (défaut : même nom que le GeoJSON).")
    parser.add_argument("--crs", default="EPSG:4326",
                        help="CRS des coordonnées du GeoJSON source (défaut : EPSG:4326). "
                             "Exemples : EPSG:2154, EPSG:32631, EPSG:4326.")
    parser.add_argument("--order", choices=("path", "input"), default="path",
                        help="path : optimisation géométrique (défaut) ; input : ordre du GeoJSON.")
    parser.add_argument("--tolerance", type=float, default=0.0,
                        help="Simplification Douglas-Peucker en mètres (0 = aucune simplification).")
    parser.add_argument("--name", default="Trajectoire GeoJSON", help="Nom de la trace GPX.")
    args = parser.parse_args()

    output = args.output or args.input.with_suffix(".gpx")
    try:
        coordinates, length, count = build_track(
            args.input, args.order, args.tolerance, args.crs
        )
        write_gpx(output, coordinates, args.name)
    except (OSError, json.JSONDecodeError, ValueError, RuntimeError) as error:
        print(f"[erreur] {error}", file=sys.stderr)
        raise SystemExit(1)
    print(f"[gpx] {count} sommets, longueur {length:.1f} m -> {output}")


if __name__ == "__main__":
    main()
