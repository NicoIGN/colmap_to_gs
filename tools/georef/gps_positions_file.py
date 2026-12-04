#!/usr/bin/env python3
"""Écrire un fichier de positions ENU (`image X Y Z`) depuis les GPS EXIF, XMP sidecar ou métadonnées Panoramax.

Usage :
  gps_positions_file.py --images DIR --output FILE
  gps_positions_file.py --projection projection.json [--metadata DIR] --output FILE
Avec --projection, les noms sont ceux des vues du sparse (vues équirectangulaires → originaux inversés).
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from georef_gps import image_gps, positions, write_positions  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def from_images(root):
    return {
        path.relative_to(root).as_posix(): image_gps(path)
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    }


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
    parser.add_argument("--metadata", type=Path, help="Métadonnées Panoramax (JSON par image), avec --projection.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        gps = from_images(args.images) if args.images else from_projection(args.projection, args.metadata)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_positions(gps, args.output)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"[ERREUR] Positions GPS : {error}")
    located = sum(value is not None for value in gps.values())
    print(f"[GPS] {located} image(s) géolocalisée(s) dans {args.output}", flush=True)


if __name__ == "__main__":
    main()
