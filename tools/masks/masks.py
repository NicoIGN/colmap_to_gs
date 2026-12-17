#!/usr/bin/env python3
"""Single entry point for every mask source used by the Gaussian Splatting pipelines.

Each policy (SFM_MASKS for feature matching, TRAIN_MASKS for training) comes from one of:
- input-dir: {PREFIX}_MASKS_DIR holds ready masks; they are validated, copied and signed, never regenerated.
- spirula: SAM through the native Spirula backend ({PREFIX}_BACKEND=spirula).
- segmentation: Transformers segmenter ({PREFIX}_BACKEND=segmentation).

Generated masks are produced by backends/generate_masks.py. Policy, resume, signatures, SfM/train
sharing and validation all live here, so pipelines only call this CLI.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
import os
from functools import partial
from pathlib import Path
import shutil
import subprocess
import sys

BACKENDS = Path(__file__).resolve().parent / "backends"
GENERATOR = BACKENDS / "generate_masks.py"
sys.path.insert(0, str(BACKENDS))

from generate_masks import (  # noqa: E402
    list_images, load_image_mask, progress, validate_image_mask, write_png,
)
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}


class MissingMaskError(ValueError):
    pass


def enabled(value):
    return value in ("on", "true", "1", "yes")


def read_report(path):
    """Return the parsed JSON object at path, or None when the file is absent."""
    if not path.is_file():
        return None
    report = json.loads(path.read_text())
    if not isinstance(report, dict):
        raise ValueError(f"Rapport invalide : {path}")
    return report


def write_json(path, data):
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)


# Resource settings change how masks are computed (CPU jobs, device), not which masks result.
RESOURCE_KEYS = ("jobs", "device", "python")
# Environment variables with the same role, recorded in the workspace signature.
RESOURCE_ENV = ("SFM_MASKS_DEVICE", "TRAIN_MASKS_DEVICE", "SFM_MASKS_PYTHON", "TRAIN_MASKS_PYTHON",
                "SFM_COLMAP_USE_GPU")


def without_resources(settings):
    if not settings:
        return settings
    return {key: value for key, value in settings.items() if key not in RESOURCE_KEYS}


def portable_settings(settings):
    """Sans chemins absolus : un fichier est identifié par son sha256 (ou son nom pour un modèle)."""
    settings = without_resources(settings)
    if not isinstance(settings, dict):
        return settings
    clean = {}
    for key, value in settings.items():
        if isinstance(value, dict) and "sha256" in value:
            value = {name: item for name, item in value.items() if name != "path"}
        elif key == "model" and isinstance(value, str):
            value = Path(value).name
        clean[key] = value
    return clean


def label_list(value):
    return sorted({" ".join(label.lower().split()) for label in value.split(",") if label.strip()})


def train_groups():
    # TRAIN_MASKS_IGNORE_LABELS: excluded from the loss. TRAIN_MASKS_EMPTY_LABELS: trained as empty space.
    env = os.environ
    return {
        "ignore": label_list(env.get("TRAIN_MASKS_IGNORE_LABELS", "")),
        "empty": label_list(env.get("TRAIN_MASKS_EMPTY_LABELS", "sky")),
    }


def policy(prefix):
    env = os.environ
    if prefix == "TRAIN_MASKS":
        groups = train_groups()
        labels = sorted(set(groups["ignore"]) | set(groups["empty"]))
        if not labels:
            raise ValueError("TRAIN_MASKS_IGNORE_LABELS ou TRAIN_MASKS_EMPTY_LABELS doit contenir au moins un label")
    else:
        labels = label_list(env[f"{prefix}_LABELS"])
        if not labels:
            raise ValueError(f"{prefix}_LABELS doit contenir au moins un label")
    backend = env[f"{prefix}_BACKEND"]
    if backend not in ("spirula", "segmentation"):
        raise ValueError(f"{prefix}_BACKEND doit être spirula ou segmentation")
    native = backend == "spirula"
    model = env[f"{prefix}_SPIRULA_MODEL" if native else f"{prefix}_MODEL"]
    if not model:
        raise ValueError(f"Modèle {prefix} non défini")
    path = Path(model).expanduser().resolve()
    if not (path.is_file() if native else path.is_dir()):
        raise ValueError(f"Modèle {prefix} introuvable : {path}")
    dilate = env[f"{prefix}_DILATE"]
    if dilate == "auto":
        # Sky-only (empty) regions are not dilated; excluded objects are.
        dilate = "0.002" if prefix == "SFM_MASKS" or train_groups()["ignore"] else "0"
    settings = {
        "backend": backend, "model": str(path), "labels": labels,
        "confidence": float(env[f"{prefix}_CONFIDENCE"]),
        "jobs": int(env["NUM_CPUS"]),
        "dilate": float(dilate), "max_fraction": float(env[f"{prefix}_MAX_FRACTION"]),
        "device": env["SPIRULA_DEVICE"] if native else env[f"{prefix}_DEVICE"],
        "python": env["PYTHON_BIN"] if native else env[f"{prefix}_PYTHON"],
    }
    if not (0 <= settings["confidence"] <= 1 and
            0 <= settings["dilate"] < 0.1 and
            0 < settings["max_fraction"] <= 1 and
            all(math.isfinite(settings[key])
                for key in ("confidence", "dilate", "max_fraction"))):
        raise ValueError(f"Seuils {prefix} invalides")
    return settings


def edge_value(prefix="TRAIN_MASKS"):
    # {SFM,TRAIN}_MASKS_EDGE_VALUE: None when empty, otherwise the gray value (0 or 255) of border pixels to exclude.
    value = os.environ.get(f"{prefix}_EDGE_VALUE", "")
    return int(value) if value else None


def ternary_enabled():
    # Spirula training always uses three-class masks (0 ignore, 128 empty, 255 keep).
    return (os.environ.get("TRAIN_BACKEND") == "spirula"
            and (bool(os.environ.get("MASKS_IMAGE")) or edge_value() is not None
                 or enabled(os.environ["TRAIN_MASKS"])))


def policies():
    result = {}
    image_mask = None
    if os.environ.get("MASKS_IMAGE"):
        _, image_mask = load_image_mask(os.environ["MASKS_IMAGE"])
    for prefix in ("SFM_MASKS", "TRAIN_MASKS"):
        # Ternary training masks carry MASKS_IMAGE and the edge as codes in their own directory.
        fixed = {}
        if not (prefix == "TRAIN_MASKS" and ternary_enabled()):
            if image_mask:
                fixed["image_mask"] = image_mask
            edge = edge_value(prefix)
            if edge is not None:
                fixed["edge_value"] = edge
        # SFM_COLMAP_DIR remplace le SfM : aucun masque SfM n'est utile.
        if prefix == "SFM_MASKS" and os.environ.get("SFM_COLMAP_DIR"):
            result[prefix] = None
            continue
        if os.environ.get(prefix, "off") != "on":
            result[prefix] = fixed or None
            continue
        directory = os.environ.get(f"{prefix}_DIR", "")
        result[prefix] = (
            {"external_dir": str(Path(directory).expanduser().resolve())}
            if directory else policy(prefix)
        )
        result[prefix].update(fixed)
    return result


def input_digest(images):
    # Masks are only valid for the exact photos they were generated from.
    digest = hashlib.sha256()
    for path in sorted(images.rglob("*")):
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
            digest.update(path.relative_to(images).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def record_inputs(directory, digest):
    report = read_report(directory / "masks.json") or {}
    report["input_digest"] = digest
    write_json(directory / "masks.json", report)


def check_mask(source, images, output, allow_missing):
    """Return the expected mask path when it is absent and allowed to be missing, else None."""
    from PIL import Image

    mask_path = output / (source.relative_to(images).as_posix() + ".png")
    if not mask_path.is_file():
        if allow_missing:
            return mask_path
        raise MissingMaskError(
            f"Masque attendu absent : {mask_path} (image {source.relative_to(images).as_posix()} "
            f"non couverte par {output})"
        )
    with Image.open(source) as image, Image.open(mask_path) as mask:
        mask.load()
        if mask.format != "PNG" or mask.mode != "L" or mask.size != image.size:
            raise ValueError(
                f"Masque invalide (PNG monochrome aux dimensions de l'image requis) : {mask_path}"
            )
        histogram = mask.histogram()
        if sum(histogram[1:255]):
            raise ValueError(f"Masque non binaire (0/255 requis) : {mask_path}")
    return None


def validate_masks(images, output, *, allow_missing=False):
    sources = sorted(
        path for path in images.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )
    if not sources:
        raise ValueError(f"Aucune image sélectionnée : {images}")
    if not output.is_dir():
        raise ValueError(
            f"Dossier de masques introuvable : {output}. "
            "Vérifier SFM_MASKS_DIR / TRAIN_MASKS_DIR dans la config (ou SFM_MASKS / TRAIN_MASKS = off)."
        )
    jobs = max(1, min(int(os.environ.get("NUM_CPUS") or os.cpu_count() or 1), len(sources)))
    label = "Vérification des masques"
    missing = []
    progress(0, len(sources), None, label)
    check = partial(check_mask, images=images, output=output, allow_missing=allow_missing)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for done, result in enumerate(pool.map(check, sources, chunksize=16), 1):
            if result is not None:
                missing.append(result)
            progress(done, len(sources), None, label)
    print(f"[masques] {label} terminée : {len(sources) - len(missing)} masques vérifiés "
          f"({len(missing)} absents) dans {output}.", flush=True)
    return missing


def generate(settings, images, output):
    command = [
        settings["python"], str(GENERATOR),
        "--backend", settings["backend"], "--model", settings["model"],
        "--images", str(images), "--output", str(output),
        "--labels", ",".join(settings["labels"]),
        "--confidence", str(settings["confidence"]),
        "--jobs", str(settings["jobs"]),
        "--dilate-fraction", f"{settings['dilate']:g}",
        "--max-masked-fraction", str(settings["max_fraction"]),
        "--spirula-bin", os.environ["SPIRULA_BIN"],
        "--spirula-device", settings["device"] if settings["backend"] == "spirula" else "auto",
        "--device", settings["device"] if settings["backend"] != "spirula" else "auto",
    ]
    if settings["backend"] == "spirula" and enabled(os.environ["MASKS_ACCEPT_LICENSE"]):
        command.append("--accept-spirula-license")
    if settings.get("image_mask"):
        command.extend(["--image-mask", settings["image_mask"]["path"]])
    if settings.get("feature_labels"):
        command.extend(["--feature-labels", ",".join(settings["feature_labels"])])
    empty = f", empty={settings['feature_labels']}" if settings.get("feature_labels") else ""
    print(f"[masques] {output.name} : {settings['backend']}, ignore={settings['labels']}{empty}", flush=True)
    subprocess.run(command, check=True)
    report = json.loads((output / "masks.json").read_text())
    if report.get("status") != "complete":
        raise ValueError(f"Masques incomplets : {output}")
    if report.get("settings", {}).get("image_mask") != settings.get("image_mask"):
        raise ValueError("MASKS_IMAGE a changé pendant la génération des masques.")
    print(f"[masques] {output.name} : calcul terminé", flush=True)


def sfm_signature(output, sfm, perspective, legacy=False):
    # A completed SfM is only valid for the SfM mask policy and the exact inputs it was built from.
    # legacy=True : ancienne signature contenant les chemins absolus, encore acceptée à la lecture.
    parts = [without_resources(sfm) if legacy else portable_settings(sfm), input_digest(output / "images")]
    if perspective:
        parts.append(hashlib.sha256((output / "projection.json").read_bytes()).hexdigest())
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def signature_accepted(previous, output, perspective, *current):
    """La signature enregistrée vaut si elle égale l'actuelle, ou si ses réglages enregistrés lui sont équivalents sans chemins."""
    recorded = previous.get("signature")
    if recorded is not None and recorded in current:
        return True
    settings = previous.get("settings")
    return (recorded is not None and isinstance(settings, dict)
            and sfm_signature(output, settings, perspective, legacy=True) == recorded
            and sfm_signature(output, settings, perspective) == current[0])


