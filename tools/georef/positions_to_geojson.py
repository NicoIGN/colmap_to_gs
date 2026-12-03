#!/usr/bin/env python3
"""
Convertit un fichier de positions GPS (WGS84) en GeoJSON projeté.

Format d'entrée (une position par ligne, séparateurs espaces) :
    index latitude longitude altitude [param1 ... paramN]
    ou nom_image X Y Z en mètres ENU, avec en-tête origin_lat/lon/alt.

Les lignes vides et celles commençant par '#' sont ignorées.
L'altitude est reprise telle quelle en Z : c'est une hauteur ellipsoïdale WGS84,
pas une altitude NGF-IGN69 (orthométrique).
Pour les positions ENU, le GeoJSON conserve le nom dans les attributs image et index.

Usage :
    python positions_to_geojson.py positions.txt -o positions.geojson
    python positions_to_geojson.py positions.txt --crs EPSG:2154
    python positions_to_geojson.py positions.txt --format kmz --images-dir images/
    python positions_to_geojson.py positions.txt --images-dir images/ -o filtre.geojson
    python positions_to_geojson.py positions.txt --format kml --images-dir images/ \
        --image-url-prefix https://exemple.org/images   (affichage dans Google Maps)

Avec --images-dir, seules les positions dont l'image (nom sans extension = index) existe dans le dossier
sont exportées. En KML/KMZ, l'image est affichée dans la bulle.
Un en-tête `# crs EPSG:xxxx` du fichier SFM_SP_POSITIONS indique le CRS des coordonnées X Y Z (défaut local_ENU).
KMZ : images embarquées (réduites à --image-max-size px) ; Google Earth les affiche, Google Maps
(Mes cartes) ne les affiche qu'à partir d'une URL publique (--image-url-prefix, KML).
"""

import argparse
import io
import json
import math
import os
import sys
import zipfile
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

from pyproj import CRS, Transformer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sfm" / "spirula"))
from gps_to_metric_positions import read_header_crs, read_header_origin, to_enu, to_local_enu

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
_TO_ECEF = Transformer.from_crs("EPSG:4326", "EPSG:4978", always_xy=True)
_FROM_ECEF = Transformer.from_crs("EPSG:4978", "EPSG:4326", always_xy=True)


def parse_line(line):
    """Retourne (index, lat, lon, alt, extra) ou lève ValueError."""
    values = [float(v) for v in line.split()]
    if len(values) < 4:
        raise ValueError("moins de 4 champs")
    if not all(math.isfinite(v) for v in values):
        raise ValueError("valeur non finie")
    index, latitude, longitude, altitude = values[:4]
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("coordonnées WGS84 hors bornes")
    index = int(index) if index.is_integer() else index
    return index, latitude, longitude, altitude, values[4:]


