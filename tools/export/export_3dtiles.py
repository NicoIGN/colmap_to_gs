#!/usr/bin/env python3
"""Convert a local-ENU .splat file into a georeferenced 3D Tiles tileset."""

import argparse
from collections import namedtuple
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DEFAULT_CONVERTER_ROOT = ROOT.parent / "3dtiles"

from tools.export.filter_splat_by_bbox import enu_to_projected_function  # noqa: E402

C0 = 0.28209479177387814
CHUNK_SPLATS = 250_000
INF = float("inf")
Tile = namedtuple("Tile", "path bounds project")
SPLAT_DTYPE = np.dtype(
    [
        ("position", "<f4", (3,)),
        ("scale", "<f4", (3,)),
        ("rgba", "u1", (4,)),
        ("rotation", "u1", (4,)),
    ]
)
PLY_DTYPE = np.dtype(
    [
        ("x", "<f4"),
        ("y", "<f4"),
        ("z", "<f4"),
        ("f_dc_0", "<f4"),
        ("f_dc_1", "<f4"),
        ("f_dc_2", "<f4"),
        ("opacity", "<f4"),
        ("scale_0", "<f4"),
        ("scale_1", "<f4"),
        ("scale_2", "<f4"),
        ("rot_0", "<f4"),
        ("rot_1", "<f4"),
        ("rot_2", "<f4"),
        ("rot_3", "<f4"),
    ]
)
PLY_HEADER = b"""ply
format binary_little_endian 1.0
comment offsetx=0
comment offsety=0
comment offsetz=0
element vertex {count}
property float x
property float y
property float z
property float f_dc_0
property float f_dc_1
property float f_dc_2
property float opacity
property float scale_0
property float scale_1
property float scale_2
property float rot_0
property float rot_1
property float rot_2
property float rot_3
end_header
"""


def read_georeference(path, model=None):
    with path.open(encoding="utf-8") as stream:
        metadata = json.load(stream)

    reference = metadata.get("output_reference")
    if reference is None and isinstance(metadata.get("models"), list):
        models = [
            item
            for item in metadata["models"]
            if isinstance(item, dict)
            and item.get("status") != "failed"
            and item.get("stats_file")
        ]
        if model is not None:
            models = [item for item in models if item.get("model") == model]
            if not models:
                raise ValueError(f"Modèle absent du résumé ou en échec : {model}")
        elif len(models) != 1:
            choices = ", ".join(str(item.get("model")) for item in models)
            raise ValueError(
                "Le résumé contient plusieurs modèles ; choisir explicitement "
                f"avec --model. Modèles disponibles : {choices or 'aucun'}."
            )
        if len(models) != 1:
            raise ValueError("Impossible de déterminer un modèle unique.")

        model_record = models[0]
        stats_path = Path(model_record["stats_file"]).expanduser()
        if not stats_path.is_absolute():
            stats_path = path.parent / stats_path
        if not stats_path.is_file():
            model_path = Path(str(model_record.get("model", ".")))
            stats_path = path.parent / model_path / "georef_stats.json"
        if not stats_path.is_file():
            raise ValueError(
                "Fichier georef_stats.json introuvable pour le modèle "
                f"{model_record.get('model')}: {stats_path}"
            )
        with stats_path.open(encoding="utf-8") as stream:
            metadata = json.load(stream)
        reference = metadata.get("output_reference")

    if not isinstance(reference, dict) or reference.get("type") != "local_ENU":
        raise ValueError(
            "Le rapport de géoréférencement doit décrire un repère local_ENU."
        )
    if reference.get("axes") != ["East", "North", "Up"]:
        raise ValueError("Le repère attendu doit avoir les axes East, North, Up.")
    if reference.get("units") not in ("meters", "m"):
        raise ValueError("Le repère local_ENU doit être exprimé en mètres.")

    origin = reference.get("origin_lat_lon_height")
    if not isinstance(origin, list) or len(origin) != 3:
        raise ValueError("origin_lat_lon_height doit contenir [latitude, longitude, hauteur].")

    try:
        latitude, longitude, height = (float(value) for value in origin)
    except (TypeError, ValueError) as exc:
        raise ValueError("Origine géographique invalide.") from exc
    if not all(math.isfinite(value) for value in (latitude, longitude, height)):
        raise ValueError("L'origine géographique doit contenir des valeurs finies.")
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Latitude ou longitude hors limites.")

    return latitude, longitude, height


