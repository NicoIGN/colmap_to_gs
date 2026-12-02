#!/usr/bin/env python3
"""Écrit un sidecar XMP (`<image>.xmp`) par image, avec sa position GPS, depuis un fichier de positions ENU.

Le fichier de positions porte l'origine en en-tête (`# origin_lat/lon/alt`) et une ligne `image X Y Z` (ENU, m).
Les sidecars donnent à Spirula les positions GPS de chaque image (exif:GPSLatitude/Longitude/Altitude, ISO 16684-1),
lues par le patch install/spirula/patch/0002-read-xmp-sidecar-gps.patch.

Usage : python positions_to_xmp.py --positions SFM_SP_METRIC_POSITIONS.txt --images-dir DIR
Les images absentes du fichier ne reçoivent pas de sidecar. Les sidecars existants sont remplacés.
"""

import argparse
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools" / "georef"))
sys.path.insert(0, str(REPO / "tools" / "sfm" / "spirula"))

from gps_to_metric_positions import read_header_crs, read_header_origin, to_local_enu  # noqa: E402
from positions_to_geojson import enu_to_geodetic  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}

XMP_TEMPLATE = """<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:exif="http://ns.adobe.com/exif/1.0/"
   exif:GPSLatitude="{lat}" exif:GPSLongitude="{lon}"
   exif:GPSAltitudeRef="{alt_ref}" exif:GPSAltitude="{alt}"/>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""


def dms(value, positive, negative):
    """Degrés, minutes décimales et hémisphère : `48,52.7140800N`."""
    hemi = positive if value >= 0 else negative
    value = abs(value)
    degrees = math.floor(value)
    minutes = (value - degrees) * 60
    return f"{degrees},{minutes:.7f}{hemi}"


def read_positions(path):
    """Retourne (origine (lat, lon, alt), {nom: (x, y, z)}) ; lève ValueError si l'origine manque."""
    origin = read_header_origin(Path(path))
    if origin is None:
        raise ValueError(f"en-tête origin_lat/origin_lon/origin_alt absent : {path}")
    positions = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        parts = raw.split()
        if not parts or parts[0].startswith("#"):
            continue
        if len(parts) != 4:
            raise ValueError(f"ligne invalide (attendu `image X Y Z`) : {raw}")
        positions[parts[0]] = tuple(float(v) for v in parts[1:])
    if not positions:
        raise ValueError(f"aucune position dans {path}")
    crs = read_header_crs(Path(path))
    positions = {name: to_local_enu(xyz, crs, origin) for name, xyz in positions.items()}
    return origin, positions


def sidecar_text(latitude, longitude, altitude):
    alt_ref = "1" if altitude < 0 else "0"
    return XMP_TEMPLATE.format(
        lat=dms(latitude, "N", "S"),
        lon=dms(longitude, "E", "W"),
        alt_ref=alt_ref,
        alt=f"{round(abs(altitude) * 1000)}/1000",
    )


def write_sidecars(positions_file, images_dir):
    """Écrit `<image>.xmp` pour chaque image du dossier (récursif) présente dans le fichier. Retourne (écrits, absents)."""
    origin, positions = read_positions(positions_file)
    written, missing = 0, 0
    for path in sorted(Path(images_dir).rglob("*")):
        if path.suffix.lower() not in IMAGE_SUFFIXES or not (path.is_file() or path.is_symlink()):
            continue
        key = next((k for k in (path.name, path.stem) if k in positions), None)
        if key is None:
            missing += 1
            continue
        x, y, z = positions[key]
        latitude, longitude, altitude = enu_to_geodetic(x, y, z, origin)
        sidecar = path.with_name(path.name + ".xmp")
        sidecar.write_text(sidecar_text(latitude, longitude, altitude), encoding="utf-8")
        written += 1
    return written, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--positions", required=True, help="Fichier de positions ENU (SFM_SP_METRIC_POSITIONS)")
    parser.add_argument("--images-dir", required=True, help="Dossier d'images lu par Spirula")
    args = parser.parse_args()
    try:
        written, missing = write_sidecars(args.positions, args.images_dir)
    except (OSError, ValueError) as exc:
        print(f"[ERREUR] Sidecars XMP : {exc}", file=sys.stderr)
        return 1
    print(f"[XMP] {written} sidecar(s) écrit(s) ; {missing} image(s) sans position")
    if written == 0:
        print("[ERREUR] Aucun sidecar XMP : aucune image ne correspond au fichier de positions.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
