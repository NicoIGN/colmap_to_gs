#!/usr/bin/env python3
"""Résume les pipeline_report.json : temps total, temps par stage, temps moyen par image.

Usage : python tools/export/summarize_pipeline_reports.py [<fichier_ou_dossier> ...] [--num-images N] [--grid-dir GRID_OUTPUT_DIR]

Les dossiers sont parcourus récursivement. Les runs sont dédupliqués par identifiant
(les rapports consolidés de grille répètent des runs). Le temps total additionne les
runs racines uniquement : un parent inclut déjà le temps de ses enfants.
Les phases sont regroupées par étape, en déduisant les chevauchements parent-enfant.
Les phases anciennes ou mixtes sans ventilation possible restent « Non ventilé ».
"""
import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

TILE_ID = re.compile(r"tile_\d{3}_\d{3}")
STAGES = ("Prétraitement", "Masques (SAM3 ou autre)", "SfM",
          "Entraînement 3DGS", "Post-traitement / export", "Non ventilé")


def stage_category(name):
    name = name.lower()
    if name in ("masques sfm / entraînement", "masques et reconstruction sfm",
                "reconstruction sfm, découpage colmap et entraînement des blocs"):
        return "Non ventilé"
    if "masque" in name and ("génération" in name or "calcul des masques" in name
                             or name == "masques d'entraînement"):
        return "Masques (SAM3 ou autre)"
    if name.startswith(("entraînement ", "training ")):
        return "Entraînement 3DGS"
    if name.startswith(("fusion ", "référence géographique", "copie des références",
                        "nettoyage du splat", "recalage du splat")):
        return "Post-traitement / export"
    if name.startswith(("production colmap", "reconstruction sfm", "densification mvs",
                        "sélection des modèles sfm", "découpage colmap",
                        "filtrage de densité", "enrichissement sol",
                        "recalage et enrichissement colmap", "recalage colmap",
                        "enrichissement colmap", "export et validation du modèle colmap")):
        return "SfM"
    if name.startswith(("initialisation", "sélection des images", "géoréférencement",
                        "extraction des images", "téléchargement", "validation",
                        "préparation des entrées", "vérification", "nettoyage sfm",
                        "nettoyage des sorties", "récupération ou réutilisation",
                        "soumission slurm")):
        return "Prétraitement"
    return "Non ventilé"


def summarize_stages(runs):
    """Répartit les phases en retirant de chaque parent le temps de ses enfants directs."""
    children = defaultdict(list)
    missing_intervals = set()
    for run in runs:
        parent = run.get("parent_id")
        if parent:
            if run.get("started_epoch") is None or run.get("duration_seconds") is None:
                missing_intervals.add(parent)
            else:
                children[parent].append(
                    (run["started_epoch"], run["started_epoch"] + run["duration_seconds"]))
    stages = {name: [0.0, 0] for name in STAGES}
    for run in runs:
        if run.get("duration_seconds") is None:
            continue
        phase_names = {phase["name"].lower() for phase in run.get("phases", [])}
        legacy_unmasked = (
            run.get("pipeline") == "images_to_colmap"
            and not phase_names.intersection({
                "reconstruction sfm", "masques sfm / entraînement",
                "masques et reconstruction sfm",
            })
        )
        for phase in run.get("phases", []):
            duration = phase.get("duration_seconds")
            if duration is None:
                continue
            start = phase.get("started_epoch")
            if start is None and children[run["id"]]:
                missing_intervals.add(run["id"])
            if start is not None:
                end = start + duration
                intervals = sorted((max(start, a), min(end, b))
                                   for a, b in children[run["id"]]
                                   if a < end and b > start)
                covered = 0.0
                last = start
                for a, b in intervals:
                    covered += max(0.0, b - max(a, last))
                    last = max(last, b)
                duration = max(0.0, duration - covered)
            if duration:
                category = ("Non ventilé" if legacy_unmasked
                            and phase["name"].lower() == "sélection des images"
                            else stage_category(phase["name"]))
                stages[category][0] += duration
                stages[category][1] += 1
    return stages, bool(missing_intervals & {run["id"] for run in runs})


def find_reports(paths):
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            yield from sorted(path.rglob("*pipeline_report.json"))
        elif path.is_file():
            yield path
        else:
            raise SystemExit(f"Chemin introuvable : {raw}")


def load_reports(paths):
    return [(report, json.loads(report.read_text())) for report in find_reports(paths)]


def load_runs(reports):
    runs = {}
    for _, data in reports:
        for run in data.get("runs", []):
            runs.setdefault(run["id"], run)
    return list(runs.values())