def load_tiles(directory):
    """Dalles d'un dossier (.splat + .metadata.json) : chemin, bornes propres et projection ENU -> CRS."""
    splats = sorted(directory.glob("*.splat"))
    if not splats:
        raise ValueError(f"Aucun fichier .splat dans {directory}.")
    records = []
    for splat in splats:
        metadata_path = splat.with_name(f"{splat.stem}.metadata.json")
        if not metadata_path.is_file():
            raise ValueError(f"metadata.json absent pour {splat.name}.")
        origin = read_georeference(metadata_path)
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        bbox = (metadata.get("filter") or {}).get("bbox")
        records.append((splat, origin, metadata["output_reference"], bbox))

    if len({record[1] for record in records}) != 1:
        raise ValueError("Les dalles n'ont pas la même origine géographique : fusion impossible.")
    bounds = owned_bounds([record[3] for record in records])
    tiles = []
    for (splat, _, reference, _), tile_bounds in zip(records, bounds):
        project = None
        if tile_bounds is not None:
            epsg = (reference.get("origin_projected") or {}).get("epsg")
            if not epsg:
                raise ValueError(f"{splat.name} : EPSG du CRS projeté absent du metadata.json.")
            project = enu_to_projected_function(reference, int(epsg))
        tiles.append(Tile(splat, tile_bounds, project))
    return tiles, records[0][1]


def owned_bounds(boxes):
    """Part de chaque dalle : coupée à mi-chemin de chaque recouvrement avec ses voisines.

    boxes : emprises (xmin, ymin, xmax, ymax) des dalles dans le CRS projeté, ou None partout (pas de découpage).
    Les dalles d'une grille régulière se partagent ainsi les recouvrements sans doublon ni trou.
    """
    if all(box is None for box in boxes):
        return [None] * len(boxes)
    if any(box is None for box in boxes):
        raise ValueError("filter.bbox absent pour certaines dalles seulement : recouvrements impossibles à traiter.")
    bounds = []
    for index, (x0, y0, x1, y1) in enumerate(boxes):
        lo_x, lo_y, hi_x, hi_y = -INF, -INF, INF, INF
        for other, (cx0, cy0, cx1, cy1) in enumerate(boxes):
            if other == index:
                continue
            y_overlap = min(y1, cy1) - max(y0, cy0) > 0
            x_overlap = min(x1, cx1) - max(x0, cx0) > 0
            if y_overlap and cx0 < x0 < cx1 < x1:
                lo_x = max(lo_x, (x0 + cx1) / 2)
            if y_overlap and x0 < cx0 < x1 < cx1:
                hi_x = min(hi_x, (cx0 + x1) / 2)
            if x_overlap and cy0 < y0 < cy1 < y1:
                lo_y = max(lo_y, (y0 + cy1) / 2)
            if x_overlap and y0 < cy0 < y1 < cy1:
                hi_y = min(hi_y, (cy0 + y1) / 2)
        bounds.append((lo_x, lo_y, hi_x, hi_y))
    return bounds


def owned_mask(points, bounds):
    """Splats dont le centre projeté est dans la part de la dalle (intervalle semi-ouvert)."""
    x, y = points[:, 0], points[:, 1]
    lo_x, lo_y, hi_x, hi_y = bounds
    return (x >= lo_x) & (x < hi_x) & (y >= lo_y) & (y < hi_y)


