#!/usr/bin/env python3
"""Télécharger les photos Panoramax prises dans une bbox en coordonnées EPSG."""

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from pyproj import Transformer
from pyproj.exceptions import ProjError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs" / "python"))
from crs import epsg_code  # noqa: E402

from dataset_layout import (
    exif_of, jpeg_size, picture_type_matches, picture_type_of, resolved_picture_type,
)

USER_AGENT = "colmap_to_gs-panoramax/1.0"
SEARCH_LIMIT = 10000
PICTURE_TYPES = ("all", "normal", "360")


class Progress:
    def __init__(self, total):
        self.total = total
        self.current = 0
        self.enabled = sys.stderr.isatty()

    def update(self, counts):
        if not self.enabled:
            return
        self.current += 1
        self.render(counts)

    def render(self, counts):
        width = 28
        if self.total:
            fraction = min(self.current / self.total, 1)
            filled = int(width * fraction)
            bar = f"[{'#' * filled}{'-' * (width - filled)}] {fraction:6.1%}"
            progress = f"{self.current}/{self.total}"
        else:
            bar = f"[{'#' * (self.current % (width + 1)):<{width}}]"
            progress = f"{self.current} sélectionnées"
        message = (
            f"\r{bar} {progress} | "
            f"{counts['downloaded']} téléchargées, "
            f"{counts['reused']} réutilisées, "
            f"{counts['failed']} erreurs"
        )
        print(message, end="", file=sys.stderr, flush=True)

    def finish(self, counts, capped=False):
        if self.enabled and self.current:
            if self.total and not capped:
                self.total = self.current
                self.render(counts)
            print(file=sys.stderr, flush=True)


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        except (OSError, TypeError, ValueError):
            temporary.unlink()
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def request(url, timeout, consume, body=None, method=None):
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError(f"URL HTTP(S) requise : {url}")
    headers = {"User-Agent": USER_AGENT}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    for attempt in range(3):
        try:
            with urlopen(
                Request(url, data=data, headers=headers, method=method), timeout=timeout
            ) as response:
                return consume(response)
        except HTTPError as exc:
            if attempt == 2 or (exc.code != 429 and not 500 <= exc.code < 600):
                raise
            print(f"HTTP {exc.code}, nouvelle tentative : {url}", file=sys.stderr)
        except (URLError, TimeoutError, ConnectionError, HTTPException) as exc:
            if attempt == 2:
                raise
            print(f"Erreur réseau ({exc}), nouvelle tentative : {url}", file=sys.stderr)
        time.sleep(2 ** attempt)


def read_json(url, timeout, body=None, method=None):
    return request(url, timeout, lambda response: json.load(response), body, method)


def download_image(url, destination, timeout):
    def consume(response):
        mime = response.headers.get_content_type()
        if mime not in ("image/jpeg", "application/octet-stream", "binary/octet-stream"):
            raise ValueError(f"Réponse non JPEG ({mime}) : {url}")
        with destination.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        size = destination.stat().st_size
        expected = response.headers.get("Content-Length")
        if size == 0 or (expected is not None and size != int(expected)):
            raise ValueError(f"Photo vide ou tronquée : {url}")
        with destination.open("rb") as stream:
            if stream.read(2) != b"\xff\xd8":
                raise ValueError(f"Signature JPEG invalide : {url}")
        return size

    return request(url, timeout, consume)


def parse_bbox(text):
    try:
        bbox = tuple(float(part) for part in text.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Utiliser xmin,ymin,xmax,ymax dans les unités du système EPSG choisi."
        ) from exc
    if (
        len(bbox) != 4
        or not all(math.isfinite(value) for value in bbox)
        or bbox[0] >= bbox[2]
        or bbox[1] >= bbox[3]
    ):
        raise argparse.ArgumentTypeError("Bbox finie requise avec xmin < xmax et ymin < ymax.")
    return bbox