def guard_sfm(output, signature, legacy=None, perspective=False):
    workspace = output / "sfm"
    marker = workspace / "sfm_mask_policy.json"
    previous = read_report(marker) or {}
    artifacts = any((workspace / name).exists() for name in ("sparse", "features", "matches.bin"))
    artifacts = artifacts or (output / "blocks").exists()
    if (artifacts or previous) and not signature_accepted(previous, output, perspective, signature, legacy):
        raise ValueError(
            "SfM existant/partiel avec une autre politique de masques (ou sans signature). "
            f"Déplacer {workspace} en sauvegarde ou choisir un nouvel OUTPUT_DIR. "
            "TRAIN_CLEAN ne recalcule pas le SfM."
        )
    return marker


def record_sfm(marker, signature, sfm):
    marker.parent.mkdir(parents=True, exist_ok=True)
    write_json(marker, {"signature": signature, "settings": sfm, "status": "complete"})


def _prepare_policy(settings, images, directory):
    fixed = settings.get("image_mask")
    image_mask = None
    if fixed:
        image_mask, current = load_image_mask(fixed["path"])
        if current != fixed:
            raise ValueError("MASKS_IMAGE a changé pendant la préparation des masques.")
        validate_image_mask(images, list_images(images), image_mask)

    if settings and set(settings) <= {"image_mask", "edge_value"}:
        digest = input_digest(images)
        report_path = directory / "masks.json"
        report = read_report(report_path)
        if directory.exists() and any(directory.iterdir()):
            if not report or portable_settings(report.get("settings")) != portable_settings(settings) \
                    or report.get("input_digest") != digest:
                raise ValueError(f"Politique ou images modifiées : sauvegarder {directory} avant de continuer.")
        directory.mkdir(parents=True, exist_ok=True)
        write_json(report_path, {"status": "partial", "settings": settings, "input_digest": digest})
        import numpy as np
        from PIL import Image
        shared = directory.parent / "image_mask.png"
        if image_mask is not None:
            # Un seul fichier 8 bits pour toutes les images : des liens évitent N copies identiques.
            write_png(image_mask, shared)
        for name in list_images(images):
            if image_mask is not None:
                link = directory / (name + ".png")
                link.parent.mkdir(parents=True, exist_ok=True)
                link.unlink(missing_ok=True)
                link.symlink_to(os.path.relpath(shared, link.parent))
                continue
            with Image.open(images / name) as image:
                write_png(np.full((image.height, image.width), 255, np.uint8), directory / (name + ".png"))
        write_json(report_path, {"status": "complete", "settings": settings, "input_digest": digest})
        validate_masks(images, directory)
        return

    external = settings.get("external_dir")
    if external:
        source = Path(external)
        report = read_report(source / "masks.json")
        if report is not None and report.get("status") != "complete":
            raise ValueError(f"Rapport de masques externe incomplet : {source / 'masks.json'}")
        validate_masks(images, source)
        if directory.is_symlink():
            if directory.resolve() != source:
                raise ValueError(
                    f"Lien de masques vers un autre dossier : {directory}. Le sauvegarder avant de continuer."
                )
            directory.unlink()
        if directory.exists():
            existing = read_report(directory / "masks.json") or {}
            if (existing.get("settings") or {}).get("external_dir") != str(source):
                raise ValueError(
                    "Le dossier de sortie existe déjà et ne provient pas des masques externes : "
                    f"{directory}. Le sauvegarder avant de continuer."
                )
            if portable_settings((existing.get("settings") or {}).get("requested_policy")) != portable_settings(settings):
                raise ValueError(f"Politique de masques externes modifiée : {directory}")
            if fixed and existing.get("input_digest") != input_digest(images):
                raise ValueError(f"Images modifiées depuis la copie des masques : {directory}")
            validate_masks(images, directory)
            print(f"[masques] Masques externes déjà copiés et signés : {directory}", flush=True)
            return
        shutil.copytree(source, directory)
        if image_mask is not None:
            import numpy as np
            from PIL import Image
            for name in list_images(images):
                path = directory / (name + ".png")
                with Image.open(path) as mask:
                    combined = np.minimum(np.asarray(mask), image_mask)
                write_png(combined, path)
        write_json(directory / "masks.json", {
            "status": "complete",
            "settings": {"source": "external", "external_dir": str(source), "requested_policy": settings},
            "input_digest": input_digest(images),
            "validation": "PNG monochrome 0/255, dimensions et couverture vérifiées",
        })
        validate_masks(images, directory)
        print(f"[masques] Masques externes copiés et signés (sans génération) : {source}", flush=True)
        return

    report_path = directory / "masks.json"
    digest = input_digest(images)
    recorded_digest = (read_report(report_path) or {}).get("input_digest")
    if directory.is_dir() and any(directory.iterdir()) and recorded_digest not in (None, digest):
        raise ValueError(
            f"Images modifiées depuis la génération des masques : {directory}. "
            "Sauvegarder ce dossier ou choisir un nouvel OUTPUT_DIR."
        )

    def verify_report(strict):
        report = read_report(report_path)
        if report is None:
            return None
        if not isinstance(report.get("settings"), dict):
            raise ValueError(f"Rapport de masques invalide : {report_path}")
        recorded = report["settings"]

        def incompatible(message):
            if strict:
                raise ValueError(f"{message} : {directory}")
            return None

        if recorded.get("image_mask") != settings.get("image_mask"):
            return incompatible("MASKS_IMAGE modifié")
        if recorded.get("edge_value") != settings.get("edge_value"):
            return incompatible("Bord exclu modifié")
        for key, value in (
            ("backend", settings["backend"]),
            ("model", settings["model"]),
            ("confidence", settings["confidence"]),
            ("dilate_fraction", settings["dilate"]),
            ("max_masked_fraction", settings["max_fraction"]),
        ):
            if key in recorded and recorded[key] != value:
                return incompatible(f"Politique de masques modifiée ({key})")
        if "labels" in recorded:
            labels = recorded["labels"]
            if isinstance(labels, str):
                labels = labels.split(",")
            if sorted(labels) != settings["labels"]:
                return incompatible("Labels de masques modifiés")
        return report

    if os.environ.get("PIPELINE_RESUME") == "true" and directory.is_dir():
        report = verify_report(strict=True)
        if fixed and report is None and any(directory.iterdir()):
            raise ValueError(f"Masques existants sans provenance MASKS_IMAGE : {directory}")
        try:
            validate_masks(images, directory)
        except MissingMaskError:
            empty = report is None and not any(directory.iterdir())
            partial = (report is not None and report.get("status") == "partial"
                       and isinstance(report.get("images"), dict))
            if not (empty or partial):
                raise
            if directory.is_symlink():
                raise ValueError(f"Reprise de génération refusée sur un lien externe : {directory}")
            downstream = [name for name in (
                "sfm", "georef", "sparse_filtered", "sparse_clean",
                "sparse_rejected", "blocks", "gs", "gs-nerfstudio", ".prepare_done",
            ) if (images.parent / name).exists()]
            if downstream:
                raise ValueError(
                    "Masques incomplets déjà susceptibles d'avoir été utilisés : "
                    f"{', '.join(downstream)}. Choisir un nouvel OUTPUT_DIR."
                )
            # Validate every available PNG, not only the prefix before the first hole.
            missing = validate_masks(images, directory, allow_missing=True)
            print(
                f"[masques] Génération interrompue : {len(missing)} masque(s) manquant(s) "
                f"dans {directory} ; reprise avec la même politique.",
                flush=True,
            )
            generate(settings, images, directory)
            record_inputs(directory, digest)
            validate_masks(images, directory)
            return
        if not report_path.is_file():
            report = {
                "status": "complete",
                "settings": {
                    "source": "verified_existing_masks",
                    "provenance": "unknown",
                    "requested_policy": settings,
                },
                "validation": "PNG monochrome 0/255, dimensions et couverture vérifiées",
            }
            write_json(report_path, report)
        print(
            f"[AVERTISSEMENT] Reprise des masques existants : {directory}. "
            "Leur politique d'origine doit être conservée.",
            flush=True,
        )
        return
    if directory.is_dir():
        report = verify_report(strict=False)
        if report and report.get("status") == "complete":
            validate_masks(images, directory)
            print(f"[masques] Masques complets réutilisés : {directory}", flush=True)
            return
    generate(settings, images, directory)
    record_inputs(directory, digest)