def tile_total_times(reports):
    """Calcule le temps total de chaque dalle, sans double comptage des runs."""
    tile_runs = defaultdict(dict)

    for report, data in reports:
        tile = data.get("tile")

        # Fallback : récupérer l'identifiant depuis le chemin du rapport.
        if not tile:
            match = TILE_ID.search(str(report))
            if match:
                tile = match.group(0)

        if not tile:
            continue

        for run in data.get("runs", []):
            if run.get("parent_id"):
                continue

            duration = run.get("duration_seconds")
            if duration is None:
                continue

            tile_runs[tile].setdefault(run["id"], duration)

    return {
        tile: sum(runs.values())
        for tile, runs in sorted(tile_runs.items())
    }

def count_images(reports):
    """Compte les images sans double comptage.

    Un rapport consolidé de dalle (champ `tile`) fait foi pour sa dalle. Un rapport brut
    dont les runs racines sont déjà couverts par un consolidé est ignoré. Par unité, on
    prend la plus grande valeur `selected_images` parmi ses runs racines (un resume ou
    un redo répète les mêmes images).
    """
    covered = {run["id"] for _, data in reports if data.get("tile")
               for run in data.get("runs", []) if not run.get("parent_id")}
    units = {}
    for report, data in reports:
        roots = [run for run in data.get("runs", []) if not run.get("parent_id")]
        if data.get("tile"):
            key = ("tile", data["tile"])
        elif roots and all(run["id"] in covered for run in roots):
            continue
        else:
            key = ("file", str(report))
        for run in roots:
            count = (run.get("statistics") or {}).get("selected_images") or 0
            units[key] = max(units.get(key, 0), count)
    total = sum(units.values())
    return total or None


