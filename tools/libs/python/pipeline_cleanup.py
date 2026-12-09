"""Supprime les intermédiaires connus après export, sans suivre les liens ni supprimer les entrées."""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import uuid


ARTIFACTS = (
    "sfm", "blocks", "gs", "gs-nerfstudio", "models", "georef",
    "sparse", "sparse_clean", "sparse_rejected", "sparse_ground", "colmap_lidar", "feature_masks", "train_masks",
    "images", "panoramas",
    "inputs.json", "projection.json", "colmap_dataset.json",
    ".prepare_done", ".colmap_done", ".models_done", ".frames_done", ".georef_mode",
)
GENERATED_PATH_KEYS = {
    "OUTPUT_DIR", "GRID_OUTPUT_DIR", "LIDAR_WORKSPACE", "SFM_DIR", "GS_ROOT",
    "BLOCKS_DIR", "SPARSE_DIR", "RAW_SPARSE_DIR", "IMAGES_DIR", "MASKS_DIR",
    "PIPELINE_REPORT_WORKSPACE",
}


def input_paths(environ):
    paths = []
    for key, value in environ.items():
        if key in GENERATED_PATH_KEYS or not value:
            continue
        if key.endswith(("_DIR", "_FILE", "_PATH", "_ROOT", "_JSON", "_MODEL", "_POSITIONS", "_BIN")) \
                or key in {"VIDEO", "IMAGE_MASK", "GEOREF_GPX_FILE", "LIDAR_PLY", "LIDAR_COLMAP_GEOREF", "LIDAR_CLEAN_GEOREF"}:
            path = Path(value).expanduser()
            if path.exists() or path.is_symlink():
                paths.extend((path.absolute(), path.resolve()))
    return paths


def cleanup(workspace, final, *, protected=(), environ=None, grid_tile=False):
    workspace = Path(workspace).absolute()
    root = workspace.resolve()
    if workspace.is_symlink() or root in (Path("/"), Path.home(), Path(__file__).resolve().parents[3]):
        raise ValueError(f"Workspace interdit pour le nettoyage : {workspace}")
    final = Path(final)
    metadata = final.with_name(f"{final.stem}.metadata.json")
    if not final.is_file() or final.stat().st_size == 0 or not metadata.is_file():
        raise ValueError("Nettoyage refusé : résultat final ou métadonnées absents.")
    json.loads(metadata.read_text())
    environment = os.environ if environ is None else environ
    keep = {root / "logs", final.absolute(), final.resolve(), metadata.absolute(), metadata.resolve()}
    for path in (*protected, *input_paths(environment)):
        path = Path(path).expanduser()
        keep.update((path.absolute(), path.resolve()))
    # Un dossier d'entrée qui contient le workspace (ex. grille dans le dossier des images) ne protège pas son contenu.
    keep -= set(root.parents) | set(workspace.parents)

    def is_protected(path):
        return any(path == saved or saved in path.parents for saved in keep)

    names = ("run", "images", "metric_positions.txt", "tile.conf") if grid_tile else ARTIFACTS
    candidates = [root / name for name in names]
    # Dossier géoréférencement panoramax : <stem du splat>.georef (son nom dépend de EXPORT_SPLAT_NAME).
    if not grid_tile and final.absolute().parent == workspace:
        candidates.append(root / f"{final.stem}.georef")
    logs = root / "logs" / "artifacts"
    report = root / "logs" / "cleanup.json"
    if not logs.resolve().is_relative_to(root) or (root / "logs").is_symlink() or logs.is_symlink():
        raise ValueError("Le dossier de logs ne doit pas pointer vers un autre emplacement.")
    if report.is_symlink():
        raise ValueError("Le rapport de nettoyage ne doit pas être un lien symbolique.")
    if logs.exists():
        logs = logs.with_name(f"artifacts-{uuid.uuid4().hex}")
    removed = []

    def archive(path, in_logs=False):
        if path.is_symlink() or is_protected(path):
            return
        if path.is_dir():
            for child in path.iterdir():
                archive(child, in_logs or path.name == "logs")
        elif path.is_file() and (in_logs or path.suffix.lower() in (".log", ".out", ".err")
                                or path.name in ("pipeline_report.json", "density_report.json", "inputs.json")):
            target = logs / path.relative_to(root)
            if not target.resolve().is_relative_to(logs.resolve()):
                raise ValueError(f"Destination de log non sûre : {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)

    def remove(path):
        if is_protected(path):
            return
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            if not path.resolve().is_relative_to(root) or path.resolve() == root:
                raise ValueError(f"Suppression hors workspace refusée : {path}")
            for child in list(path.iterdir()):
                remove(child)
            if any(path.iterdir()):
                return
            path.rmdir()
        elif path.is_file():
            if not path.resolve().is_relative_to(root):
                raise ValueError(f"Suppression hors workspace refusée : {path}")
            path.unlink()
        else:
            return
        removed.append(str(path.relative_to(root)))

    for candidate in candidates:
        archive(candidate)
    for candidate in candidates:
        remove(candidate)
    (root / "logs").mkdir(exist_ok=True)
    report.write_text(json.dumps({
        "removed": removed, "archived_logs": str(logs.relative_to(root)),
    }, indent=2) + "\n")
    return removed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--final", type=Path, required=True)
    parser.add_argument("--protect", type=Path, action="append", default=[])
    parser.add_argument("--grid-tile", action="store_true")
    args = parser.parse_args()
    try:
        removed = cleanup(args.workspace, args.final, protected=args.protect, grid_tile=args.grid_tile)
    except (OSError, ValueError) as error:
        parser.exit(1, f"[ERREUR] Nettoyage des artefacts : {error}\n")
    print(f"[nettoyage] {len(removed)} intermédiaire(s) supprimé(s) ; résultats, logs et entrées conservés.")


if __name__ == "__main__":
    main()