def apply_edge(images, directory, value):
    """Exclude (0) border pixels whose gray value is `value` from a binary mask folder."""
    import numpy as np
    from PIL import Image

    for name in list_images(images):
        with Image.open(images / name) as image:
            gray = np.asarray(image.convert("L"))
        border = np.zeros(gray.shape, bool)
        border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
        path = directory / (name + ".png")
        with Image.open(path) as mask:
            codes = np.asarray(mask.convert("L")).copy()
        codes[border & (gray == value)] = 0
        write_png(codes, path)


def prepare_policy(settings, images, directory):
    _prepare_policy(settings, images, directory)
    edge = settings.get("edge_value")
    if edge is None:
        return
    apply_edge(images, directory, edge)
    report_path = directory / "masks.json"
    report = read_report(report_path) or {}
    report.setdefault("settings", {})["edge_value"] = edge
    write_json(report_path, report)


# Spirula's native three-class convention (segment_and_ignore): 0 ignore, 128 empty (segment), 255 keep.
IGNORE, EMPTY, KEEP = 0, 128, 255
TRAIN_ENCODING = "gray_0_128_255"


def read_ternary_codes(path, height, width):
    import numpy as np
    from PIL import Image

    if not path.is_file():
        raise ValueError(f"Masque ternaire absent : {path}")
    with Image.open(path) as mask:
        if mask.size != (width, height):
            raise ValueError(f"Masque ternaire aux dimensions incompatibles avec l'image : {path}")
        if mask.mode != "L":
            raise ValueError(f"Masque ternaire invalide (PNG monochrome requis) : {path}")
        codes = np.asarray(mask).copy()
    if not np.isin(codes, (IGNORE, EMPTY, KEEP)).all():
        raise ValueError(
            f"Masque à trois classes : valeurs hors 0, 128, 255 (0 ignorer, 128 vide, 255 garder ; "
            f"les anciens masques 0/1/2 doivent être convertis) : {path}"
        )
    return codes


