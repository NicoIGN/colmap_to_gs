#!/usr/bin/env python3
"""Select local images without flattening names; guard workspace reuse."""

import argparse
import hashlib
from itertools import islice
import json
import math
import os
from pathlib import Path
import shutil
import sys

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "masks"))
from masks import RESOURCE_ENV, policies, without_resources
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs" / "python"))
from crs import epsg_code, normalize_crs  # noqa: E402


EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}
GPS_IFD = 0x8825


def filter_bbox(images, bbox, epsg, margin, metric_path):
    from pyproj import CRS, Transformer

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vector"))
    from positions_to_geojson import enu_to_geodetic, read_header_crs, read_header_origin, to_local_enu

    bounds = [float(value) for value in bbox.split(",")]
    margin = float(margin)
    if (len(bounds) != 4 or not all(math.isfinite(value) for value in bounds)
            or bounds[0] >= bounds[2] or bounds[1] >= bounds[3]
            or not math.isfinite(margin) or margin < 0):
        raise ValueError("BBOX ou BBOX_MARGIN invalide")
    crs = CRS.from_user_input(f"EPSG:{epsg}")
    transformer = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    rows = {}
    origin = None
    if metric_path:
        origin = read_header_origin(Path(metric_path))
        if origin is None or not all(math.isfinite(value) for value in origin):
            raise ValueError(f"Origine ENU invalide ou absente : {metric_path}")
        for number, line in enumerate(Path(metric_path).read_text(encoding="utf-8").splitlines(), 1):
            fields = line.split()
            if not fields or fields[0].startswith("#"):
                continue
            if len(fields) != 4 or fields[0] in rows:
                raise ValueError(f"Position métrique invalide ou dupliquée : {metric_path}:{number}")
            coordinates = tuple(float(value) for value in fields[1:])
            if not all(math.isfinite(value) for value in coordinates):
                raise ValueError(f"Position métrique non finie : {metric_path}:{number}")
            rows[fields[0]] = coordinates
        crs = read_header_crs(Path(metric_path))
        rows = {name: to_local_enu(xyz, crs, origin) for name, xyz in rows.items()}
    selected = []
    skipped = 0
    for image in images:
        relative, resolved = image[:2]
        if metric_path:
            coordinates = rows.get(relative)
            if coordinates is None:
                skipped += 1
                continue
            latitude, longitude, _ = enu_to_geodetic(*coordinates, origin)
        else:
            try:
                with Image.open(resolved) as data:
                    gps = data.getexif().get_ifd(GPS_IFD)
                latitude = _gps_coordinate(gps, 1, 2, "N", "S", 90)
                longitude = _gps_coordinate(gps, 3, 4, "E", "W", 180)
            except (OSError, ValueError):
                latitude = longitude = None
            if latitude is None or longitude is None:
                skipped += 1
                continue
        x, y = transformer.transform(longitude, latitude, errcheck=True)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError(f"Projection impossible pour {relative}")
        if (bounds[0] - margin <= x <= bounds[2] + margin
                and bounds[1] - margin <= y <= bounds[3] + margin):
            selected.append(image)
    if skipped:
        print(f"[AVERTISSEMENT] {skipped} image(s) sans position utilisable ignorée(s).", file=sys.stderr)
    if not selected:
        raise ValueError("Aucune image géolocalisée dans BBOX et sa marge.")
    print(f"[BBOX] {len(selected)}/{len(images)} images sélectionnées.", flush=True)
    return selected


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _gps_coordinate(gps, ref_tag, value_tag, positive_ref, negative_ref, limit):
    reference = gps.get(ref_tag)
    if isinstance(reference, bytes):
        reference = reference.decode("ascii", errors="ignore")
    if reference not in (positive_ref, negative_ref):
        return None
    values = gps.get(value_tag)
    if not isinstance(values, (tuple, list)) or len(values) != 3:
        return None
    try:
        degrees, minutes, seconds = (float(value) for value in values)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if (not all(math.isfinite(value) for value in (degrees, minutes, seconds))
            or degrees < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60
            or degrees > limit or (degrees == limit and (minutes or seconds))):
        return None
    coordinate = degrees + minutes / 60 + seconds / 3600
    return -coordinate if reference == negative_ref else coordinate


