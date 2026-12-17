#!/usr/bin/env python3
"""Importe un modèle COLMAP existant (SFM_COLMAP_DIR) à la place du SfM.

Copie le modèle dans OUTPUT_DIR/sfm/sparse/0 après validation (fichiers, cohérence, images présentes dans
OUTPUT_DIR/images). Si le modèle porte un gauge.txt métrique, il est déjà géoréférencé : il est aussi copié dans
OUTPUT_DIR/georef/0 (georef_stats.json synthétique) et le marqueur .georef_reused évite le géoréférencement.
Affiche `georeferenced` ou `local` sur la dernière ligne de stdout.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from resume import validate_sparse  # noqa: E402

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
        if len(parts) >= 2 and parts[0] == "metric" and not raw.lstrip().startswith("#"):
            return parts[1] != "0"
    return False


def check_source(source):
    if not source.is_dir():
        raise SystemExit(f"[ERREUR] SFM_COLMAP_DIR introuvable : {source}")
    missing = [name for name in REQUIRED if not (source / name).is_file()]
    if missing:
        blocks = sorted(path.name for path in source.glob("block_*") if path.is_dir())
        hint = (f" Le dossier contient des blocs ({', '.join(blocks[:3])}…) : indiquer un seul bloc."
                if blocks else "")
        raise SystemExit(f"[ERREUR] SFM_COLMAP_DIR incomplet ({', '.join(missing)} absent).{hint}")


def copy_model(source, destination):
    destination.mkdir(parents=True, exist_ok=True)
    for name in REQUIRED + OPTIONAL:
        if (source / name).is_file():
            shutil.copy2(source / name, destination / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    source, out = args.source.resolve(), args.output_dir.resolve()
    check_source(source)
    sfm_model, georef, marker = out / "sfm" / "sparse" / "0", out / "georef" / "0", out / MARKER
    digest = fingerprint(source)
    georeferenced = gauge_is_metric(source)
    state = json.loads(marker.read_text()) if marker.is_file() else None
    if state is None and (out / "sfm").exists():
        raise SystemExit(f"[ERREUR] {out / 'sfm'} existe déjà sans SFM_COLMAP_DIR : choisir un nouvel OUTPUT_DIR.")
    if state is not None and state["sha256"] != digest:
        raise SystemExit("[ERREUR] SFM_COLMAP_DIR a changé depuis le premier calcul : choisir un nouvel OUTPUT_DIR.")
    try:
        validate_sparse(source, out / "images")
    except ValueError as exc:
        raise SystemExit(f"[ERREUR] SFM_COLMAP_DIR invalide : {exc}")
    out.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"source": str(source), "sha256": digest, "georeferenced": georeferenced}) + "\n")
    if not all((sfm_model / name).is_file() for name in REQUIRED):
        copy_model(source, sfm_model)
    if georeferenced:
        if not all((georef / name).is_file() for name in REQUIRED):
            copy_model(source, georef)
        georef.mkdir(parents=True, exist_ok=True)
        (georef / "georef_stats.json").write_text(json.dumps(
            {"status": "georeferenced", "mode": "reuse", "source": str(source)}, indent=2) + "\n")
        (out / ".georef_reused").write_text(digest + "\n")
        (out / ".georef_mode").write_text("reuse\n")
    print(f"[sfm-colmap] Modèle importé depuis {source} ({'géoréférencé' if georeferenced else 'non géoréférencé'}).")
    print("georeferenced" if georeferenced else "local")


if __name__ == "__main__":
    main()
