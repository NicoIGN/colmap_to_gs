#!/usr/bin/env python3
"""Planifie les dalles du mode GRID et sélectionne les images de chaque dalle.

La grille nominale utilise GRID_TILE_SIZE, indépendamment de GRID_OVERLAP. Chaque emprise `core`
est étendue de GRID_OVERLAP vers chaque voisine, sans dépasser la BBOX. Les dalles voisines
partagent donc 2 × GRID_OVERLAP. L'emprise de calcul `compute` ajoute GRID_MARGIN autour du core ;
seul le splat clippé sur `core` est exporté.

Sous-commandes :
  plan            manifest.json : dalles, emprises core et compute ; tiles.geojson : emprises core
                  dans --out-crs (défaut 4326) ; tiles_grid_crs.geojson : emprises dans --crs
  select-images   liens symboliques des images dont la position (fichier --positions, sinon GPS EXIF) est dans l'emprise compute
"""

import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile

from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "georef"))
from georef_gps import image_gps  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sfm" / "spirula"))
from gps_to_metric_positions import read_header_crs, read_header_origin, to_enu, to_local_enu  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs" / "python"))
from crs import epsg_code  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".JPG", ".JPEG"}


def parse_bbox(text):
    values = [float(v) for v in text.split(",")]
    if len(values) != 4:
        raise ValueError("GRID_BBOX doit être xmin,ymin,xmax,ymax")
    xmin, ymin, xmax, ymax = values
    if not (xmin < xmax and ymin < ymax):
        raise ValueError("GRID_BBOX : xmin < xmax et ymin < ymax sont requis")
    return xmin, ymin, xmax, ymax


def _axis_intervals(low, high, size, overlap):
    count = math.ceil((high - low) / size)
    return [
        (max(low, low + i * size - overlap),
         min(high, low + (i + 1) * size + overlap))
        for i in range(count)
    ]


def plan_tiles(bbox, tile_size, overlap, margin):
    """Retourne la liste des dalles ; emprises en tuples (xmin, ymin, xmax, ymax) dans le CRS de la bbox."""
    if tile_size <= 0:
        raise ValueError("GRID_TILE_SIZE doit être > 0")
    if overlap < 0 or overlap >= tile_size:
        raise ValueError("GRID_OVERLAP doit être >= 0 et < GRID_TILE_SIZE")
    if margin < 0:
        raise ValueError("GRID_MARGIN doit être >= 0")
    xmin, ymin, xmax, ymax = bbox
    xs = _axis_intervals(xmin, xmax, tile_size, overlap)
    ys = _axis_intervals(ymin, ymax, tile_size, overlap)
    tiles = []
    for row, (y0, y1) in enumerate(ys):
        for col, (x0, x1) in enumerate(xs):
            core = tuple(round(v, 6) for v in (x0, y0, x1, y1))
            compute = tuple(round(v, 6) for v in (core[0] - margin, core[1] - margin,
                                                  core[2] + margin, core[3] + margin))
            tiles.append({
                "id": f"tile_{row:03d}_{col:03d}",
                "row": row,
                "col": col,
                "core": list(core),
                "compute": list(compute),
            })
    return tiles


def write_manifest(path, bbox, epsg, tile_size, overlap, margin, tiles):
    manifest = {
        "bbox": list(bbox),
        "epsg": epsg,
        "tile_size": tile_size,
        "overlap": overlap,
        "margin": margin,
        "tiles": tiles,
    }
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".manifest.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def protect_existing_grid(path, epsg, tiles):
    root = path.parent
    has_work = (root / "work").is_dir() and any((root / "work").iterdir())
    has_splats = (root / "splats").is_dir() and any((root / "splats").glob("*.splat"))
    if not path.is_file() or not (has_work or has_splats):
        return
    previous = json.loads(path.read_text(encoding="utf-8"))

    def geometry(items):
        return [(tile["id"], tile["core"], tile["compute"]) for tile in items]

    if previous["epsg"] != epsg or geometry(previous["tiles"]) != geometry(tiles):
        raise ValueError("Grille existante incompatible avec le nouveau découpage : "
                         "utiliser un nouveau GRID_OUTPUT_DIR pour ne pas réutiliser les anciennes dalles.")


