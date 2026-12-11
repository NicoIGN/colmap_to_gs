#!/usr/bin/env python3
"""Générer le fichier SFM_POSITIONS (`image X Y Z`) à partir d'un fichier d'événements et d'un `.pos`.

Chaque image `stream_..._<ID>.jpg` (ID = dernier nombre du nom) reçoit le timestamp de l'événement `<ID>`,
puis une position interpolée dans le `.pos` (temps, lat, lon, hauteur).

--crs choisit le format des coordonnées écrites, déclaré dans l'en-tête `# crs` :
  EPSG:4326   lon lat h (WGS84 ; cas courant)
  epsg:2154   X Y Z en projection (Z = hauteur ellipsoïdale)
  local_ENU   X Y Z en mètres ENU autour de l'origine (moyenne des positions)
L'en-tête `# origin_lat/lon/alt` est toujours écrit : c'est l'origine de la référence géographique.

Usage : make_metric_positions.py --events EVENTS --pos POS --images-dir DIR --crs CRS --output FICHIER
"""

import argparse
import sys
from pathlib import Path

from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gps_to_metric_positions import image_id, interpolate, read_events, read_pos, to_enu  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "libs" / "python"))
from crs import normalize_crs  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
LOCAL_ENU = "local_ENU"


def parse_crs(value: str) -> str:
    return LOCAL_ENU if value.lower() == LOCAL_ENU.lower() else normalize_crs(value)


def build(images, events_path, pos_path, crs):
    """Retourne (origine, lignes de positions, noms ignorés). Les coordonnées sont écrites dans `crs`."""
    events = read_events(events_path)
    rows = read_pos(pos_path)
    fixes, names, skipped = [], [], []
    for path in images:
        try:
            index = image_id(path.name)
            if index not in events:
                raise ValueError(f"index {index} absent de {events_path}")
            fixes.append(interpolate(rows, events[index]))
            names.append(path.name)
        except ValueError as error:
            skipped.append(f"{path.name} : {error}")
    if not fixes:
        raise ValueError("aucune image n'a de position")
    origin = tuple(sum(f[k] for f in fixes) / len(fixes) for k in range(3))

    if crs == LOCAL_ENU:
        coords = [to_enu(*fix, origin) for fix in fixes]
        lines = [f"{n} {x:.4f} {y:.4f} {z:.4f}" for n, (x, y, z) in zip(names, coords)]
    elif crs == "EPSG:4326":
        lines = [f"{n} {lon:.9f} {lat:.9f} {h:.3f}" for n, (lat, lon, h) in zip(names, fixes)]
    else:
        to_crs = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        coords = []
        for lat, lon, h in fixes:
            x, y = to_crs.transform(lon, lat)
            coords.append((x, y, h))
        lines = [f"{n} {x:.4f} {y:.4f} {z:.4f}" for n, (x, y, z) in zip(names, coords)]
    return origin, lines, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--events", type=Path, required=True, help="Fichier d'événements (index timestamp)")
    parser.add_argument("--pos", type=Path, required=True, help="Fichier .pos (temps lat lon hauteur ...)")
    parser.add_argument("--images-dir", type=Path, required=True, help="Dossier des images (jpg, jpeg, png)")
    parser.add_argument("--crs", type=parse_crs, required=True, help="EPSG:4326, epsg:2154 ou local_ENU")
    parser.add_argument("--output", type=Path, required=True, help="Fichier SFM_POSITIONS à écrire")
    args = parser.parse_args()

    images = sorted(p for p in args.images_dir.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    if not images:
        sys.exit(f"[ERREUR] aucune image dans {args.images_dir}")
    try:
        origin, lines, skipped = build(images, args.events, args.pos, args.crs)
    except ValueError as error:
        sys.exit(f"[ERREUR] {error}")

    header = [f"# origin_lat {origin[0]:.9f}", f"# origin_lon {origin[1]:.9f}",
              f"# origin_alt {origin[2]:.3f}", f"# crs {args.crs}"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(header + lines) + "\n", encoding="utf-8")
    print(f"[OK] {len(lines)}/{len(images)} images écrites dans {args.output} (crs {args.crs})", flush=True)
    for message in skipped:
        print(f"[AVERTISSEMENT] image ignorée : {message}", file=sys.stderr)


if __name__ == "__main__":
    main()