def build_image_index(images_dir):
    """Associe le nom (stem) de chaque image à son fichier, sous-dossiers inclus.

    Un nom numérique est aussi indexé sans zéros de tête (000001 -> 1), comme l'index des positions.
    """
    index = {}
    for path in sorted(images_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
            index.setdefault(path.stem, path)
            if path.stem.isdigit():
                index.setdefault(str(int(path.stem)), path)
    return index


def image_bytes(path, max_size):
    """Image source, ou JPEG réduit si max_size > 0 (fichiers KMZ plus légers)."""
    if not max_size:
        return path.read_bytes()
    from PIL import Image
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((max_size, max_size))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def find_image(image_index, index):
    """Fichier image dont le nom (sans extension) égale l'index de la position, ou None."""
    return image_index.get(str(index)) or image_index.get(Path(str(index)).stem)


def write_kml(features, output_path, name, fmt, images_dir=None, url_prefix=None, max_size=800):
    """KML (ou KMZ avec images embarquées) : un repère par position, image dans la bulle."""
    image_index = build_image_index(images_dir) if images_dir else {}
    embedded = {}
    placemarks, missing = [], 0
    for feature in features:
        props = feature["properties"]
        description = (f"index {props['index']}<br/>"
                       f"lat {props['latitude']:.7f}, lon {props['longitude']:.7f}<br/>"
                       f"alt WGS84 {props['altitude']:.2f} m")
        if images_dir:
            source = find_image(image_index, props["index"])
            if source is None:
                missing += 1
            else:
                if url_prefix:
                    src = url_prefix.rstrip("/") + "/" + quote(source.name)
                elif fmt == "kmz":
                    src = f"files/{source.name}"
                    embedded[src] = source
                else:
                    src = os.path.relpath(source.resolve(), output_path.parent.resolve()).replace(os.sep, "/")
                description = f'<img src="{escape(src)}" width="400"/><br/>' + description
        placemarks.append(
            f"<Placemark><name>{escape(str(props['index']))}</name>"
            f"<description><![CDATA[{description}]]></description>"
            f"<Point><altitudeMode>absolute</altitudeMode>"
            f"<coordinates>{props['longitude']:.8f},{props['latitude']:.8f},{props['altitude']:.3f}"
            f"</coordinates></Point></Placemark>")
    kml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<kml xmlns="http://www.opengis.net/kml/2.2">\n<Document>\n'
           f"<name>{escape(name)}</name>\n" + "\n".join(placemarks) + "\n</Document>\n</kml>\n")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "kmz":
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("doc.kml", kml)
            for arcname, source in embedded.items():
                archive.writestr(arcname, image_bytes(source, max_size))
    else:
        output_path.write_text(kml, encoding="utf-8")
    if images_dir:
        print(f"[OK] Images associées : {len(placemarks) - missing} ; sans image : {missing}")
    return 0


def enu_to_geodetic(x, y, z, origin):
    """Inverse de to_enu : ENU autour de l'origine (lat, lon, alt) -> WGS84."""
    lat0, lon0, h0 = origin
    ox, oy, oz = _TO_ECEF.transform(lon0, lat0, h0)
    phi, lam = math.radians(lat0), math.radians(lon0)
    sp, cp, sl, cl = math.sin(phi), math.cos(phi), math.sin(lam), math.cos(lam)
    dx = -sl * x - sp * cl * y + cp * cl * z
    dy = cl * x - sp * sl * y + cp * sl * z
    dz = cp * y + sp * z
    lon, lat, alt = _FROM_ECEF.transform(ox + dx, oy + dy, oz + dz)
    return lat, lon, alt


def parse_metric_line(line, origin, crs="local_ENU"):
    """`nom X Y Z` (SFM_SP_POSITIONS) -> (index, lat, lon, alt, extra)."""
    parts = line.split()
    if len(parts) != 4:
        raise ValueError("attendu `nom X Y Z`")
    try:
        x, y, z = (float(v) for v in parts[1:])
    except ValueError as exc:
        raise ValueError(str(exc)) from exc
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError("valeur non finie")
    x, y, z = to_local_enu((x, y, z), crs, origin)
    latitude, longitude, altitude = enu_to_geodetic(x, y, z, origin)
    return parts[0], latitude, longitude, altitude, [x, y, z]


def iter_positions(input_file):
    """Yield (numéro de ligne, ligne, résultat ou ValueError) ; format détecté par l'en-tête d'origine."""
    origin = read_header_origin(Path(input_file))
    crs = read_header_crs(Path(input_file)) if origin is not None else "local_ENU"
    parse = parse_line if origin is None else (lambda line: parse_metric_line(line, origin, crs))
    if origin is not None:
        print(f"[OK] Format SFM_SP_POSITIONS (CRS d'entrée {crs}, origine {origin[0]:.6f}, {origin[1]:.6f})")
    with open(input_file, "r", encoding="utf-8") as f:
        for line_number, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            try:
                yield line_number, line, parse(line)
            except ValueError as exc:
                yield line_number, line, exc