def write_ternary_train_masks(images, empty_dir, ignore_dir, image_mask, mask_settings, groups, edge,
                              base_dir=None, external_dir=None):
    """Write three-class training masks in Spirula's convention: 255 keep, 128 empty, 0 ignore.

    Priority: ignore (MASKS_IMAGE and border pixels, then SAM ignore labels) over empty (SAM empty labels) over keep.
    empty_dir and ignore_dir are SAM mask folders (0 = labelled); None when the group has no labels.
    base_dir, when set, is a folder of ready ternary masks used instead of keep everywhere.
    """
    import numpy as np
    from PIL import Image

    output = images.parent / "train_masks_ternary"
    output.mkdir(parents=True, exist_ok=True)
    for name in list_images(images):
        with Image.open(images / name) as image:
            height, width = image.height, image.width
            codes = np.full((height, width), KEEP, np.uint8)
        if base_dir is not None:
            codes = read_ternary_codes(base_dir / (name + ".png"), height, width)
        if empty_dir is not None:
            with Image.open(empty_dir / (name + ".png")) as sam:
                codes[np.asarray(sam.convert("L")) == 0] = EMPTY
        if ignore_dir is not None:
            with Image.open(ignore_dir / (name + ".png")) as sam:
                codes[np.asarray(sam.convert("L")) == 0] = IGNORE
        if edge is not None:
            gray = np.asarray(Image.open(images / name).convert("L"))
            border = np.zeros(gray.shape, bool)
            border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
            codes[border & (gray == edge)] = IGNORE
        if image_mask is not None:
            codes[image_mask == 0] = IGNORE
        write_png(codes, output / (name + ".png"))
    write_json(output / "masks.json", {
        "status": "complete",
        "settings": {"encoding": TRAIN_ENCODING, "ignore_labels": groups["ignore"],
                     "empty_labels": groups["empty"], "image_mask": mask_settings,
                     "edge_value": edge, "external_dir": external_dir},
        "input_digest": input_digest(images),
        "validation": "PNG monochrome, valeurs 255 garder, 128 vide, 0 ignorer",
    })


