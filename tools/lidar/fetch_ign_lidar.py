
#!/usr/bin/env python3
"""Extract IGN LiDAR HD COPC points using the Geoplateforme WFS tile index."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs" / "python"))
from crs import normalize_crs  # noqa: E402
from common import load_lidar, write_report
from pdal_runtime import pdal_command

WFS = "https://data.geopf.fr/wfs"
LAYER = "IGNF_LIDAR-HD_METADONNEE:metadata"
CRS = "EPSG:2154"


def file_signature(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"size": path.stat().st_size, "sha256": digest.hexdigest()}


def validate_cached_lidar(path, bbox):
    manifest_path = path.with_suffix(path.suffix + ".json")
    if not path.is_file() or not manifest_path.is_file():
        raise ValueError(f"LAZ ou manifeste manquant : {path}")

    report = json.loads(manifest_path.read_text())
    if report.get("crs") != CRS:
        raise ValueError("CRS du LAZ partagé incompatible")

    stored = np.asarray(report.get("bbox"), dtype=float)
    if (
        stored.shape != (4,)
        or not np.isfinite(stored).all()
        or np.any(stored[:2] >= stored[2:])
        or np.any(bbox[:2] < stored[:2])
        or np.any(bbox[2:] > stored[2:])
    ):
        raise ValueError(
            "Le LAZ partagé ne couvre pas l'emprise demandée ; "
            "choisir une nouvelle extraction plus large"
        )

    if report.get("file_signature") != file_signature(path):
        raise ValueError("Signature taille/SHA256 du LAZ partagé invalide")

    return report


def bbox_values(value):
    bbox = np.array([float(v) for v in value.split(",")])
    if (
        bbox.shape != (4,)
        or not np.isfinite(bbox).all()
        or bbox[0] >= bbox[2]
        or bbox[1] >= bbox[3]
    ):
        raise ValueError(
            "Emprise attendue : xmin,ymin,xmax,ymax finis avec min < max"
        )
    return bbox


def copc_url(value):
    if not isinstance(value, str):
        raise ValueError("Métadonnée WFS sans url_npl")

    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or parts.hostname != "data.geopf.fr"
        or parts.username
        or parts.password
        or not parts.path.lower().endswith(".copc.laz")
    ):
        raise ValueError(f"URL COPC IGN non prise en charge : {value}")

    if parts.path.startswith("/telechargement/"):
        parts = parts._replace(path="/chunk" + parts.path)

    return urlunsplit(parts)


def get_json(url):
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "colmap-to-gs-lidar",
        },
    )

    last_error = None
    for attempt in range(3):
        try:
            with urlopen(request, timeout=120) as response:
                return json.load(response)
        except Exception as error:
            last_error = error
            if attempt < 2:
                delay = 2 ** attempt
                print(
                    f"[lidar] Erreur WFS : {error}. "
                    f"Nouvelle tentative dans {delay}s.",
                    flush=True,
                )
                time.sleep(delay)

    raise RuntimeError(f"Échec de la requête WFS : {last_error}") from last_error


def discover_tiles(bbox, *, page_size=100, max_tiles=100, fetch=get_json):
    """Paginate WFS explicitly; reject incomplete/repeated pages."""
    if page_size < 1 or max_tiles < 1:
        raise ValueError("Limites de pagination et de tuiles attendues >= 1")

    urls, seen_ids, start = [], set(), 0

    while True:
        query = urlencode({
            "SERVICE": "WFS",
            "VERSION": "2.0.0",
            "REQUEST": "GetFeature",
            "TYPENAMES": LAYER,
            "OUTPUTFORMAT": "application/json",
            "SRSNAME": CRS,
            "BBOX": ",".join(str(v) for v in bbox) + "," + CRS,
            "COUNT": page_size,
            "STARTINDEX": start,
            "SORTBY": "coordonnees_nw",
        })

        page = fetch(WFS + "?" + query)

        if not isinstance(page, dict) or page.get("type") != "FeatureCollection":
            raise ValueError("Réponse WFS invalide : FeatureCollection attendue")

        features = page.get("features")
        if not isinstance(features, list):
            raise ValueError("Réponse WFS sans liste de features")

        if not features:
            matched = page.get("numberMatched")
            if matched not in (None, "unknown") and start < int(matched):
                raise ValueError("Pagination WFS incomplète")
            break

        for feature in features:
            if (
                not isinstance(feature, dict)
                or not isinstance(feature.get("properties"), dict)
            ):
                raise ValueError("Feature WFS invalide")

            url = copc_url(feature["properties"].get("url_npl"))
            identity = feature.get("id") or url

            if identity in seen_ids:
                raise ValueError("WFS a répété une feature : pagination non fiable")

            seen_ids.add(identity)

            if url not in urls:
                urls.append(url)

            if len(seen_ids) > max_tiles:
                raise ValueError(
                    "Trop de tuiles WFS : réduire l'emprise "
                    "ou augmenter --max-tiles"
                )

        start += len(features)
        matched = page.get("numberMatched")

        if matched not in (None, "unknown") and start >= int(matched):
            break

    if not urls:
        raise ValueError("Aucune tuile LiDAR HD disponible dans cette emprise")

    return urls


def copc_tile_pipeline(url, bbox, output, *, copc_requests=1):
    """Read exactly one remote COPC tile and write a local LAZ."""
    xmin, ymin, xmax, ymax = bbox
    bounds = f"([{xmin},{xmax}],[{ymin},{ymax}])"

    return {
        "pipeline": [
            {
                "type": "readers.copc",
                "filename": url,
                "bounds": bounds,
                "requests": copc_requests,
                "tag": "copc",
            },
            {
                "type": "writers.las",
                "filename": str(output),
                "compression": "laszip",
                "forward": "all",
                "a_srs": CRS,
            },
        ]
    }


def pdal_pipeline(tile_files, bbox, output):
    """Merge local LAZ files after all remote COPC reads have completed."""
    xmin, ymin, xmax, ymax = bbox
    bounds = f"([{xmin},{xmax}],[{ymin},{ymax}])"

    stages = [
        {
            "type": "readers.las",
            "filename": str(path),
            "tag": f"tile_{i}",
        }
        for i, path in enumerate(tile_files)
    ]

    stages.extend([
        {
            "type": "filters.merge",
            "inputs": [f"tile_{i}" for i in range(len(tile_files))],
        },
        {
            "type": "filters.crop",
            "bounds": bounds,
        },
        {
            "type": "writers.las",
            "filename": str(output),
            "compression": "laszip",
            "forward": "all",
            "a_srs": CRS,
        },
    ])

    return {"pipeline": stages}


def run_pdal(
    command,
    pipeline_path,
    *,
    timeout=240,
    retries=3,
    retry_delay=10,
    curl_timeout=120,
    verbose=False,
):
    """Run a PDAL pipeline with timeout and bounded retries."""
    env = os.environ.copy()
    env["CURL_TIMEOUT"] = str(curl_timeout)

    cmd = [*command, "pipeline", str(pipeline_path)]

    if verbose:
        print(f"[lidar] Commande : {' '.join(cmd)}", flush=True)
        print(f"[lidar] Timeout : {timeout}s", flush=True)
        print(f"[lidar] CURL_TIMEOUT : {curl_timeout}s", flush=True)

    for attempt in range(retries + 1):
        try:
            subprocess.run(
                cmd,
                check=True,
                timeout=timeout,
                env=env,
            )
            return

        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as error:
            if attempt >= retries:
                raise RuntimeError(
                    f"Échec PDAL après {attempt + 1} tentative(s) : {error}"
                ) from error

            delay = retry_delay * (2 ** attempt)
            print(
                f"[lidar] Échec PDAL ({error}). "
                f"Tentative {attempt + 2}/{retries + 1} "
                f"dans {delay}s.",
                flush=True,
            )
            time.sleep(delay)


def fetch_lidar(
    bbox,
    output,
    *,
    pdal="pdal",
    max_tiles=100,
    copc_requests=1,
    timeout=3600,
    retries=3,
    retry_delay=10,
    curl_timeout=120,
    verbose=False,
):
    if copc_requests < 1:
        raise ValueError("--copc-requests doit être >= 1")
    if timeout <= 0 or curl_timeout <= 0:
        raise ValueError("Les timeouts doivent être strictement positifs")
    if retries < 0 or retry_delay < 0:
        raise ValueError("Les paramètres de retry doivent être >= 0")

    command = pdal_command(pdal)

    manifest = output.with_suffix(output.suffix + ".json")
    pipeline_path = output.with_suffix(output.suffix + ".pipeline.json")
    work_dir = output.with_name(output.stem + ".work")

    for path in (output, manifest, pipeline_path, work_dir):
        if path.exists():
            raise ValueError(f"Sortie déjà présente : {path}")

    urls = discover_tiles(bbox, max_tiles=max_tiles)

    output.parent.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir()

    print(
        f"[lidar] {len(urls)} tuile(s) COPC à extraire.",
        flush=True,
    )
    print(
        f"[lidar] Lecture séquentielle : requests={copc_requests}.",
        flush=True,
    )

    tile_files = []

    # Enregistrement des paramètres avant de démarrer.
    write_report(
        pipeline_path,
        {
            "strategy": "sequential_copc_download_then_local_merge",
            "crs": CRS,
            "bbox": bbox.tolist(),
            "copc_requests": copc_requests,
            "timeout": timeout,
            "curl_timeout": curl_timeout,
            "retries": retries,
            "copc_urls": urls,
        },
    )

    # Phase 1 : lecture distante strictement séquentielle.
    for i, url in enumerate(urls):
        tile_output = work_dir / f"tile_{i:04d}.partial.laz"
        tile_pipeline_path = work_dir / f"tile_{i:04d}.pipeline.json"

        print(
            f"[lidar] Tuile {i + 1}/{len(urls)} : extraction COPC.",
            flush=True,
        )

        write_report(
            tile_pipeline_path,
            copc_tile_pipeline(
                url,
                bbox,
                tile_output,
                copc_requests=copc_requests,
            ),
        )

        # Ne jamais réutiliser un résultat partiel d'une tentative précédente.
        tile_output.unlink(missing_ok=True)

        run_pdal(
            command,
            tile_pipeline_path,
            timeout=timeout,
            retries=retries,
            retry_delay=retry_delay,
            curl_timeout=curl_timeout,
            verbose=verbose,
        )

        if not tile_output.is_file() or tile_output.stat().st_size == 0:
            raise RuntimeError(
                f"PDAL n'a pas produit de LAZ valide pour la tuile {i}"
            )

        tile_files.append(tile_output)

        print(
            f"[lidar] Tuile {i + 1}/{len(urls)} terminée "
            f"({tile_output.stat().st_size / 1024 / 1024:.1f} Mo).",
            flush=True,
        )

    # Phase 2 : fusion locale, sans requête réseau.
    print("[lidar] Fusion des tuiles locales.", flush=True)

    partial = work_dir / "merged.partial.laz"
    merge_pipeline_path = work_dir / "merge.pipeline.json"

    write_report(
        merge_pipeline_path,
        pdal_pipeline(tile_files, bbox, partial),
    )

    run_pdal(
        command,
        merge_pipeline_path,
        timeout=timeout,
        retries=0,
        curl_timeout=curl_timeout,
        verbose=verbose,
    )

    if not partial.is_file() or partial.stat().st_size == 0:
        raise ValueError("PDAL n'a pas produit le LAZ fusionné")

    # Phase 3 : validation avant publication.
    print("[lidar] Validation du nuage de points.", flush=True)

    points = load_lidar(partial, np.array([bbox[0], bbox[1], 0.]))

    if len(points) == 0:
        raise ValueError("L'extraction ne contient aucun point")

    global_xy = points[:, :2] + bbox[:2]

    if (
        np.any(global_xy < bbox[:2] - 0.01)
        or np.any(global_xy > bbox[2:] + 0.01)
    ):
        raise ValueError("LAZ hors emprise : extraction PDAL invalide")

    # Publication atomique du résultat validé.
    partial.rename(output)

    report = {
        "wfs": WFS,
        "layer": LAYER,
        "crs": CRS,
        "bbox": bbox.tolist(),
        "copc_urls": urls,
        "points": len(points),
        "classes_preserved": True,
        "copc_requests": copc_requests,
        "strategy": "sequential_copc_download_then_local_merge",
        "file_signature": file_signature(output),
    }

    write_report(manifest, report)

    # Les intermédiaires ne sont supprimés qu'après validation complète.
    shutil.rmtree(work_dir)

    print(
        f"[lidar] Extraction terminée : {len(points):,} points.",
        flush=True,
    )

    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--bbox",
        required=True,
        help="xmin,ymin,xmax,ymax en Lambert-93",
    )
    parser.add_argument(
        "--crs",
        required=True,
        type=normalize_crs,
        choices=[CRS],
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pdal", default="pdal")
    parser.add_argument("--max-tiles", type=int, default=100)

    parser.add_argument(
        "--copc-requests",
        type=int,
        default=1,
        help="Threads de travail par lecteur COPC (défaut : 1)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=3600,
        help="Timeout de chaque exécution PDAL en secondes (défaut : 3600)",
    )
    parser.add_argument(
        "--curl-timeout",
        type=int,
        default=120,
        help="Timeout des requêtes curl PDAL en secondes (défaut : 120)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=3,
        help="Nombre de nouvelles tentatives par tuile (défaut : 3)",
    )
    parser.add_argument(
        "--retry-delay",
        type=int,
        default=10,
        help="Délai initial entre les tentatives, en secondes (défaut : 10)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Afficher les commandes et paramètres PDAL",
    )

    args = parser.parse_args()

    try:
        if args.output.suffix.lower() != ".laz":
            raise ValueError("Sortie .laz requise")

        if args.max_tiles < 1:
            raise ValueError("--max-tiles doit être >= 1")

        fetch_lidar(
            bbox_values(args.bbox),
            args.output,
            pdal=args.pdal,
            max_tiles=args.max_tiles,
            copc_requests=args.copc_requests,
            timeout=args.timeout,
            curl_timeout=args.curl_timeout,
            retries=args.retries,
            retry_delay=args.retry_delay,
            verbose=args.verbose,
        )

    except (
        OSError,
        ValueError,
        ImportError,
        RuntimeError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ) as error:
        parser.exit(
            1,
            f"[ERREUR] Récupération LiDAR IGN : {error}\n",
        )


if __name__ == "__main__":
    main()
