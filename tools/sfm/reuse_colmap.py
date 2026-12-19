
#!/usr/bin/env python3
"""Importe un modèle COLMAP existant (SFM_COLMAP_DIR) à la place du SfM.

Copie le modèle dans OUTPUT_DIR/sfm/sparse/0 après validation (fichiers,
cohérence et images accessibles dans OUTPUT_DIR/images).

Les liens symboliques vers les images sources sont acceptés, même lorsque
leurs cibles se trouvent en dehors de OUTPUT_DIR/images.

Si le modèle porte un gauge.txt métrique, il est déjà géoréférencé :
il est aussi copié dans OUTPUT_DIR/georef/0 (georef_stats.json synthétique)
et le marqueur .georef_reused évite le géoréférencement.

Affiche `georeferenced` ou `local` sur la dernière ligne de stdout.
"""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))

from resume import validate_sparse as validate_sparse_model  # noqa: E402
from colmap_split_blocks import read_images_binary  # noqa: E402


REQUIRED = ("cameras.bin", "images.bin", "points3D.bin")
OPTIONAL = ("rigs.bin", "frames.bin", "gauge.txt")
MARKER = ".sfm_colmap_dir.json"


def fingerprint(source):
    digest = hashlib.sha256()

    for name in REQUIRED + OPTIONAL:
        path = source / name

        if path.is_file():
            digest.update(name.encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())

    return digest.hexdigest()


def gauge_is_metric(source):
    gauge = source / "gauge.txt"

    if not gauge.is_file():
        return False

    for raw in gauge.read_text(encoding="utf-8").splitlines():
        parts = raw.split()

        if (
            len(parts) >= 2
            and parts[0] == "metric"
            and not raw.lstrip().startswith("#")
        ):
            return parts[1] != "0"

    return False


def check_source(source):
    if not source.is_dir():
        raise SystemExit(
            f"[ERREUR] SFM_COLMAP_DIR introuvable : {source}"
        )

    missing = [
        name for name in REQUIRED
        if not (source / name).is_file()
    ]

    if missing:
        blocks = sorted(
            path.name
            for path in source.glob("block_*")
            if path.is_dir()
        )

        hint = (
            f" Le dossier contient des blocs "
            f"({', '.join(blocks[:3])}...) : indiquer un seul bloc."
            if blocks
            else ""
        )

        raise SystemExit(
            f"[ERREUR] SFM_COLMAP_DIR incomplet "
            f"({', '.join(missing)} absent).{hint}"
        )


def validate_model_images(source, images_dir):
    """Vérifie les images du modèle en acceptant les liens symboliques.

    Les chemins relatifs absolus et ceux contenant '..' sont interdits.

    Path.is_file() suit les liens symboliques :
    un lien vers une image source située hors de images_dir est accepté
    si sa cible existe et est un fichier accessible.
    """

    root = images_dir.resolve()

    print(
        f"[sfm-colmap] Vérification des images dans {root}",
        flush=True,
    )

    images = read_images_binary(source / "images.bin")

    for image_id, image in images.items():
        relative = Path(image.name)

        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(
                f"Chemin d'image interdit dans le modèle "
                f"(image {image_id}) : {image.name}"
            )

        path = root / relative

        if not path.is_file():
            raise ValueError(
                f"Image du modèle absente ou inaccessible "
                f"(image {image_id}) : {image.name}"
            )

    print(
        f"[sfm-colmap] Images vérifiées : {len(images)}",
        flush=True,
    )

    # Vérification structurelle et cohérence interne du modèle COLMAP.
    # Ne pas passer images_dir ici : validate_sparse appliquerait
    # l'ancien contrôle de confinement des liens symboliques.
    validate_sparse_model(source)


def copy_model(source, destination):
    destination.mkdir(parents=True, exist_ok=True)

    for name in REQUIRED + OPTIONAL:
        path = source / name

        if path.is_file():
            shutil.copy2(path, destination / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--source",
        required=True,
        type=Path,
    )

    parser.add_argument(
        "--output-dir",
        required=True,
        type=Path,
    )

    args = parser.parse_args()

    source = args.source.resolve()
    out = args.output_dir.resolve()

    check_source(source)

    sfm_model = out / "sfm" / "sparse" / "0"
    georef = out / "georef" / "0"
    marker = out / MARKER

    digest = fingerprint(source)
    georeferenced = gauge_is_metric(source)

    state = (
        json.loads(marker.read_text(encoding="utf-8"))
        if marker.is_file()
        else None
    )

    if state is None and (out / "sfm").exists():
        raise SystemExit(
            f"[ERREUR] {out / 'sfm'} existe déjà sans SFM_COLMAP_DIR : "
            "choisir un nouvel OUTPUT_DIR."
        )

    if state is not None and state["sha256"] != digest:
        raise SystemExit(
            "[ERREUR] SFM_COLMAP_DIR a changé depuis le premier calcul : "
            "choisir un nouvel OUTPUT_DIR."
        )

    try:
        validate_model_images(source, out / "images")

    except (ValueError, OSError, EOFError) as exc:
        raise SystemExit(
            f"[ERREUR] SFM_COLMAP_DIR invalide : {exc}"
        ) from exc

    out.mkdir(parents=True, exist_ok=True)

    marker.write_text(
        json.dumps(
            {
                "source": str(source),
                "sha256": digest,
                "georeferenced": georeferenced,
            }
        ) + "\n",
        encoding="utf-8",
    )

    if not all(
        (sfm_model / name).is_file()
        for name in REQUIRED
    ):
        copy_model(source, sfm_model)

    if georeferenced:
        if not all(
            (georef / name).is_file()
            for name in REQUIRED
        ):
            copy_model(source, georef)

        georef.mkdir(parents=True, exist_ok=True)

        (georef / "georef_stats.json").write_text(
            json.dumps(
                {
                    "status": "georeferenced",
                    "mode": "reuse",
                    "source": str(source),
                },
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )

        (out / ".georef_reused").write_text(
            digest + "\n",
            encoding="utf-8",
        )

        (out / ".georef_mode").write_text(
            "reuse\n",
            encoding="utf-8",
        )

    print(
        f"[sfm-colmap] Modèle importé depuis {source} "
        f"({'géoréférencé' if georeferenced else 'non géoréférencé'}).",
        flush=True,
    )

    print(
        "georeferenced" if georeferenced else "local",
        flush=True,
    )


if __name__ == "__main__":
    main()