def tiles_geojson(tiles, epsg, out_epsg=4326, edge_points=11):
    """FeatureCollection GeoJSON des emprises `core`, reprojetées en EPSG:out_epsg ; bords densifiés."""
    to_out = Transformer.from_crs(f"EPSG:{epsg}", f"EPSG:{out_epsg}", always_xy=True)
    features = []
    for tile in tiles:
        x0, y0, x1, y1 = tile["core"]
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        ring = []
        for (ax, ay), (bx, by) in zip(corners, corners[1:]):
            for step in range(edge_points - 1):
                t = step / (edge_points - 1)
                ring.append(to_out.transform(ax + (bx - ax) * t, ay + (by - ay) * t))
        ring.append(ring[0])
        features.append({
            "type": "Feature",
            "properties": {"id": tile["id"], "row": tile["row"], "col": tile["col"],
                           "epsg_native": epsg, "core_native": tile["core"],
                           **({"image_count": tile["image_count"]} if "image_count" in tile else {})},
            "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in ring]]},
        })
    return {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": f"urn:ogc:def:crs:EPSG::{out_epsg}"}},
        "features": features,
    }


def inside(point, box):
    x, y = point
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def read_positions(path):
    """Positions WGS84 externes : `nom_image lat lon [alt]` ; '#' commente. Retourne {nom: (lat, lon, alt)}."""
    positions = {}
    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        if len(fields) < 3:
            raise ValueError(f"{path} ligne {number} : format attendu `nom_image lat lon [alt]`")
        altitude = float(fields[3]) if len(fields) > 3 else 0.0
        positions[fields[0]] = (float(fields[1]), float(fields[2]), altitude)
    return positions