def iter_splat_chunks(source):
    size = source.stat().st_size
    if size == 0 or size % SPLAT_DTYPE.itemsize:
        raise ValueError(
            f"Fichier .splat invalide: {size} octets, "
            f"chaque splat doit occuper {SPLAT_DTYPE.itemsize} octets."
        )

    count = size // SPLAT_DTYPE.itemsize
    splats = np.memmap(source, dtype=SPLAT_DTYPE, mode="r", shape=(count,))
    for start in range(0, count, CHUNK_SPLATS):
        yield validate_splat_chunk(splats[start : start + CHUNK_SPLATS])


def validate_splat_chunk(raw):
    scales = raw["scale"].astype(np.float64)
    quaternions = (raw["rotation"].astype(np.float64) - 128.0) / 128.0
    if not np.isfinite(raw["position"]).all():
        raise ValueError("Le fichier .splat contient des positions non finies.")
    if not np.isfinite(scales).all() or np.any(scales <= 0):
        raise ValueError("Le fichier .splat contient des échelles invalides.")
    if np.any(np.linalg.norm(quaternions, axis=1) < 1e-8):
        raise ValueError("Le fichier .splat contient un quaternion nul.")
    return raw


def splat_to_ply_records(raw):
    result = np.empty(len(raw), dtype=PLY_DTYPE)
    positions = raw["position"]
    scales = raw["scale"].astype(np.float64)
    quaternions = (raw["rotation"].astype(np.float64) - 128.0) / 128.0
    quaternion_norms = np.linalg.norm(quaternions, axis=1)

    result["x"], result["y"], result["z"] = positions.T
    result["f_dc_0"], result["f_dc_1"], result["f_dc_2"] = (
        (raw["rgba"][:, :3].astype(np.float64) / 255.0 - 0.5) / C0
    ).T
    alpha = np.clip(raw["rgba"][:, 3].astype(np.float64) / 255.0, 1e-6, 1 - 1e-6)
    result["opacity"] = np.log(alpha / (1.0 - alpha))
    result["scale_0"], result["scale_1"], result["scale_2"] = np.log(scales).T
    result["rot_0"], result["rot_1"], result["rot_2"], result["rot_3"] = (
        quaternions / quaternion_norms[:, None]
    ).T
    return result