def fmt(seconds):
    if seconds is None:
        return "-"
    hours, rest = divmod(int(round(seconds)), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h{minutes:02d}m{secs:02d}s" if hours else f"{minutes}m{secs:02d}s"


def grid_progress(grid_dir):
    """Avancement d'un calcul grid à partir de manifest.json, splats/, work/*/tile.log et logs/grid.log.

    Une dalle vide n'a pas de journal de dalle exploitable dans grid.log (elle y est notée OK) : son
    statut vient de work/<dalle>/tile.log, où grid_run.sh écrit le WARN ou le SKIP.
    """
    grid_dir = Path(grid_dir)
    manifest = grid_dir / "manifest.json"
    if not manifest.is_file():
        raise SystemExit(f"manifest.json absent : {manifest}")
    ids = [tile["id"] for tile in json.loads(manifest.read_text())["tiles"]]

    exported = set()
    for splat in (grid_dir / "splats").glob("*.splat"):
        match = TILE_ID.search(splat.name)
        if match:
            exported.add(match.group(0))

    empty_images, empty_splat = set(), set()
    for tile_id in ids:
        log = grid_dir / "work" / tile_id / "tile.log"
        text = log.read_text(errors="replace") if log.is_file() else ""
        if f"[WARN] {tile_id} : aucune image" in text:
            empty_images.add(tile_id)
        if f"[SKIP] {tile_id} : aucun splat" in text:
            empty_splat.add(tile_id)

    last_status = {}
    grid_log = grid_dir / "logs" / "grid.log"
    if grid_log.is_file():
        for line in grid_log.read_text(errors="replace").splitlines():
            match = re.match(r"\[END\] (tile_\d{3}_\d{3}) : (OK|ÉCHEC)", line)
            if match:
                last_status[match.group(1)] = match.group(2)

    exported &= set(ids)
    empty = (empty_images | empty_splat) - exported
    failed = {i for i, status in last_status.items() if status == "ÉCHEC"} - exported - empty
    remaining = [i for i in ids if i not in exported and i not in empty]
    return {
        "total": len(ids), "exported": len(exported),
        "empty_images": len(empty_images - exported), "empty_splat": len(empty_splat - exported - empty_images),
        "empty": len(empty), "remaining": len(remaining),
        "failed": len(failed & set(remaining)), "not_started": len(remaining) - len(failed & set(remaining)),
    }


def print_grid_progress(progress):
    print("Avancement grid :")
    print(f"  Dalles totales (manifest) : {progress['total']}")
    print(f"  Calculées (splat exporté) : {progress['exported']}")
    print(f"  Ignorées car vides : {progress['empty']} "
          f"(sans image : {progress['empty_images']}, splat vide après découpage : {progress['empty_splat']})")
    print(f"  Restantes : {progress['remaining']} "
          f"(en échec : {progress['failed']}, non calculées : {progress['not_started']})")
    print()


def dir_volume(path, pattern):
    """Nombre et taille (octets) des fichiers `pattern` sous `path`, parcours récursif."""
    root = Path(path)
    if not root.is_dir():
        raise SystemExit(f"Dossier introuvable : {path}")
    sizes = [file.stat().st_size for file in root.rglob(pattern) if file.is_file()]
    return len(sizes), sum(sizes)


def gib(size):
    return size / 1024 ** 3


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", help="pipeline_report.json ou dossiers à parcourir")
    parser.add_argument("--num-images", type=int, help="nombre d'images si absent des statistiques")
    parser.add_argument("--grid-dir", help="GRID_OUTPUT_DIR : ajoute l'avancement des dalles (manifest, logs/grid.log)")
    parser.add_argument("--image-dir", help="dossier des images d'entrée : volume en E/S (fichiers *)")
    parser.add_argument("--splat-dir", help="dossier des .splat de sortie : volume en E/S (fichiers *.splat)")
    args = parser.parse_args()
    if not args.paths and not args.grid_dir:
        parser.error("indiquer des rapports ou --grid-dir")

    if args.grid_dir:
        print_grid_progress(grid_progress(args.grid_dir))
        if not args.paths:
            args.paths = [args.grid_dir]
            if not any(find_reports(args.paths)):
                return

    reports = load_reports(args.paths)
    runs = load_runs(reports)
    if not runs:
        raise SystemExit("Aucun run trouvé.")
    finished = [r for r in runs if r.get("duration_seconds") is not None]
    roots = [r for r in finished if not r.get("parent_id")]
    total = sum(r["duration_seconds"] for r in roots)

    stages, missing_intervals = summarize_stages(finished)

    images = count_images(reports) or args.num_images
    failed = sum(1 for r in runs if r.get("status") == "failed")
    running = sum(1 for r in runs if r.get("status") == "running")

    print(f"Runs : {len(runs)} (racines terminées : {len(roots)}, échecs : {failed}, en cours : {running})")
    print(f"Images : {images if images else 'inconnu (utiliser --num-images)'}")
    print(f"Temps total (runs racines) : {fmt(total)} ({total:.0f} s)")

    # Temps total par dalle
    tile_times = tile_total_times(reports)

    if tile_times:
        durations = list(tile_times.values())

        print()
        print(f"Temps total par dalle ({len(tile_times)} dalles) :")
        #print(f"{'Dalle':<20}{'Temps total':>15}")
        #for tile, duration in sorted(tile_times.items()):
        #    print(f"{tile:<20}{fmt(duration):>15}")

        print()
        print(f"Temps de la dalle la plus longue  : {fmt(max(durations))} ({max(durations):.1f} s)")
        print(f"Temps moyen par dalle   : {fmt(mean(durations))} ({mean(durations):.1f} s)")
        print(f"Temps médian par dalle  : {fmt(median(durations))} ({median(durations):.1f} s)")

    if images:
        print(f"Temps moyen par image : {fmt(total / images)} ({total / images:.1f} s)")
    print()
    stage_total = sum(seconds for seconds, _ in stages.values())
    print(f"{'Stage':<32}{'Phases':>11}{'Total':>14}{'% total':>9}{'s/image':>10}")
    for name, (seconds, count) in stages.items():
        if name == "Non ventilé" and not count:
            continue
        share = 100 * seconds / stage_total if stage_total else 0
        per_image = f"{seconds / images:.2f}" if images else "-"
        print(f"{name:<32}{count:>11}{fmt(seconds):>14}{share:>8.1f}%{per_image:>10}")
    print(f"{'Somme des stages':<32}{'':>11}{fmt(stage_total):>14}{100.0 if stage_total else 0:>8.1f}%")
    print()
    print("Les runs terminés enfants sont déduits de leurs phases parentes lorsqu'ils se chevauchent.")
    print("Les phases parallèles restent additionnées ; leur somme peut dépasser le temps écoulé.")
    if missing_intervals:
        print("Attention : horodatage manquant ; certains chevauchements ne peuvent pas être déduits.")
    if stages["Non ventilé"][1]:
        print("Non ventilé : phases inconnues ou anciennes phases regroupant plusieurs étapes ;")
        print("ces durées ne permettent pas de distinguer les étapes concernées.")

    if args.image_dir or args.splat_dir:
        print()
        print("Volumes d'E/S :")
        if args.image_dir:
            count, size = dir_volume(args.image_dir, "*")
            print(f"  Entrées ({count} fichiers) : {gib(size):.2f} Gio")
            io_in = size
        if args.splat_dir:
            count, size = dir_volume(args.splat_dir, "*.splat")
            print(f"  Sorties .splat ({count} fichiers) : {gib(size):.2f} Gio")
            io_out = size


if __name__ == "__main__":
    main()