def prepare_ternary_train(images, output, selected):
    groups = train_groups()
    existing = output / "train_masks_ternary"
    report = read_report(existing / "masks.json") or {}
    recorded = report.get("settings", {})
    if recorded and (recorded.get("ignore_labels") != groups["ignore"]
                     or recorded.get("empty_labels") != groups["empty"]):
        raise ValueError(f"Labels de masques modifiés : {existing}. Sauvegarder ce dossier ou choisir un nouvel OUTPUT_DIR.")
    from PIL import Image
    image_mask, mask_settings = None, None
    if os.environ.get("MASKS_IMAGE"):
        image_mask, mask_settings = load_image_mask(os.environ["MASKS_IMAGE"])
        validate_image_mask(images, list_images(images), image_mask)
    edge = edge_value()
    external = selected.get("external_dir")
    expected = {"encoding": TRAIN_ENCODING, "ignore_labels": groups["ignore"], "empty_labels": groups["empty"],
                "image_mask": mask_settings, "edge_value": edge, "external_dir": external}
    if recorded.get("encoding") == TRAIN_ENCODING:
        for name in list_images(images):
            with Image.open(images / name) as image:
                read_ternary_codes(existing / (name + ".png"), image.height, image.width)
    if portable_settings(recorded) == portable_settings(expected) and report.get("input_digest") == input_digest(images):
        print(f"[masques] Masques ternaires complets réutilisés : {existing}", flush=True)
        return
    auto_dilate = os.environ["TRAIN_MASKS_DILATE"] == "auto"
    base = {key: value for key, value in selected.items() if key not in ("image_mask", "requested_policy")}
    sources = {}
    base_dir = None
    sam_codes = None
    if external:
        base_dir = Path(external)
        if not base_dir.is_dir():
            raise ValueError(f"TRAIN_MASKS_DIR introuvable : {base_dir}")
        if groups["ignore"] or groups["empty"]:
            print("[AVERTISSEMENT] TRAIN_MASKS_DIR fourni : les labels SAM ignore/empty ne sont pas recalculés.",
                  flush=True)
    elif enabled(os.environ["TRAIN_MASKS"]) and groups["ignore"] and groups["empty"] \
            and base.get("backend") == "spirula":
        # One Spirula pass: ignore labels as text, empty labels as feature text (0/128/255 output).
        directory = output / "train_masks_sam"
        dilate = 0.002 if auto_dilate else base["dilate"]
        settings = dict(base, labels=groups["ignore"], feature_labels=groups["empty"], dilate=dilate)
        sam_report = read_report(directory / "masks.json") or {}
        if sam_report.get("settings", {}).get("feature_encoding") != TRAIN_ENCODING or \
                sam_report.get("settings", {}).get("labels") != groups["ignore"] or \
                sam_report.get("settings", {}).get("feature_labels") != groups["empty"] or \
                sam_report.get("input_digest") != input_digest(images) or sam_report.get("status") != "complete":
            if directory.exists():
                shutil.rmtree(directory)
            generate(settings, images, directory)
            record_inputs(directory, input_digest(images))
        sam_codes = directory
    elif enabled(os.environ["TRAIN_MASKS"]):
        for group, dilate in (("ignore", 0.002), ("empty", 0.0)):
            if not groups[group]:
                continue
            directory = output / f"train_masks_{group}"
            if not auto_dilate:
                dilate = base["dilate"]
            prepare_policy(dict(base, labels=groups[group], dilate=dilate), images, directory)
            sources[group] = directory
    write_ternary_train_masks(images, sources.get("empty"), sources.get("ignore"),
                              image_mask, mask_settings, groups, edge, base_dir or sam_codes,
                              external_dir=external)