def read_gauge_origin(gauge_path):
    """Origine (lat, lon, alt) du repère ENU d'un gauge.txt, même lecture que splat_metadata.load_gauge_reference."""
    values = {}
    for raw in Path(gauge_path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            key, _, value = line.partition(" ")
            values[key] = value.strip()
    if not {"origin_lat", "origin_lon"} <= values.keys():
        raise ValueError(f"origin_lat / origin_lon absents de {gauge_path}")
    return float(values["origin_lat"]), float(values["origin_lon"]), float(values.get("origin_alt", 0))


def convert(input_file, output_file, target_crs="EPSG:2154", fmt="geojson",
            images_dir=None, image_url_prefix=None, image_max_size=800, enu_origin=None, gauge=None):
    enu = target_crs.upper() == "ENU" or gauge is not None
    if enu:
        origin = enu_origin or (read_gauge_origin(gauge) if gauge else None) or read_header_origin(Path(input_file))
        if origin is None:
            print("[ERREUR] --crs ENU nécessite l'origine du repère COLMAP (--enu-origin, ou en-tête du fichier).",
                  file=sys.stderr)
            return 1
        crs = None
        transformer = None
    else:
        crs = CRS.from_user_input(target_crs)
        transformer = Transformer.from_crs("EPSG:4326", crs, always_xy=True)

    if images_dir and not Path(images_dir).is_dir():
        print(f"[ERREUR] --images-dir introuvable : {images_dir}", file=sys.stderr)
        return 1
    try:
        declared_crs = read_header_crs(Path(input_file))
    except ValueError as exc:
        print(f"[ERREUR] En-tête # crs invalide dans {input_file} : {exc}", file=sys.stderr)
        return 1
    if read_header_origin(Path(input_file)) is None and declared_crs != "local_ENU":
        print(f"[ERREUR] En-tête # crs {declared_crs} sans origin_lat/origin_lon/origin_alt : "
              "les coordonnées X Y Z ne peuvent pas être localisées.", file=sys.stderr)
        return 1

    features = []
    skipped = 0
    for line_number, line, parsed in iter_positions(input_file):
        if isinstance(parsed, ValueError):
            print(f"[WARNING] Ligne {line_number} ignorée ({parsed}) : {line}", file=sys.stderr)
            skipped += 1
            continue
        index, latitude, longitude, altitude, extra = parsed
        if enu:
            x, y, z = to_enu(latitude, longitude, altitude, origin)
            coordinates = [x, y, z]
        else:
            x, y = transformer.transform(longitude, latitude)
            coordinates = [x, y, altitude]
        properties = {
            "index": index,
            "latitude": latitude,
            "longitude": longitude,
            "altitude": altitude,
            "extra": extra,
        }
        if isinstance(index, str):
            properties["image"] = index
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": coordinates},
            "properties": properties,
        })

    if images_dir:
        image_index = build_image_index(Path(images_dir))
        kept = [ft for ft in features if find_image(image_index, ft["properties"]["index"])]
        print(f"[OK] Positions sans image dans --images-dir, non exportées : {len(features) - len(kept)}")
        features = kept

    if not features:
        print(f"[ERREUR] Aucune position valide dans {input_file}", file=sys.stderr)
        return 1

    if fmt in ("kml", "kmz"):
        print(f"[OK] {len(features)} positions converties ({skipped} ignorées)")
        return write_kml(features, Path(output_file), Path(input_file).stem, fmt,
                         Path(images_dir) if images_dir else None, image_url_prefix, image_max_size)

    if enu:
        crs_member = {"type": "name", "properties": {"name": "local_ENU"}}
    else:
        crs_member = {"type": "name", "properties": {"name": f"urn:ogc:def:crs:{crs.to_authority()[0]}::{crs.to_authority()[1]}"}}
    geojson = {
        "type": "FeatureCollection",
        "name": Path(input_file).stem,
        "crs": crs_member,
        "features": features,
    }
    if enu:
        geojson["enu_origin_lat_lon_height"] = list(origin)

    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(geojson, f, indent=2, ensure_ascii=False)

    xs = [ft["geometry"]["coordinates"][0] for ft in features]
    ys = [ft["geometry"]["coordinates"][1] for ft in features]
    alts = [ft["properties"]["altitude"] for ft in features]
    print(f"[OK] {len(features)} positions converties ({skipped} ignorées)")
    if enu:
        print(f"[OK] Origine ENU (lat, lon, h) : {origin[0]:.9f}, {origin[1]:.9f}, {origin[2]:.3f}")
        print(f"[OK] Emprise ENU (m) : E [{min(xs):.2f}, {max(xs):.2f}] N [{min(ys):.2f}, {max(ys):.2f}]")
    else:
        print(f"[OK] Emprise {crs.to_string()} : X [{min(xs):.2f}, {max(xs):.2f}] "
              f"Y [{min(ys):.2f}, {max(ys):.2f}]")
    print(f"[OK] Altitude WGS84 : [{min(alts):.2f}, {max(alts):.2f}] m")
    print(f"[OK] Fichier créé : {output_path}")
    return 0