def write_ply_body(tiles, destination):
    """Écrit les splats retenus de chaque dalle (sans en-tête) ; renvoie leur nombre."""
    count = 0
    with destination.open("wb") as stream:
        for tile in tiles:
            for raw in iter_splat_chunks(tile.path):
                if tile.bounds is not None:
                    centers = tile.project(raw["position"].astype(np.float64))
                    raw = raw[owned_mask(centers, tile.bounds)]
                if not len(raw):
                    continue
                result = splat_to_ply_records(raw)
                stream.write(result.tobytes())
                count += len(result)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Fichier .splat en repère local ENU, ou dossier de .splat avec leur metadata.json (dalles grille)",
    )
    parser.add_argument(
        "--georef-summary",
        type=Path,
        help="georef_summary.json ; défaut : georef/georef_summary.json ou georef_summary.json à côté du .splat (fichier seulement)",
    )
    parser.add_argument(
        "--model",
        help="Modèle du résumé à utiliser (requis si le rapport en contient plusieurs ; fichier seulement)",
    )
    parser.add_argument("--output-dir", required=True, type=Path, help="Dossier de sortie 3D Tiles")
    parser.add_argument(
        "--converter",
        default=None,
        help="Commande du convertisseur installé dans le PATH (remplace PLY_3DTILES_CONVERTER_ROOT)",
    )
    parser.add_argument("--overwrite", action="store_true", help="Autorise le convertisseur à remplacer le dossier de sortie")
    parser.add_argument("--no-open-inspector", action="store_true", help="N'ouvre pas le visualiseur après la conversion")
    parser.add_argument("--sampling-rate-per-level", type=float, default=0.5, help="Taux de simplification des splats entre les niveaux LOD")
    parser.add_argument(
        "--leaf-limit",
        type=int,
        default=1000000,
        help="Nombre cible de splats par tuile terminale (défaut : 1000000)",
    )
    parser.add_argument(
        "--max-depth",
        default="3",
        help="Profondeur maximale de l'arbre 3D Tiles (défaut : 3)",
    )
    parser.add_argument(
        "--tile-refinement",
        default="4",
        help="Nombre cible de tuiles au premier niveau (défaut : 4)",
    )
    args = parser.parse_args()


    source = args.input.expanduser().resolve()
    output_dir = args.output_dir.expanduser().resolve()
    if output_dir.exists() and not args.overwrite:
        parser.error(f"Le dossier de sortie existe déjà : {output_dir} (utiliser --overwrite pour le remplacer)")

    if args.converter is not None:
        converter = [shutil.which(args.converter)]
        if converter[0] is None:
            parser.error(f"Convertisseur introuvable : {args.converter}.")
    else:
        converter_root = Path(os.environ.get("PLY_3DTILES_CONVERTER_ROOT") or DEFAULT_CONVERTER_ROOT).expanduser()
        entry = converter_root / "bin" / "3dgs-ply-3dtiles-converter.js"
        node = shutil.which("node")
        if node is None or not entry.is_file():
            parser.error(
                f"Convertisseur 3D Tiles introuvable : {entry}. "
                "Lancer install/3dtiles/install_3dtiles.sh ou définir PLY_3DTILES_CONVERTER_ROOT."
            )
        converter = [node, str(entry)]

    try:
        if source.is_dir():
            if args.georef_summary is not None or args.model is not None:
                parser.error("--georef-summary et --model ne s'utilisent pas avec un dossier : chaque metadata.json porte son repère.")
            tiles, (latitude, longitude, height) = load_tiles(source)
        else:
            if not source.is_file():
                parser.error(f"Fichier .splat introuvable : {source}")
            if source.suffix.lower() != ".splat":
                parser.error("Le fichier d'entrée doit avoir l'extension .splat ou être un dossier.")
            if args.georef_summary is not None:
                georef_path = args.georef_summary.expanduser().resolve()
            else:
                candidates = [source.parent / "georef" / "georef_summary.json", source.parent / "georef_summary.json"]
                georef_path = next((path for path in candidates if path.is_file()), candidates[0])
            if not georef_path.is_file():
                parser.error(f"Fichier de géoréférencement introuvable : {georef_path}")
            latitude, longitude, height = read_georeference(georef_path, args.model)
            tiles = [Tile(source, None, None)]
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        parser.error(str(exc))

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="splat-to-3dtiles-") as temporary_dir:
        ply_path = Path(temporary_dir) / "scene.ply"
        body_path = Path(temporary_dir) / "body.bin"
        try:
            count = write_ply_body(tiles, body_path)
            if count == 0:
                parser.error("Aucun splat à convertir après suppression des recouvrements.")
            with ply_path.open("wb") as stream:
                stream.write(PLY_HEADER.replace(b"{count}", str(count).encode("ascii")))
                with body_path.open("rb") as body:
                    shutil.copyfileobj(body, stream)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        finally:
            body_path.unlink(missing_ok=True)
        
        command = [
            *converter,
            str(ply_path),
            str(output_dir),
            "--coordinate",
            json.dumps([latitude, longitude, height], separators=(",", ":")),
            "--sampling-rate-per-level",
            str(args.sampling_rate_per_level),
            "--leaf-limit",
            str(args.leaf_limit),
            "--max-depth",
            str(args.max_depth),
            "--tile-refinement",
            str(args.tile_refinement),
        ]

        if args.no_open_inspector:
            command.append("--no-open-inspector")
        try:
            subprocess.run(command, check=True)
        except subprocess.CalledProcessError as exc:
            parser.exit(exc.returncode, f"Erreur: échec du convertisseur 3D Tiles.\n")
        except OSError as exc:
            parser.error(f"Impossible de lancer le convertisseur : {exc}")

    tileset = output_dir / "tileset.json"
    if not tileset.is_file():
        parser.error(f"Le convertisseur n'a pas produit {tileset}.")
    print(f"Tileset créé : {tileset}")


if __name__ == "__main__":
    main()