def prepare(policy_only=None, perspective=False):
    settings = policies()
    output = Path(os.environ["OUTPUT_DIR"])
    images = output / "images"
    sfm, train = settings["SFM_MASKS"], settings["TRAIN_MASKS"]
    signature = sfm_signature(output, sfm, perspective) if sfm is not None else None
    legacy = sfm_signature(output, sfm, perspective, legacy=True) if sfm is not None else None
    marker = guard_sfm(output, signature, legacy, perspective) if signature is not None else None

    if policy_only is not None:
        prefix, directory = {
            "sfm": ("SFM_MASKS", "feature_masks"),
            "train": ("TRAIN_MASKS", "train_masks"),
        }[policy_only]
        selected = settings[prefix]
        if selected is None:
            raise ValueError(f"{prefix} est désactivé")
        if policy_only == "train" and ternary_enabled():
            prepare_ternary_train(images, output, selected)
            return
        prepare_policy(selected, images, output / directory)
        if policy_only == "sfm":
            record_sfm(marker, signature, sfm)
        return

    if sfm is not None and sfm == train and not ternary_enabled():
        train_dir, feature_dir = output / "train_masks", output / "feature_masks"
        prepare_policy(sfm, images, train_dir)
        if feature_dir.exists() and not feature_dir.is_symlink():
            raise ValueError(f"{feature_dir} est un dossier réel : choisir un nouveau workspace pour partager les masques")
        if feature_dir.is_symlink():
            feature_dir.unlink()
        feature_dir.symlink_to(train_dir, target_is_directory=True)
        print("[masques] Politiques SfM/train identiques : calcul partagé "
              f"({feature_dir} -> {train_dir}).", flush=True)
    else:
        if sfm is not None:
            prepare_policy(sfm, images, output / "feature_masks")
        if ternary_enabled():
            prepare_ternary_train(images, output, train or {})
        elif train is not None:
            prepare_policy(train, images, output / "train_masks")
    if marker is not None:
        record_sfm(marker, signature, sfm)