def parse_crs(text):
    try:
        return epsg_code(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Utiliser un code du type EPSG:2154 ou 2154.") from exc


def parse_positive_int(text):
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Un entier positif est requis.") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("La valeur doit être supérieure ou égale à 1.")
    return value


def parse_filter(text):
    """Parse KEY=V1,V2 : une valeur de la liste suffit (OU) ; plusieurs --filter se cumulent (ET)."""
    key, separator, values = text.partition("=")
    names = [value.strip() for value in values.split(",") if value.strip()]
    if not separator or not key.strip() or not names:
        raise argparse.ArgumentTypeError(f"Filtre attendu KEY=VALEUR[,VALEUR] : {text!r}")
    return key.strip(), names




def item_matches_provider(feature, provider):
    providers = feature.get("properties", {}).get("providers")
    if not isinstance(providers, list):
        return False
    return any(
        isinstance(entry, dict) and str(entry.get("name", "")).casefold() == provider.casefold()
        for entry in providers
    )


def feature_value(feature, key):
    """Valeur d'un filtre : propriété STAC (ex. geovisio:producer), sinon tag EXIF (ex. Exif.Image.Software)."""
    if key == "collection":
        return feature.get("collection")
    properties = feature.get("properties", {})
    if key in properties:
        return properties[key]
    return exif_of(properties).get(key)


def item_matches_filters(feature, filters):
    for key, names in filters:
        value = feature_value(feature, key)
        if value is None or str(value).casefold() not in {name.casefold() for name in names}:
            return False
    return True


def filter_report_rows(feature, provider, filters):
    """(filtre, valeur, conservée) pour chaque filtre provider/--filter, sans tenir compte des autres."""
    rows = []
    if provider is not None:
        names = [
            str(entry.get("name", "")) for entry in (feature.get("properties", {}).get("providers") or [])
            if isinstance(entry, dict)
        ]
        rows.append(("provider", ", ".join(names) or "(absent)", item_matches_provider(feature, provider)))
    for key, names in filters or []:
        value = feature_value(feature, key)
        text = "(absent)" if value is None else str(value)
        rows.append((key, text, value is not None and text.casefold() in {name.casefold() for name in names}))
    return rows


def collection_folder(feature):
    identifier = str(feature.get("collection") or "sans-collection")
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", identifier).strip("._") or "sans-collection"


def place_by_size(located, output):
    """Range chaque collection dans <base>/ si elle n'a qu'une taille, sinon <base>-<WxH>/.

    Retourne True si des fichiers ont été déplacés (le manifest doit alors être réécrit).
    """
    sizes = {}
    for feature, record in located:
        if record.get("status") in ("downloaded", "reused") and "size" in record:
            sizes.setdefault(collection_folder(feature), set()).add(record["size"])
    moved = False
    vacated = set()
    for feature, record in located:
        if record.get("status") not in ("downloaded", "reused") or "size" not in record:
            continue
        base = collection_folder(feature)
        folder = base if len(sizes[base]) == 1 else f"{base}-{record['size']}"
        image_source = output / record["image"]
        metadata_source = output / record["metadata"]
        if image_source.parent.parent.name == folder:
            continue
        target = output / folder
        (target / "images").mkdir(parents=True, exist_ok=True)
        (target / "metadata").mkdir(parents=True, exist_ok=True)
        image_target = target / "images" / image_source.name
        metadata_target = target / "metadata" / metadata_source.name
        image_source.replace(image_target)
        metadata_source.replace(metadata_target)
        vacated.update({image_source.parent, metadata_source.parent, image_source.parent.parent})
        record["image"] = str(image_target.relative_to(output))
        record["metadata"] = str(metadata_target.relative_to(output))
        moved = True
    for folder in sorted(vacated, key=lambda path: len(path.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    return moved


def item_in_bbox(feature, bbox, to_bbox_crs):
    geometry = feature.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("type") != "Point":
        raise ValueError(f"Géométrie Point attendue pour {feature.get('id')}.")
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise ValueError(f"Coordonnées absentes pour {feature.get('id')}.")
    lon, lat = coordinates[:2]
    if (
        isinstance(lon, bool) or isinstance(lat, bool)
        or not isinstance(lon, (int, float)) or not isinstance(lat, (int, float))
        or not math.isfinite(lon) or not math.isfinite(lat)
        or not -180 <= lon <= 180 or not -90 <= lat <= 90
    ):
        raise ValueError(f"Coordonnées WGS84 invalides pour {feature.get('id')}.")
    x, y = to_bbox_crs.transform(lon, lat, errcheck=True)
    return bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]


def scalar_properties(feature):
    """Propriétés STAC aplaties : scalaires telles quelles, structures en JSON."""
    attributes = {}
    for key, value in (feature.get("properties") or {}).items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            attributes[key] = value
        else:
            attributes[key] = json.dumps(value, ensure_ascii=False, sort_keys=True)
    providers = feature.get("properties", {}).get("providers")
    if isinstance(providers, list):
        attributes["providers"] = ", ".join(
            str(entry.get("name")) for entry in providers if isinstance(entry, dict)
        )
    return attributes


def gps_altitude(feature):
    """Altitude EXIF (Exif.GPSInfo.GPSAltitude, fraction « num/den » ou nombre), signée par GPSAltitudeRef."""
    properties = feature.get("properties") or {}
    value = feature_value(feature, "Exif.GPSInfo.GPSAltitude")
    if value is None:
        return None
    try:
        if isinstance(value, str) and "/" in value:
            numerator, denominator = value.split("/", 1)
            altitude = float(numerator) / float(denominator)
        else:
            altitude = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not math.isfinite(altitude):
        return None
    if str(feature_value(feature, "Exif.GPSInfo.GPSAltitudeRef")).strip() == "1":
        altitude = -altitude
    return altitude


def positions_geojson(located, bbox_epsg, to_bbox_crs):
    features = []
    for feature, record in located:
        lon, lat = feature["geometry"]["coordinates"][:2]
        x, y = to_bbox_crs.transform(lon, lat, errcheck=True)
        altitude = gps_altitude(feature)
        coordinates = [x, y] if altitude is None else [x, y, altitude]
        properties = scalar_properties(feature)
        properties["altitude"] = altitude
        properties.update({
            "id": record["id"],
            "collection": record["collection"],
            "status": record.get("status"),
            "error": record.get("error"),
            "image": record["image"],
            "metadata": record["metadata"],
            "source_page": record["source_page"],
            "lon": lon, "lat": lat,
            "x": x, "y": y,
            "crs": f"EPSG:{bbox_epsg}",
        })
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": coordinates},
            "properties": properties,
        })
    return {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": f"urn:ogc:def:crs:EPSG::{bbox_epsg}"}},
        "features": features,
    }


