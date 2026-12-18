#!/usr/bin/env python3
"""Écrire un fichier de positions ENU (`image X Y Z`) depuis les GPS EXIF, XMP sidecar ou métadonnées Panoramax.

Usage :
  gps_positions_file.py --images DIR [--panoramax-dataset DIR] --output FILE
  gps_positions_file.py --projection projection.json [--metadata DIR] --output FILE
Avec --panoramax-dataset, le point GPS des métadonnées STAC prime sur l'EXIF de l'image.
Avec --projection, les noms sont ceux des vues du sparse (vues équirectangulaires → originaux inversés).
"""

import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "panoramax"))
from dataset_layout import metadata_index  # noqa: E402
from georef_gps import image_gps, positions, write_positions  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def stac_gps(path):
    """(lat, lon, altitude) du point STAC, ou None si la géométrie est absente ou invalide."""
    geometry = json.loads(path.read_text()).get("feature", {}).get("geometry", {})
    coordinates = geometry.get("coordinates", [])
    if geometry.get("type") != "Point" or len(coordinates) < 2:
        return None
    lon, lat = coordinates[:2]
    altitude = coordinates[2] if len(coordinates) >= 3 else None
    numbers = (lat, lon) if altitude is None else (lat, lon, altitude)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in numbers):
        return None
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return None
    return float(lat), float(lon), None if altitude is None else float(altitude)


def from_images(root, dataset=None):
    metadata = metadata_index(dataset) if dataset else {}
    result = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        stac = metadata.get(path.stem)
        value = stac_gps(stac) if stac else None
        if value is None or value[2] is None:
            exif = image_gps(path)
            value = value if exif is None else (exif if value is None else (*value[:2], exif[2]))
        result[path.relative_to(root).as_posix()] = value
    return result


def from_projection(projection_path, metadata_dir):
    projection = json.loads(projection_path.read_text())
    originals = positions(projection["inputs"], metadata_dir)
    views = projection["inputs"]["views"]
    result = {}
    for view, original in views.items():
        value = originals.get(original)
        if value is not None:
            result[view] = tuple(value)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--images", type=Path, help="Dossier d'images (GPS EXIF, sinon XMP sidecar).")
    source.add_argument("--projection", type=Path, help="projection.json des vues équirectangulaires.")
    parser.add_argument("--panoramax-dataset", type=Path, help="Dossier Panoramax (metadata/ STAC), avec --images.")
    parser.add_argument("--metadata", type=Path, help="Métadonnées Panoramax (JSON par image), avec --projection.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--use-non-geolocalized-images",
        choices=("true", "false"),
        default="false",
    )
    args = parser.parse_args()

    try:
        gps = (
            from_images(args.images, args.panoramax_dataset)
            if args.images
            else from_projection(args.projection, args.metadata)
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_positions(
            gps,
            args.output,
            allow_missing_altitude=args.use_non_geolocalized_images == "true",
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"[ERREUR] Positions GPS : {error}")

    located = sum(
        value is not None and value[2] is not None
        for value in gps.values()
    )
    print(f"[GPS] {located} image(s) avec GPS et altitude dans {args.output}", flush=True)


if __name__ == "__main__":
    main()