def check(output, settings, perspective):
    # Validate the signed state written by prepare() without generating anything.
    sfm = settings["SFM_MASKS"]
    if sfm is not None:
        marker = output / "sfm" / "sfm_mask_policy.json"
        if not signature_accepted(read_report(marker) or {}, output, perspective,
                                  sfm_signature(output, sfm, perspective),
                                  sfm_signature(output, sfm, perspective, legacy=True)):
            raise ValueError("Politique de masques SfM non préparée ou modifiée : relancer la préparation")
    for prefix, directory in (("SFM_MASKS", "feature_masks"), ("TRAIN_MASKS", "train_masks")):
        if settings[prefix] is None or (prefix == "TRAIN_MASKS" and ternary_enabled()):
            continue
        report = read_report(output / directory / "masks.json") or {}
        if report.get("status") != "complete":
            raise ValueError(f"Masques incomplets : {output / directory}")
        recorded_policy = report.get("settings", {})
        recorded_policy = recorded_policy.get("requested_policy", recorded_policy)
        if recorded_policy.get("edge_value") != settings[prefix].get("edge_value"):
            raise ValueError(f"Bord exclu modifié : {output / directory}")
        if settings[prefix].get("image_mask"):
            recorded = report.get("settings", {})
            recorded = recorded.get("requested_policy", recorded)
            if recorded.get("image_mask") != settings[prefix]["image_mask"]:
                raise ValueError(f"MASKS_IMAGE modifié : {output / directory}")
            mask, current = load_image_mask(settings[prefix]["image_mask"]["path"])
            if current != settings[prefix]["image_mask"]:
                raise ValueError("MASKS_IMAGE a changé pendant la vérification.")
            validate_image_mask(output / "images", list_images(output / "images"), mask)
    if ternary_enabled():
        directory = output / "train_masks_ternary"
        report = read_report(directory / "masks.json") or {}
        if report.get("status") != "complete":
            raise ValueError(f"Masques ternaires incomplets : {directory}")
        recorded = report.get("settings", {})
        if recorded.get("external_dir") != (settings["TRAIN_MASKS"] or {}).get("external_dir"):
            raise ValueError(f"TRAIN_MASKS_DIR modifié : {directory}")
        if recorded.get("edge_value") != edge_value():
            raise ValueError(f"TRAIN_MASKS_EDGE_VALUE modifié : {directory}")
        if recorded.get("ignore_labels") != train_groups()["ignore"] or \
                recorded.get("empty_labels") != train_groups()["empty"]:
            raise ValueError(f"Labels d'entraînement modifiés : {directory}")
        if os.environ.get("MASKS_IMAGE"):
            _, current = load_image_mask(os.environ["MASKS_IMAGE"])
            if recorded.get("image_mask") != current:
                raise ValueError(f"MASKS_IMAGE modifié : {directory}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--policy", choices=("sfm", "train"),
                        help="Générer seulement la politique demandée (jobs Slurm parallèles)")
    parser.add_argument("--policies-equal", action="store_true",
                        help="Indiquer si les politiques SfM et train sont identiques")
    parser.add_argument("--check", action="store_true",
                        help="Valider la préparation existante sans générer de masques")
    parser.add_argument("--perspective", action="store_true",
                        help="Les images sont des vues projetées (projection.json entre dans la signature SfM)")
    args = parser.parse_args()
    try:
        if args.policies_equal:
            current = policies()
            print(str(current["SFM_MASKS"] == current["TRAIN_MASKS"]).lower())
        elif args.check:
            check(Path(os.environ["OUTPUT_DIR"]), policies(), args.perspective)
        else:
            prepare(args.policy, perspective=args.perspective)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"[ERREUR] Préparation des masques : {error}")


if __name__ == "__main__":
    main()