MAX_SPLIT_DEPTH = 8


def split_bbox(bbox):
    xmin, ymin, xmax, ymax = bbox
    xmid, ymid = (xmin + xmax) / 2, (ymin + ymax) / 2
    return [(xmin, ymin, xmid, ymid), (xmid, ymin, xmax, ymid),
            (xmin, ymid, xmid, ymax), (xmid, ymid, xmax, ymax)]


def search_pages(api_url, bbox, datetime, api_limit, timeout):
    """Yield (page_url, page) for one STAC search, following its next links."""
    parameters = {"bbox": ",".join(map(str, bbox)), "limit": api_limit}
    if datetime:
        parameters["datetime"] = datetime
    url = api_url.rstrip("/") + "/search?" + urlencode(parameters)
    body, method = None, "GET"
    seen_pages = set()
    while url:
        page_key = (url, method, json.dumps(body, sort_keys=True))
        if page_key in seen_pages:
            raise ValueError("Boucle détectée dans la pagination Panoramax.")
        seen_pages.add(page_key)
        page = read_json(url, timeout, body, method)
        if not isinstance(page, dict) or not isinstance(page.get("features"), list):
            raise ValueError(f"Réponse STAC FeatureCollection invalide : {url}")
        yield url, page
        next_links = [link for link in page.get("links", []) if link.get("rel") == "next"]
        if len(next_links) > 1:
            raise ValueError("Plusieurs liens next : pagination ambiguë.")
        if next_links:
            link = next_links[0]
            url = urljoin(url, link["href"])
            method = link.get("method", "GET").upper()
            if method not in ("GET", "POST") or link.get("merge"):
                raise ValueError("Pagination STAC non prise en charge (méthode ou merge).")
            body = link.get("body") if method == "POST" else None
        else:
            url = None