def select_images(images_dir, epsg, tiles, positions=None, verbose=False, points=None):
    """Retourne {tile_id: [images]}.

    La position vient du fichier externe `positions` (prioritaire, clé = nom de fichier) ou, à défaut,
    des GPS EXIF. Lève une erreur si une image n'a ni l'un ni l'autre.
    """
    to_projected = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    selection = {tile["id"]: [] for tile in tiles}
    paths = sorted(p for p in Path(images_dir).iterdir() if p.suffix in IMAGE_SUFFIXES)
    if not paths:
        raise ValueError(f"Aucune image JPEG dans {images_dir}")
    step = max(1, len(paths) // 10)
    for index, path in enumerate(paths, 1):
        if index % step == 0 or index == len(paths):
            print(f"[select-images] positions lues : {index}/{len(paths)}", flush=True)
        if positions and path.name in positions:
            lat, lon, _ = positions[path.name]
        else:
            lat, lon, _ = image_gps(path)
        if lat is None or lon is None:
            raise ValueError(f"{path.name} : aucune position (ni GPS EXIF, ni GRID_POSITIONS)")
        point = to_projected.transform(lon, lat)
        if points is not None:
            points[path.name] = point
        hits = [tile["id"] for tile in tiles if inside(point, tile["compute"])]
        for tile in tiles:
            if tile["id"] in hits:
                selection[tile["id"]].append(path)
        if verbose:
            source = "GRID_POSITIONS" if positions and path.name in positions else "EXIF"
            print(f"[verbose] {path.name} {source} lat={lat:.8f} lon={lon:.8f} -> {hits or 'aucune dalle'}", flush=True)
    return selection


def keep_tiles_with_core_images(selection, points, tiles):
    """Vide la sélection des dalles dont aucune image n'est dans l'emprise core (zone exportée).

    Une dalle dont les images ne sont que dans la marge de calcul n'est pas calculée.
    """
    cores = {tile["id"]: tile["core"] for tile in tiles}
    result = {}
    for tile_id, paths in selection.items():
        has_core_image = any(path.name in points and inside(points[path.name], cores[tile_id]) for path in paths)
        result[tile_id] = paths if has_core_image else []
    return result


def select_from_metric(images_dir, epsg, tiles, metric_file, verbose=False, points=None):
    """Sélection à partir de SFM_SP_POSITIONS (ENU en mètres autour de l'origine d'en-tête), sans lire les EXIF.

    Les images absentes du fichier métrique sont ignorées et comptées dans le message.
    """
    origin = read_header_origin(Path(metric_file))
    if origin is None:
        raise ValueError(f"{metric_file} : en-tête `# origin_lat/lon/alt` absent")
    rows = {}
    for raw in Path(metric_file).read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name, x, y, z = line.split()
        rows[name] = (float(x), float(y), float(z))
    crs = read_header_crs(Path(metric_file))
    rows = {name: to_local_enu(xyz, crs, origin) for name, xyz in rows.items()}

    lat0, lon0, h0 = origin
    to_ecef = Transformer.from_crs("EPSG:4326", "EPSG:4978", always_xy=True)
    ox, oy, oz = to_ecef.transform(lon0, lat0, h0)
    phi, lam = math.radians(lat0), math.radians(lon0)
    sp, cp, sl, cl = math.sin(phi), math.cos(phi), math.sin(lam), math.cos(lam)
    to_projected = Transformer.from_crs("EPSG:4978", f"EPSG:{epsg}", always_xy=True)

    selection = {tile["id"]: [] for tile in tiles}
    if images_dir is None:
        paths = [Path(name) for name in sorted(rows)]
    else:
        paths = sorted(p for p in Path(images_dir).iterdir() if p.suffix in IMAGE_SUFFIXES)
        if not paths:
            raise ValueError(f"Aucune image JPEG dans {images_dir}")
    skipped = 0
    step = max(1, len(paths) // 10)
    for index, path in enumerate(paths, 1):
        if index % step == 0 or index == len(paths):
            print(f"[select-images] positions lues : {index}/{len(paths)}", flush=True)
        if path.name not in rows:
            skipped += 1
            continue
        east, north, up = rows[path.name]
        dx = -sl * east - sp * cl * north + cp * cl * up
        dy = cl * east - sp * sl * north + cp * sl * up
        dz = cp * north + sp * up
        x, y, _ = to_projected.transform(ox + dx, oy + dy, oz + dz)
        point = (x, y)
        if points is not None:
            points[path.name] = point
        hits = [tile["id"] for tile in tiles if inside(point, tile["compute"])]
        for tile in tiles:
            if tile["id"] in hits:
                selection[tile["id"]].append(path)
        if verbose:
            print(f"[verbose] {path.name} METRIC enu=({east:.3f}, {north:.3f}, {up:.3f}) "
                  f"x={x:.3f} y={y:.3f} -> {hits or 'aucune dalle'}", flush=True)
    if skipped:
        print(f"[select-images] {skipped} image(s) absente(s) de SFM_SP_POSITIONS, ignorée(s)", flush=True)
    return selection


def run_selection(images_dir, epsg, tiles, positions=None, global_metric=None, verbose=False, points=None):
    """Sélection par dalle : positions externes, sinon fichier métrique global si fourni, sinon EXIF GPS."""
    if positions is None and global_metric is not None:
        return select_from_metric(images_dir, epsg, tiles, global_metric, verbose, points)
    return select_images(images_dir, epsg, tiles, positions, verbose, points)


def positions_geojson(points, tiles, epsg, out_epsg=4326):
    """FeatureCollection de points {nom: (x, y)} en EPSG:epsg, reprojetés en EPSG:out_epsg, avec les dalles de compute."""
    to_out = Transformer.from_crs(f"EPSG:{epsg}", f"EPSG:{out_epsg}", always_xy=True)
    features = []
    for name, point in sorted(points.items()):
        x, y = to_out.transform(*point)
        hits = [tile["id"] for tile in tiles if inside(point, tile["compute"])]
        features.append({
            "type": "Feature",
            "properties": {"name": name, "tiles": hits},
            "geometry": {"type": "Point", "coordinates": [x, y]},
        })
    collection = {"type": "FeatureCollection", "features": features}
    if out_epsg != 4326:
        collection["crs"] = {"type": "name", "properties": {"name": f"urn:ogc:def:crs:EPSG::{out_epsg}"}}
    return collection


def write_tile_metric(selection, tiles, epsg, output_dir, positions=None, global_metric=None):
    """Écrit work/<dalle>/metric_positions.txt (SFM_SP_POSITIONS) pour chaque dalle non vide.

    - positions externes : repère ENU centré sur le centre de la dalle, convention de
      gps_to_metric_positions (en-tête `# origin_lat/lon/alt`, lignes `image X Y Z`).
    - sinon fichier métrique global : lignes filtrées sur les images de la dalle, repère inchangé.
    Retourne {dalle: chemin}. Sans source de positions, retourne {}.
    """
    if positions is None and global_metric is None:
        return {}
    to_wgs84 = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    global_header, global_rows = [], {}
    if global_metric is not None:
        for raw in Path(global_metric).read_text(encoding="utf-8").splitlines():
            if not raw.strip() or raw.startswith("#"):
                global_header.append(raw)
            else:
                global_rows[raw.split()[0]] = raw
    written = {}
    for tile in tiles:
        names = [path.name for path in selection[tile["id"]]]
        if not names:
            (Path(output_dir) / tile["id"] / "metric_positions.txt").unlink(missing_ok=True)
            continue
        if positions is not None:
            x0, y0, x1, y1 = tile["core"]
            lon, lat = to_wgs84.transform((x0 + x1) / 2, (y0 + y1) / 2)
            origin = (lat, lon, 0.0)
            lines = [f"# origin_lat {origin[0]:.9f}", f"# origin_lon {origin[1]:.9f}", f"# origin_alt {origin[2]:.3f}", "# crs local_ENU"]
            for name in names:
                if name not in positions:
                    raise ValueError(f"{name} : absente de GRID_POSITIONS (requise pour le fichier métrique de la dalle)")
                x, y, z = to_enu(*positions[name], origin)
                lines.append(f"{name} {x:.4f} {y:.4f} {z:.4f}")
        else:
            missing = [name for name in names if name not in global_rows]
            if missing:
                raise ValueError(f"{missing[0]} : absente de SFM_SP_POSITIONS")
            lines = global_header + [global_rows[name] for name in names]
        target = Path(output_dir) / tile["id"] / "metric_positions.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        written[tile["id"]] = target
    return written


def link_selection(selection, output_dir):
    """Crée output_dir/<tile>/images/ avec des liens symboliques vers les images retenues.

    Les liens d'une sélection précédente qui n'est plus retenue sont supprimés (sinon une dalle
    garde des images de marge posées par un run antérieur).
    """
    for tile_id, paths in selection.items():
        target = Path(output_dir) / tile_id / "images"
        target.mkdir(parents=True, exist_ok=True)
        wanted = {path.name for path in paths}
        for stale in target.iterdir():
            if stale.name not in wanted and stale.is_symlink():
                stale.unlink()
        for path in paths:
            link = target / path.name
            if not link.exists():
                link.symlink_to(path.resolve())
    return {tile_id: len(paths) for tile_id, paths in selection.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="Écrire le manifest des dalles")
    plan.add_argument("--bbox", required=True)
    plan.add_argument("--crs", dest="epsg", type=epsg_code, required=True, help="CRS de la bbox et des dalles (ex. EPSG:2154)")
    plan.add_argument("--tile-size", type=float, required=True)
    plan.add_argument("--overlap", type=float, required=True)
    plan.add_argument("--margin", type=float, required=True)
    plan.add_argument("--output", required=True, type=Path)
    plan.add_argument("--out-crs", dest="out_crs", type=int, default=4326, help="EPSG de tiles.geojson (défaut 4326)")
    plan.add_argument("--global-metric", type=Path, default=None,
                      help="SFM_SP_POSITIONS : ajoute image_count à chaque dalle (sans --images)")
    plan.add_argument("--images", type=Path, default=None,
                      help="Dossier d'images : compte les images, positions via --positions, sinon --global-metric, sinon GPS EXIF")
    plan.add_argument("--positions", type=Path, default=None, help="Positions WGS84 externes, avec --images")
    plan.add_argument("--verbose", action="store_true", help="Journal par image : source de position et dalles trouvées")
    plan.add_argument("--protect-existing", action="store_true",
                      help="Refuser un découpage incompatible avec les dalles existantes")

    tiles = sub.add_parser("tiles", help="Afficher les dalles (TSV) pour le driver shell")
    tiles.add_argument("--manifest", required=True, type=Path)

    select = sub.add_parser("select-images", help="Lier les images de chaque dalle")
    select.add_argument("--manifest", required=True, type=Path)
    select.add_argument("--images", required=True, type=Path)
    select.add_argument("--output-dir", required=True, type=Path)
    select.add_argument("--positions", type=Path, default=None, help="Positions WGS84 externes (prioritaires sur EXIF)")
    select.add_argument("--global-metric", type=Path, default=None,
                        help="SFM_SP_POSITIONS global, filtré par dalle si --positions est absent")
    select.add_argument("--verbose", action="store_true", help="Journal par image : source de position et dalles trouvées")

    args = parser.parse_args()
    if args.command == "plan":
        bbox = parse_bbox(args.bbox)
        tiles = plan_tiles(bbox, args.tile_size, args.overlap, args.margin)
        if args.protect_existing:
            protect_existing_grid(args.output, args.epsg, tiles)
        positions_file, global_metric = args.positions, args.global_metric
        if positions_file is not None and read_header_origin(positions_file) is not None:
            global_metric, positions_file = global_metric or positions_file, None
        if args.images is not None or global_metric is not None:
            positions = read_positions(positions_file) if positions_file else None
            if args.images is None and positions is not None:
                raise ValueError("--positions WGS84 nécessite --images (ou passer le fichier SFM_SP_POSITIONS)")
            points = {}
            if args.images is None:
                selection = select_from_metric(None, args.epsg, tiles, global_metric, args.verbose, points)
            else:
                selection = run_selection(args.images, args.epsg, tiles, positions, global_metric, args.verbose, points)
            for tile in tiles:
                tile["image_count"] = len(selection[tile["id"]])
            print("[plan] images par dalle comptées", flush=True)
            if args.positions is not None or args.global_metric is not None:
                positions_path = args.output.parent / "positions.geojson"
                collection = positions_geojson(points, tiles, args.epsg, args.out_crs)
                positions_path.write_text(json.dumps(collection, ensure_ascii=False) + "\n", encoding="utf-8")
                print(f"[plan] positions : {positions_path} ({len(points)} point(s), CRS {args.out_crs})", flush=True)
        write_manifest(args.output, bbox, args.epsg, args.tile_size, args.overlap, args.margin, tiles)
        geojson_path = args.output.parent / "tiles.geojson"
        geojson = tiles_geojson(tiles, args.epsg, args.out_crs)
        geojson_path.write_text(json.dumps(geojson, ensure_ascii=False) + "\n", encoding="utf-8")
        native_path = args.output.parent / "tiles_grid_crs.geojson"
        native_geojson = tiles_geojson(tiles, args.epsg, args.epsg)
        native_path.write_text(json.dumps(native_geojson, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[OK] {len(tiles)} dalle(s) : {args.output} ; emprises : {geojson_path} et {native_path}")
    elif args.command == "tiles":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        for tile in manifest["tiles"]:
            fields = [tile["id"], *tile["core"], *tile["compute"]]
            print("\t".join(str(v) for v in fields))
    else:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        print(f"[select-images] {len(manifest['tiles'])} dalle(s), lecture des positions...", flush=True)
        positions = read_positions(args.positions) if args.positions else None
        points = {}
        selection = run_selection(args.images, manifest["epsg"], manifest["tiles"], positions, args.global_metric, args.verbose, points)
        selection = keep_tiles_with_core_images(selection, points, manifest["tiles"])
        print("[select-images] sélection faite, écriture des liens et positions...", flush=True)
        counts = link_selection(selection, args.output_dir)
        write_tile_metric(selection, manifest["tiles"], manifest["epsg"], args.output_dir,
                          positions, args.global_metric)
        for tile_id, count in counts.items():
            print(f"[OK] {tile_id} : {count} image(s)", flush=True)


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(f"[ERREUR] {error}")
