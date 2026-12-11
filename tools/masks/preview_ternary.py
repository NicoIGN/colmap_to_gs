#!/usr/bin/env python3
"""Colour preview of ternary training masks (0 empty, 1 keep, 2 ignore).

Writes one RGB PNG per mask into the output folder. The originals are not
touched and the pipeline does not read the preview.

Usage: python preview_ternary.py MASKS_DIR OUTPUT_DIR
"""

import argparse
from pathlib import Path

import numpy as np
from PIL import Image

COLORS = {
    0: (255, 200, 0),    # empty: yellow
    1: (0, 0, 0),        # keep: black
    2: (220, 0, 0),      # ignore: red
}


def colorize(codes):
    rgb = np.zeros((*codes.shape, 3), np.uint8)
    for code, color in COLORS.items():
        rgb[codes == code] = color
    unknown = ~np.isin(codes, list(COLORS))
    rgb[unknown] = (255, 0, 255)  # magenta: values outside 0/1/2
    return rgb


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("masks", type=Path, help="Dossier de masques ternaires (PNG)")
    parser.add_argument("output", type=Path, help="Dossier de sortie des aperçus")
    args = parser.parse_args()
    if not args.masks.is_dir():
        raise SystemExit(f"Dossier introuvable : {args.masks!r}")
    paths = sorted(args.masks.glob("*.png"))
    if not paths:
        raise SystemExit(f"Aucun PNG dans {args.masks!r}")
    args.output.mkdir(parents=True, exist_ok=True)
    for path in paths:
        with Image.open(path) as mask:
            codes = np.asarray(mask.convert("L"))
        Image.fromarray(colorize(codes)).save(args.output / path.name)
    print(f"{len(paths)} aperçu(s) écrit(s) dans {args.output}")


if __name__ == "__main__":
    main()