def run(args):
    image_max = getattr(args, "image_max", None)
    if image_max is not None and image_max < 1:
        raise ValueError("--image-max doit être supérieur ou égal à 1.")
    bbox_epsg = getattr(args, "bbox_epsg", 2154)
    if isinstance(bbox_epsg, bool) or not isinstance(bbox_epsg, int) or bbox_epsg < 1:
        raise ValueError("Le code EPSG de la bbox doit être un entier positif.")
    to_wgs84 = Transformer.from_crs(bbox_epsg, 4326, always_xy=True)
    to_bbox_crs = Transformer.from_crs(4326, bbox_epsg, always_xy=True)
    xmin, ymin, xmax, ymax = args.bbox
    boundary = []
    for index in range(103):
        x = xmin + (xmax - xmin) * index / 102
        y = ymin + (ymax - ymin) * index / 102
        boundary.extend(((x, ymin), (x, ymax), (xmin, y), (xmax, y)))
    longitudes, latitudes = to_wgs84.transform(
        [point[0] for point in boundary], [point[1] for point in boundary], errcheck=True
    )
    geographic = (min(longitudes), min(latitudes), max(longitudes), max(latitudes))
    if not all(math.isfinite(value) for value in geographic) or geographic[0] >= geographic[2]:
        raise ValueError(
            f"La bbox EPSG:{bbox_epsg} ne produit pas une bbox WGS84 exploitable."
        )
    output = args.output_dir.expanduser().resolve()
    dry_run = bool(getattr(args, "dry_run", False))
    output.mkdir(parents=True, exist_ok=True)
    if not dry_run:
        (output / "pages").mkdir(parents=True, exist_ok=True)
    api_limit = SEARCH_LIMIT
    provider = getattr(args, "provider", None) or None
    filters = getattr(args, "filters", None) or None
    verbose = getattr(args, "verbose", True)
    picture_type = getattr(args, "picture_type", "all") or "all"
    if picture_type not in PICTURE_TYPES:
        raise ValueError("Le type d'image doit être all, normal ou 360.")
    atomic_json(output / "request.json", {
        "bbox_epsg": bbox_epsg, "bbox_crs": f"EPSG:{bbox_epsg}",
        "bbox": args.bbox, "bbox_wgs84": geographic,
        "api_url": args.api_url, "datetime": args.datetime, "quality": args.quality,
        "selection": "photo_capture_point_inside_bbox",
        "image_max": image_max,
        "provider": provider,
        "filters": [{"key": key, "values": names} for key, names in filters] if filters else None,
        "api_limit": api_limit,
        "picture_type": picture_type,
        "dry_run": dry_run,
    })
    counts = {
        "pages": 0, "available": 0, "selected": 0,
        "downloaded": 0, "reused": 0, "failed": 0, "filtered_type": 0,
    }
    progress = Progress(image_max)
    seen_items = set()
    candidates = []
    api_features = 0
    after_filters = 0
    api_types = Counter()
    verbose_counts = Counter()
    capped = False

    def visit(bbox, depth):
        nonlocal api_features, after_filters, capped
        total = 0
        for source_url, page in search_pages(args.api_url, bbox, args.datetime, api_limit, args.timeout):
            counts["pages"] += 1
            total += len(page["features"])
            api_features += len(page["features"])
            if not dry_run:
                atomic_json(output / "pages" / f"page-{counts['pages']:06d}.json", page)
            for feature in page["features"]:
                if not isinstance(feature, dict) or not feature.get("id"):
                    raise ValueError("Photo STAC sans identifiant.")
                key = str(feature.get("collection", "")) + "/" + str(feature["id"])
                if key in seen_items:
                    continue
                seen_items.add(key)
                if verbose:
                    for label, value, kept in filter_report_rows(feature, provider, filters):
                        verbose_counts[(label, value, kept)] += 1
                api_types[str(picture_type_of(feature))] += 1
                if provider is not None and not item_matches_provider(feature, provider):
                    continue
                if filters is not None and not item_matches_filters(feature, filters):
                    continue
                kind = picture_type_of(feature)
                if kind is not None and not picture_type_matches(kind, picture_type):
                    continue
                after_filters += 1
                if item_in_bbox(feature, args.bbox, to_bbox_crs):
                    candidates.append((feature, source_url, key))
        # The API caps each search at api_limit results: split the area to reach the rest.
        if total >= api_limit:
            if depth >= MAX_SPLIT_DEPTH:
                capped = True
                return
            for quadrant in split_bbox(bbox):
                visit(quadrant, depth + 1)

    visit(geographic, 0)

    if verbose and verbose_counts:
        print("Filtres (verbose) :")
        for label, value, kept in sorted(verbose_counts, key=lambda row: (row[0], row[1], not row[2])):
            status = "conservé" if kept else "filtré"
            print(f"  {label} {value} : {verbose_counts[(label, value, kept)]} {status}")

    counts["available"] = len(candidates)
    total_is_exact = not capped
    counts["available_is_exact"] = total_is_exact
    # Candidates without a type in the collection are checked on the image itself, so
    # the --image-max limit is applied to photos kept after that check.
    selected = candidates
    progress = Progress(min(len(candidates), image_max) if image_max is not None else len(candidates))
    print(
        f"Photos renvoyées par l'API : {api_features} (types : {dict(api_types)}) ; "
        f"après filtres type/provider : {after_filters}"
    )
    print(
        f"Photos dans la bbox EPSG:{bbox_epsg} : "
        f"{counts['available']}{'' if total_is_exact else '+'}"
    )
    if not total_is_exact:
        print(
            f"AVERTISSEMENT : l'API a atteint la limite de recherche "
            f"{api_limit}; le total réel peut être supérieur.",
            file=sys.stderr,
        )

    located = []
    manifest_path = output / "manifest.jsonl"
    known = {path.stem: path for path in output.glob("*/metadata/*.json")}
    with (contextlib.nullcontext() if dry_run else manifest_path.open("w", encoding="utf-8")) as manifest:
        for feature, source_url, key in selected:
            if image_max is not None and len(located) >= image_max:
                break
            counts["selected"] += 1
            name = hashlib.sha256(key.encode("utf-8")).hexdigest()
            metadata = known.get(name) or output / collection_folder(feature) / "metadata" / f"{name}.json"
            image = metadata.parent.parent / "images" / f"{name}.jpg"
            record = {
                "id": feature["id"], "collection": feature.get("collection"),
                "image": str(image.relative_to(output)),
                "metadata": str(metadata.relative_to(output)),
                "source_page": source_url,
            }
            located.append((feature, record))
            if dry_run:
                record["status"] = "planned"
                continue
            temporary = None
            try:
                asset = feature.get("assets", {}).get(args.quality)
                if not isinstance(asset, dict) or not asset.get("href"):
                    raise ValueError(f"Asset {args.quality} absent pour {feature['id']}.")
                asset_url = urljoin(source_url, asset["href"])
                previous = {}
                if metadata.is_file():
                    previous = json.loads(metadata.read_text(encoding="utf-8")).get("download", {})
                if (
                    image.is_file() and image.stat().st_size > 0
                    and previous.get("url") == asset_url
                    and previous.get("bytes") == image.stat().st_size
                ):
                    size = image.stat().st_size
                    record["status"] = "reused"
                else:
                    image.parent.mkdir(parents=True, exist_ok=True)
                    metadata.parent.mkdir(parents=True, exist_ok=True)
                    fd, temporary_name = tempfile.mkstemp(dir=image.parent, suffix=".part")
                    os.close(fd)
                    temporary = Path(temporary_name)
                    size = download_image(asset_url, temporary, args.timeout)
                    os.replace(temporary, image)
                    record["status"] = "downloaded"
                record["size"] = "x".join(str(value) for value in jpeg_size(image))
                if not picture_type_matches(resolved_picture_type(feature, image), picture_type):
                    image.unlink(missing_ok=True)
                    located.pop()
                    counts["selected"] -= 1
                    counts["filtered_type"] += 1
                    continue
                atomic_json(metadata, {
                    "feature": feature, "source_page": source_url,
                    "download": {"url": asset_url, "quality": args.quality, "bytes": size},
                })
                counts[record["status"]] += 1
            except (OSError, ValueError, HTTPException) as exc:
                counts["failed"] += 1
                record.update(status="failed", error=str(exc))
                print(
                    f"[AVERTISSEMENT] Photo {feature['id']} ignorée : {exc}",
                    file=sys.stderr,
                )
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            progress.update(counts)
            manifest.write(json.dumps(record, ensure_ascii=False) + "\n")
            manifest.flush()
    progress.finish(counts)
    if counts["filtered_type"]:
        print(f"Filtre type (XMP de l'image) : {counts['filtered_type']} photo(s) écartée(s) ({picture_type})")
    if image_max is not None:
        print(f"Limite appliquée : {len(located)} photo(s) sur {counts['available']} disponibles")
    if not dry_run and place_by_size(located, output):
        with manifest_path.open("w", encoding="utf-8") as manifest:
            for _, record in located:
                manifest.write(json.dumps(record, ensure_ascii=False) + "\n")
    if getattr(args, "geojson", True):
        atomic_json(
            output / "positions.geojson",
            positions_geojson(located, bbox_epsg, to_bbox_crs),
        )
    atomic_json(output / "summary.json", counts)
    print(f"Résultats : {output}", flush=True)
    usable = counts["downloaded"] + counts["reused"]
    if counts["failed"]:
        print(
            f"[AVERTISSEMENT] {counts['failed']} photo(s) ignorée(s) ; "
            f"{usable} utilisable(s). Détails : {output / 'manifest.jsonl'}",
            file=sys.stderr,
        )
    if not dry_run and not usable:
        print(
            f"[ERREUR] Aucune photo utilisable après la recherche et le téléchargement "
            f"({counts['selected']} sélectionnée(s), {counts['failed']} en échec). "
            f"Vérifier la bbox, les accès réseau et {output / 'manifest.jsonl'}.",
            file=sys.stderr,
        )
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bbox", required=True, type=parse_bbox,
        help="xmin,ymin,xmax,ymax dans les unités de --crs",
    )
    parser.add_argument(
        "--crs", dest="bbox_epsg", type=parse_crs, default=2154, metavar="EPSG:CODE",
        help="Système de coordonnées de --bbox, ex. EPSG:2154 (défaut : Lambert-93)",
    )
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--api-url", default="https://explore.panoramax.fr/api", help="Racine API STAC, sans /search")
    parser.add_argument("--datetime", help="Date ou intervalle STAC ISO 8601 (début/fin)")
    parser.add_argument("--quality", choices=("hd", "sd", "thumb"), default="hd")
    parser.add_argument(
        "--image-max",
        type=parse_positive_int,
        help="Nombre maximum de photos à sélectionner et télécharger (toutes pages confondues)",
    )
    parser.add_argument(
        "--provider",
        help="Nom exact du provider STAC (properties.providers[].name), insensible à la casse",
    )
    parser.add_argument(
        "--filter", dest="filters", action="append", type=parse_filter, metavar="KEY=VALEURS",
        help=(
            "Filtre répétable sur une propriété STAC (ex. geovisio:producer) ou un tag EXIF "
            "(ex. Exif.Image.Software), valeurs séparées par des virgules, insensible à la casse. "
            "Exemple : --filter geovisio:producer=immergis,overflorian --filter Exif.Image.Software=H19.03.02.02.00"
        ),
    )
    parser.add_argument(
        "--picture-type", choices=PICTURE_TYPES, default="all",
        help=(
            "all, normal (non 360) ou 360 (equirectangular). Le type vient de la collection ; "
            "s'il n'y est pas, il est lu dans le XMP GPano de l'image téléchargée (défaut : all)"
        ),
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Chercher et sélectionner seulement : écrit request.json, summary.json et positions.geojson",
    )
    parser.add_argument(
        "--geojson", action=argparse.BooleanOptionalAction, default=True,
        help="Écrire positions.geojson (sommets des photos dans --crs, attributs STAC) (défaut : oui)",
    )
    parser.add_argument(
        "--verbose", action=argparse.BooleanOptionalAction, default=True,
        help="Lister, par filtre et par valeur, les photos conservées ou filtrées (défaut : oui ; --no-verbose pour couper)",
    )
    parser.add_argument("--timeout", type=float, default=120, help="Délai réseau en secondes")
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout doit être fini et positif.")
    try:
        return run(args)
    except (OSError, ValueError, HTTPException, ProjError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