def parse_enu_origin(value):
    try:
        lat, lon, height = (float(v) for v in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("attendu lat,lon,hauteur") from exc
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise argparse.ArgumentTypeError("coordonnées WGS84 hors bornes")
    return lat, lon, height


def main():
    parser = argparse.ArgumentParser(description="Conversion GPS WGS84 vers GeoJSON projeté")
    parser.add_argument("input", help="Fichier de positions")
    parser.add_argument("-o", "--output", default=None, help="Fichier GeoJSON de sortie")
    parser.add_argument("--crs", default="EPSG:2154",
                        help="CRS cible pour GeoJSON (défaut : Lambert-93) ; ENU = coordonnées locales Est/Nord/Haut")
    parser.add_argument("--gauge", default=None,
                        help="gauge.txt du SfM géoréférencé : origine du repère ; active la sortie ENU "
                             "(même repère que le sparse COLMAP)")
    parser.add_argument("--enu-origin", type=parse_enu_origin, default=None,
                        help="--crs ENU : origine lat,lon,hauteur du repère COLMAP ; "
                             "prioritaire sur l'en-tête du fichier, requise sinon")
    parser.add_argument("--format", choices=["geojson", "kml", "kmz"], default="geojson",
                        help="Format de sortie (kml/kmz : WGS84, importable dans Google Maps / Earth)")
    parser.add_argument("--images-dir", help="Dossier d'images (sous-dossiers inclus) : seules les positions dont "
                                             "l'image (nom sans extension = index) existe sont exportées ; "
                                             "kml/kmz : image affichée dans la bulle")
    parser.add_argument("--image-url-prefix", help="kml : URL publique du dossier d'images "
                                                   "(requis pour l'affichage dans Google Maps)")
    parser.add_argument("--image-max-size", type=int, default=800,
                        help="kmz : côté max des images embarquées en px (0 = copie d'origine)")
    args = parser.parse_args()
    if args.gauge and args.crs.upper() not in ("EPSG:2154", "ENU"):
        parser.error("--gauge exporte dans le repère ENU : ne pas combiner avec --crs")
    if args.gauge and args.format != "geojson":
        parser.error("--gauge nécessite --format geojson")
    if args.image_url_prefix and args.format != "kml":
        parser.error("--image-url-prefix nécessite --format kml")

    output = args.output or str(Path(args.input).with_suffix(f".{args.format}"))
    sys.exit(convert(args.input, output, args.crs, args.format, args.images_dir,
                     args.image_url_prefix, args.image_max_size, args.enu_origin, args.gauge))


if __name__ == "__main__":
    main()