def gps_exif_metadata(images, gpx_configured):
    if gpx_configured:
        return {"status": "superseded_by_gpx"}

    coordinates = []
    altitude_images = 0
    unreadable_images = 0
    for relative, resolved, _, _ in images:
        try:
            with Image.open(resolved) as image:
                gps = image.getexif().get_ifd(GPS_IFD)
        except (OSError, ValueError):
            unreadable_images += 1
            continue
        latitude = _gps_coordinate(gps, 1, 2, "N", "S", 90)
        longitude = _gps_coordinate(gps, 3, 4, "E", "W", 180)
        if latitude is None or longitude is None:
            continue
        altitude = None
        try:
            altitude_value = float(gps[6])
            if math.isfinite(altitude_value):
                altitude_ref = gps.get(5, 0)
                if isinstance(altitude_ref, bytes):
                    altitude_ref = int.from_bytes(altitude_ref, "big")
                altitude = -altitude_value if altitude_ref == 1 else altitude_value
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            pass
        if altitude is not None:
            altitude_images += 1
        coordinates.append([
            relative, format(latitude, ".12g"), format(longitude, ".12g"),
            None if altitude is None else format(altitude, ".12g"),
        ])

    tagged_images = len(coordinates)
    metric_gps = "none"
    if tagged_images >= 2:
        metric_gps = "full" if altitude_images == tagged_images else "horizontal"
    digest = hashlib.sha256(
        json.dumps(coordinates, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "status": "available" if tagged_images >= 2 else "insufficient",
        "geotagged_images": tagged_images,
        "altitude_images": altitude_images,
        "metric_gps": metric_gps,
        "coordinates_sha256": digest,
        "unreadable_images": unreadable_images,
    }


def record_differences(previous, current, path=""):
    """Yield bounded, field-level diagnostics without changing reuse decisions."""
    if (path.endswith("_external_mask_stamps")
            and isinstance(previous, list) and isinstance(current, list)
            and all(isinstance(mask, list) and len(mask) == 4
                    and isinstance(mask[0], str) for mask in previous + current)):
        fields = ("size", "mtime_ns", "sha256")
        previous = {mask[0]: dict(zip(fields, mask[1:])) for mask in previous}
        current = {mask[0]: dict(zip(fields, mask[1:])) for mask in current}
    if (path == "images" and isinstance(previous, list) and isinstance(current, list)
            and all(isinstance(image, list) and len(image) in (3, 4)
                    and isinstance(image[0], str) for image in previous + current)):
        fields = ("size", "sha256")
        previous = [[image[0], *image[-2:]] for image in previous]
        current = [[image[0], *image[-2:]] for image in current]
        previous = {image[0]: dict(zip(fields, image[1:])) for image in previous}
        current = {image[0]: dict(zip(fields, image[1:])) for image in current}
    if isinstance(previous, dict) and isinstance(current, dict):
        for key in sorted(previous.keys() | current.keys()):
            name = f"{path}.{key}" if path else key
            if key not in previous:
                yield f"{name} : ajouté dans la signature actuelle"
            elif key not in current:
                yield f"{name} : absent de la signature actuelle"
            else:
                yield from record_differences(previous[key], current[key], name)
    elif previous != current:
        old = repr(previous)
        new = repr(current)
        yield f"{path} : enregistré={old[:200]} ; actuel={new[:200]}"


def _comparable_setting(key, value):
    """Drop mtime_ns from external masks: the sha256 already identifies the content."""
    if key.endswith("_external_mask_stamps") and isinstance(value, list):
        return [[mask[0], mask[1], mask[3]] if isinstance(mask, list) and len(mask) == 4
                else mask for mask in value]
    return value


PATH_SETTINGS = frozenset({"SFM_IMAGES_DIR", "SFM_SP_POSITIONS"})


def _portable_value(value):
    """Strip absolute paths: files are identified by relative name, size and sha256."""
    if isinstance(value, dict):
        has_hash = "path" in value and "sha256" in value
        return {key: (Path(item).name if key == "model" and isinstance(item, str)
                      else _portable_value(item))
                for key, item in value.items() if not (has_hash and key == "path")}
    return value


def portable_record(record):
    """Signature without machine-specific paths, so a workspace can move between machines."""
    portable = {key: value for key, value in record.items() if key != "source"}
    if isinstance(record.get("images"), list):
        portable["images"] = [[image[0], *image[-2:]] if isinstance(image, list) and len(image) == 4
                              else image for image in record["images"]]
    settings = {}
    for name, value in record.get("settings", {}).items():
        if name in PATH_SETTINGS:
            continue
        if name.endswith("_MODEL") and isinstance(value, str):
            value = Path(value).name
        elif name.endswith("_model_stamp") and isinstance(value, list):
            value = [[Path(item[0]).name, item[1]] if isinstance(item, list) and len(item) == 3 else item
                     for item in value]
        settings[name] = _portable_value(value)
    if "settings" in record:
        portable["settings"] = settings
    return portable


# Each rule maps a setting prefix to the stage that consumes it and, when given,
# to the COLMAP_METHOD values for which it matters. Unmatched settings are SfM.
SETTING_RULES = (
    ("SFM_MASKS", "masks_sfm", None),
    ("TRAIN_MASKS", "masks_train", None),
    ("SFM_FILTER_", "filter", None),
    ("SFM_DENSITY_", "filter", None),
    ("SFM_SP_", "sfm_backend", frozenset({"spirula"})),
    ("SFM_NS_", "sfm_backend", frozenset({"nerfstudio"})),
    ("SFM_COLMAP_", "sfm_backend", frozenset({"colmap", "hloc", "orientations", "nerfstudio"})),
    ("SFM_EQUIRECTANGULAR_", "sfm_backend", frozenset({"hloc"})),
)
PHASE_STAGES = {
    "prepare": None,
    "mask-setup": frozenset({"masks_sfm", "masks_train"}),
    "train": frozenset({"masks_train", "masks_sfm", "filter", "sfm"}),
    "merge": frozenset({"filter", "sfm"}),
    "georef": frozenset({"filter", "sfm"}),
}


def _setting_active(name, method, stages):
    for prefix, stage, methods in SETTING_RULES:
        if name.startswith(prefix):
            break
    else:
        stage, methods = "sfm", None
    return ((methods is None or method in methods)
            and (stages is None or stage in stages))


def _field_active(name, stages):
    if name == "colmap_policy":
        return stages is None or "sfm" in stages
    return True


def scoped_record(record, method, stages):
    """Keep only the signature parts that affect this phase and active backend."""
    scoped = {key: value for key, value in record.items()
              if key not in ("settings", "training") and _field_active(key, stages)}
    settings = {}
    for name, value in record.get("settings", {}).items():
        if name == "mask_policies":
            settings[name] = {policy: item for policy, item in value.items()
                              if _setting_active(policy, method, stages)}
        elif _setting_active(name, method, stages):
            settings[name] = value
    scoped["settings"] = settings
    return scoped


def compatible_record(previous, current, method, stages):
    if not isinstance(previous.get("settings"), dict):
        return False
    old = portable_record(scoped_record(previous, method, stages))
    new = portable_record(scoped_record(current, method, stages))
    if any(old.get(key) != new.get(key)
           for key in ("images", "georeference", "gps_exif", "colmap_policy", "bbox_selection")):
        return False
    return all(
        name in new["settings"]
        and _comparable_setting(name, new["settings"][name]) == _comparable_setting(name, value)
        for name, value in old["settings"].items()
        if not name.startswith("SPLIT_")
    )


def merge_out_of_scope(previous, current, method, stages):
    """Keep recorded values for signature parts this phase does not check."""
    merged = dict(current)
    if not _field_active("colmap_policy", stages):
        if "colmap_policy" in previous:
            merged["colmap_policy"] = previous["colmap_policy"]
        else:
            merged.pop("colmap_policy", None)
    old_settings = previous.get("settings", {})
    settings = {name: value for name, value in current["settings"].items()
                if name != "mask_policies" and _setting_active(name, method, stages)}
    for name, value in old_settings.items():
        if name != "mask_policies" and not _setting_active(name, method, stages):
            settings[name] = value
    old_policies = old_settings.get("mask_policies", {})
    policies_now = current["settings"].get("mask_policies", {})
    merged_policies = {policy: value for policy, value in policies_now.items()
                       if _setting_active(policy, method, stages)}
    merged_policies.update({policy: value for policy, value in old_policies.items()
                            if not _setting_active(policy, method, stages)})
    settings["mask_policies"] = merged_policies
    merged["settings"] = settings
    return merged


def prepare(check=False, phase="prepare"):
    source = Path(os.environ["SFM_IMAGES_DIR"]).resolve()
    output = Path(os.environ["OUTPUT_DIR"]).resolve()
    recursive = os.environ["SFM_IMAGES_RECURSIVE"] == "true"
    project = (os.environ.get("COLMAP_METHOD", "spirula") == "hloc"
               and os.environ.get("HLOC_CAMERA_MODEL", "OPENCV") == "EQUIRECTANGULAR")
    selected_dir = output / ("panoramas" if project else "images")
    print(f"[images] Inventaire des fichiers dans {source}...", flush=True)
    images = []
    for folder, dirs, files in os.walk(source, followlinks=False):
        dirs.sort()
        if not recursive:
            dirs[:] = []
        for name in sorted(files):
            path = Path(folder, name)
            if path.suffix.lower() in EXTENSIONS and path.is_file():
                images.append([path.relative_to(source).as_posix(), str(path.resolve())])
    if not images:
        raise ValueError(f"Aucune image sélectionnée dans {source} (récursif={recursive})")
    bbox = os.environ.get("BBOX", "")
    if bbox:
        print("[BBOX] Sélection des images avant lecture de leur contenu...", flush=True)
        images = filter_bbox(images, bbox, epsg_code(os.environ.get("GEOREF_CRS", "EPSG:2154")),
                             os.environ.get("BBOX_MARGIN", "0"),
                             os.environ.get("SFM_SP_POSITIONS", ""))
    print(f"[images] Calcul des empreintes : 0/{len(images)}", flush=True)
    for index, image in enumerate(images, 1):
        path = Path(image[1])
        image.extend([path.stat().st_size, file_sha256(path)])
        if index % 100 == 0 or index == len(images):
            print(f"[images] Calcul des empreintes : {index}/{len(images)}", flush=True)
    method = os.environ.get("COLMAP_METHOD", "spirula")
    settings = {key: value for key, value in os.environ.items()
                if key.startswith(("SFM_", "TRAIN_MASKS")) and key not in RESOURCE_ENV}
    if not project:
        settings.pop("SFM_EQUIRECTANGULAR_VIEW_SIZE", None)
    # Keep old unfiltered signatures compatible without adopting new provenance.
    if settings.get("SFM_FILTER_DENSITY") == "false":
        settings.pop("SFM_FILTER_DENSITY")
    if settings.get("SFM_CAMERA_SPLIT", "false") == "false":
        settings.pop("SFM_CAMERA_SPLIT", None)
        settings.pop("SFM_CAMERA_SPLIT_MIN_IMAGES", None)
    # CPU jobs and device do not change the masks: they stay out of the workspace signature.
    settings["mask_policies"] = {prefix: without_resources(mask) for prefix, mask in policies().items()}
    for prefix, mask in settings["mask_policies"].items():
        if mask is None:
            continue
        if "external_dir" in mask:
            directory = Path(mask["external_dir"])
            settings[f"{prefix}_external_mask_stamps"] = [
                [relative, (directory / (relative + ".png")).stat().st_size,
                 (directory / (relative + ".png")).stat().st_mtime_ns,
                 file_sha256(directory / (relative + ".png"))]
                for relative, _, _, _ in images
                if (directory / (relative + ".png")).is_file()
            ]
            continue
        if "model" not in mask:
            continue
        model = Path(mask["model"])
        files = [model] if model.is_file() else sorted(p for p in model.rglob("*") if p.is_file())
        settings[f"{prefix}_model_stamp"] = [
            [str(path), path.stat().st_size, path.stat().st_mtime_ns] for path in files
        ]
    record = {"source": str(source), "images": images, "settings": settings}
    # Traçabilité seulement : ces réglages d'entraînement ne font pas partie de la signature de cache.
    record["training"] = dict(sorted((key, value) for key, value in os.environ.items()
                                     if key.startswith("TRAIN_") and not key.startswith("TRAIN_MASKS")))
    if bbox:
        record["bbox_selection"] = {
            "bbox": bbox, "crs": normalize_crs(os.environ.get("GEOREF_CRS", "EPSG:2154")),
            "margin": os.environ.get("BBOX_MARGIN", "0"),
        }
        metric = os.environ.get("SFM_SP_POSITIONS", "")
        if metric:
            record["bbox_selection"]["metric_sha256"] = file_sha256(Path(metric))
    record["gps_exif"] = gps_exif_metadata(
        images, bool(os.environ.get("GEOREF_GPX_FILE"))
    )
    if method != "spirula":
        record["colmap_policy"] = {
            "method": method,
            "matching": os.environ["SFM_COLMAP_MATCHING"],
        }
        if project:
            record["colmap_policy"]["hloc"] = {
                key: os.environ[key] for key in
                ("HLOC_FEATURES", "HLOC_MATCHER", "HLOC_PAIRS", "HLOC_RETRIEVAL", "HLOC_NUM_NEIGHBORS")
            }
        for key in ("ORIENTATIONS_JSON", "LIDAR_PLY"):
            if method == "orientations":
                path = Path(os.environ[key]).resolve()
                record["colmap_policy"][key] = {
                    "path": str(path),
                    "sha256": file_sha256(path),
                }
    if os.environ.get("GEOREF_GPX_FILE"):
        gpx = Path(os.environ["GEOREF_GPX_FILE"]).resolve()
        record["georeference"] = {
            "gpx": str(gpx),
            "sha256": hashlib.sha256(gpx.read_bytes()).hexdigest(),
            "view_prefix": os.environ["GEOREF_VIEW_PREFIX"],
            "epsg": normalize_crs(os.environ["GEOREF_CRS"]),
        }
    marker = output / "inputs.json"
    resume = os.environ.get("PIPELINE_RESUME") == "true"
    stages = PHASE_STAGES[phase]
    adopted = False
    rewritten = False
    if marker.is_file():
        previous = json.loads(marker.read_text())
        if not isinstance(previous, dict):
            raise ValueError(f"Signature de workspace invalide : {marker}")
        if project and previous.get("settings", {}).get("SFM_EQUIRECTANGULAR_VIEWS") == "true":
            previous["settings"].pop("SFM_EQUIRECTANGULAR_VIEWS")
        if previous != record:
            if (os.environ.get("PIPELINE_REDO") == "true" and not check and phase == "prepare"
                    and not compatible_record(previous, record, method, stages)):
                # --redo a déjà supprimé SfM et entraînement : la nouvelle signature remplace l'ancienne.
                differences = list(islice(record_differences(
                    portable_record(scoped_record(previous, method, stages)),
                    portable_record(scoped_record(record, method, stages))), 12))
                print("[AVERTISSEMENT] --redo : signature du workspace remplacée. Différences :\n"
                      + "\n".join(f"  - {item}" for item in differences), flush=True)
                rewritten = True
            elif not compatible_record(previous, record, method, stages):
                differences = list(islice(record_differences(
                    portable_record(scoped_record(previous, method, stages)),
                    portable_record(scoped_record(record, method, stages))), 13))
                details = "\n".join(f"  - {item}" for item in differences[:12])
                if len(differences) > 12:
                    details += "\n  - Autres différences non affichées."
                hint = ("TRAIN_CLEAN ne recalcule pas le SfM : rétablir les valeurs enregistrées "
                        "ou choisir un nouvel OUTPUT_DIR pour refaire le SfM."
                        if phase == "train" else
                        "rétablir les valeurs enregistrées ou choisir un nouvel OUTPUT_DIR "
                        "pour refaire le SfM.")
                raise ValueError("Images ou paramètres SfM/masques/GPX modifiés : " + hint
                                 + f"\nSignature comparée : {marker}"
                                 f"\nPIPELINE_RESUME={'true' if resume else 'false'}"
                                 f" ; contrôle seul={'true' if check else 'false'}"
                                 f"\nDifférences enregistrées / actuelles :\n{details}")
            record = merge_out_of_scope(previous, record, method, stages)
            rewritten = True
    elif check:
        raise ValueError("Préparation absente : lancer --phase prepare.")
    elif any((output / name).exists() for name in
             ("images", "panoramas", "sfm", "feature_masks", "train_masks",
              "sparse_filtered", "sparse_clean", "sparse_rejected", "blocks", "gs", "gs-nerfstudio")):
        if not resume:
            raise ValueError("Workspace sans inputs.json : choisir un nouvel OUTPUT_DIR.")
        adopted = True
    if adopted and any((output / name).exists()
                       for name in ("georef", "sparse_filtered", "sparse_clean",
                                    "sparse_rejected", "blocks", "gs", "gs-nerfstudio")):
        raise ValueError(
            "Reprise sans signature actuelle refusée après recalage/découpage/entraînement "
            "ou filtrage sparse : "
            "choisir un nouvel OUTPUT_DIR."
        )
    if check and phase == "georef":
        if not (output / "sfm/sparse/0/images.bin").is_file():
            raise ValueError("SfM absent : lancer --phase prepare.")
    elif check:
        if not (output / ".prepare_done").is_file():
            raise ValueError("Préparation incomplète : relancer --phase prepare.")
    if resume and selected_dir.is_dir():
        expected = {relative for relative, _, _, _ in images}
        unexpected = [
            path.relative_to(selected_dir).as_posix()
            for path in selected_dir.rglob("*")
            if not path.is_dir()
            and path.suffix.lower() != ".xmp"  # sidecars GPS, réécrits à chaque run
            and path.relative_to(selected_dir).as_posix() not in expected
        ]
        if unexpected:
            raise ValueError(f"Images inattendues dans le workspace : {unexpected[:5]}")
    for relative, resolved, _, digest in images:
        target = selected_dir / relative
        if target.is_symlink() and target.resolve() == Path(resolved):
            continue
        if target.exists():
            # Lien déplacé ou copie : seul le contenu compte, pas le chemin absolu.
            if file_sha256(target) != digest:
                raise ValueError(f"Image du workspace différente de la source (sha256) : {target}")
        elif target.is_symlink():
            raise ValueError(f"Lien image cassé : {target}")
        elif check:
            raise ValueError(f"Image sélectionnée absente : {target}")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(resolved)
    if project:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prepare"))
        from prepare_equirect_views import prepare as prepare_views
        prepare_views(selected_dir, output / "images", output / "projection.json",
                      int(os.environ["SFM_EQUIRECTANGULAR_VIEW_SIZE"]), check=check)
    if not check:
        output.mkdir(parents=True, exist_ok=True)
        if adopted or rewritten:
            if marker.exists():
                backup = output / "inputs.before_resume.json"
                if adopted and backup.exists():
                    raise ValueError(f"Sauvegarde de signature déjà présente : {backup}")
                shutil.copyfile(marker, backup)
        if adopted:
            print(
                "[AVERTISSEMENT] Reprise explicite d'une signature absente/ancienne ; "
                "la provenance des artefacts sans métadonnées n'est pas vérifiable.",
                flush=True,
            )
        temporary = output / ".inputs.json.tmp"
        temporary.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        temporary.replace(marker)
    print(f"[images] {len(images)} images sélectionnées ; récursif={recursive}", flush=True)
    if record["gps_exif"].get("unreadable_images"):
        print(
            "[AVERTISSEMENT] GPS EXIF non lisible pour "
            f"{record['gps_exif']['unreadable_images']} image(s).",
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--phase", choices=tuple(PHASE_STAGES), default="prepare",
                        help="Limiter les contrôles de signature aux paramètres de cette phase")
    args = parser.parse_args()
    try:
        prepare(args.check, args.phase)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"[ERREUR] Sélection des images : {exc}\n")
