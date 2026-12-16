#!/usr/bin/env python3
"""Concurrent-safe phase timing reports for local pipelines and Slurm jobs."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import time
import uuid


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="milliseconds")


METRIC = re.compile(r"\b([A-Za-z_][\w]*)=(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)(?![\w.])")
STEP = re.compile(r"\b(?:étape|step)\s+(\d+)\s*/\s*(\d+)", re.IGNORECASE)
SPLATS = re.compile(r"\bsplats\s+(\d+)\b")


def training_metrics(log, done=None):
    """Dernières métriques de convergence (ligne `rgb_loss=...`) et nombre d'itérations d'un train.log."""
    last = None
    with log.open(errors="replace") as stream:
        for line in stream:
            for part in line.replace("\r", "\n").split("\n"):
                if "rgb_loss=" in part:
                    last = part
    if last is None:
        return None
    result = {key: float(value) for key, value in METRIC.findall(last)}
    result = {key: value for key, value in result.items() if math.isfinite(value)}
    step = STEP.search(last)
    splats = SPLATS.search(last)
    if splats:
        result["splats"] = int(splats.group(1))
    if step:
        result["iterations"] = int(step.group(1))
        result["total_iterations"] = int(step.group(2))
    elif done is not None and done.is_file():
        match = re.search(r"^iterations=(\d+)$", done.read_text(), re.MULTILINE)
        if match:
            result["iterations"] = int(match.group(1))
    return result


def counters(workspace):
    stats = {}
    inputs = workspace/"inputs.json"
    if inputs.is_file():
        data = json.loads(inputs.read_text())
        if isinstance(data.get("images"), list):
            stats["selected_images"] = len(data["images"])
    manifests = [workspace/"blocks/manifest.json"]
    manifests.extend(sorted(workspace.glob("panoramax/sfm/blocks-*/manifest.json")))
    for manifest in manifests:
        if manifest.is_file():
            try:
                stats["blocks"] = len(json.loads(manifest.read_text())["blocks"])
            except json.JSONDecodeError as error:
                message = f"Manifeste de découpage incomplet : {manifest} ({error})"
                print(f"[AVERTISSEMENT] {message}", file=sys.stderr)
                stats.setdefault("artifact_errors", []).append(message)
    panorama_summary = workspace/"panoramax/summary.json"
    if panorama_summary.is_file():
        summary = json.loads(panorama_summary.read_text())
        if "selected" in summary:
            stats["selected_images"] = summary["selected"]
    for path in sorted(workspace.glob("*.splat")):
        if path.stat().st_size % 32 == 0:
            stats.setdefault("splats", {})[path.name] = {
                "count": path.stat().st_size//32, "size_bytes": path.stat().st_size}
    laz = workspace/"lidar/lidar.laz"
    if laz.is_file():
        stats["lidar_size_bytes"] = laz.stat().st_size
        manifest = laz.with_suffix(".laz.json")
        if manifest.is_file():
            data = json.loads(manifest.read_text())
            if "points" in data:
                stats["lidar_points"] = data["points"]
    models = [workspace/"colmap_lidar", workspace/"sfm/sparse/0"]
    models.extend(sorted(workspace.glob("panoramax/sfm/sparse/0")))
    for model in models:
        points = model/"points3D.bin"
        if points.is_file():
            with points.open("rb") as stream:
                header = stream.read(8)
            if len(header) == 8:
                stats.setdefault("sparse_points", {})[str(model.relative_to(workspace))] = (
                    struct.unpack("<Q", header)[0])
    logs = [path for pattern in ("gs/*/train.log", "gs-nerfstudio/*/train.log",
                                 "logs/artifacts*/gs/*/train.log", "logs/artifacts*/gs-nerfstudio/*/train.log")
            for path in sorted(workspace.glob(pattern))]
    for log in reversed(logs):
        try:
            metrics = training_metrics(log, log.with_name(".train_done"))
        except (OSError, ValueError):
            continue
        if metrics:
            stats.setdefault("training", {})[log.parent.name] = metrics
    georef_stats = workspace/"georef/0/georef_stats.json"
    if georef_stats.is_file():
        data = json.loads(georef_stats.read_text())
        stats["georef"] = {key: data[key] for key in (
            "status", "mode", "alignment", "metric_frame", "fallback_applied", "shift_m", "rmse_m", "inlier_count", "position_count")
            if key in data}
    return stats


def update(workspace, action, *, name=None, run_id=None, phase=None, code=0,
           parent=None, statistics=None):
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    path = workspace/"pipeline_report.json"
    now = time.time()
    with (workspace/".pipeline_report.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        report = json.loads(path.read_text()) if path.is_file() else {
            "schema_version": 1, "timezone": "UTC", "runs": []}
        if action == "start":
            run_id = uuid.uuid4().hex
            run = {"id": run_id, "pipeline": name, "parent_id": parent or None,
                   "started_at": timestamp(now), "started_epoch": now,
                   "finished_at": None, "duration_seconds": None, "status": "running",
                   "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
                   "slurm_array_task_id": os.environ.get("SLURM_ARRAY_TASK_ID"),
                   "phases": []}
            report["runs"].append(run)
        else:
            run = next((r for r in report["runs"] if r["id"] == run_id), None)
            if run is None:
                raise ValueError(f"Run inconnu : {run_id}")
            if run["status"] != "running":
                raise ValueError(f"Run déjà terminé : {run_id}")
            if run["phases"] and run["phases"][-1]["status"] == "running":
                previous = run["phases"][-1]
                previous.update(finished_at=timestamp(now),
                                duration_seconds=max(0., now-previous["started_epoch"]),
                                status="failed" if action == "finish" and code else "completed")
                if action == "finish":
                    previous["exit_code"] = code
            if action == "phase":
                run["phases"].append({"name": phase, "started_at": timestamp(now),
                                      "started_epoch": now, "finished_at": None,
                                      "duration_seconds": None, "status": "running"})
            elif action == "finish":
                run.update(finished_at=timestamp(now), duration_seconds=max(
                    0., now-run["started_epoch"]), exit_code=code,
                    status="failed" if code else "completed")
                run["statistics"] = counters(workspace)
                if statistics is not None:
                    run["statistics"].update(statistics)
        starts = [r["started_epoch"] for r in report["runs"]]
        report["started_at"] = timestamp(min(starts))
        report["updated_at"] = timestamp(now)
        report["finished_at"] = None if any(r["status"] == "running" for r in report["runs"]) else timestamp(now)
        report["history_span_seconds"] = max(0., now-min(starts))
        fd, temporary = tempfile.mkstemp(prefix=".pipeline_report.", dir=workspace)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(report, stream, indent=2, allow_nan=False)
                stream.write("\n")
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
    return run_id


def merge_grid_reports(tile, output, *, allow_missing=False):
    tile, output = Path(tile), Path(output)
    roots = sorted((tile / "logs").glob("artifacts*/run")) + [tile / "run"]
    sources = []
    for root in roots:
        sources.extend((path, str(Path("run") / path.parent.relative_to(root)))
                       for path in [root / "pipeline_report.json",
                                    *sorted(root.glob("models/*/pipeline_report.json"))]
                       if path.is_file())
    if not sources and not output.is_file():
        if allow_missing:
            print(f"[AVERTISSEMENT] Aucun rapport de pipeline disponible pour {tile}.", file=sys.stderr)
            return False
        raise ValueError(f"Aucun rapport de pipeline disponible pour {tile}.")
    if not allow_missing and not (tile / "run/pipeline_report.json").is_file():
        raise ValueError(f"Rapport du pipeline de la dalle absent : {tile / 'run/pipeline_report.json'}")

    reports = [(output, None)] if output.is_file() else []
    reports.extend(sources)
    runs = {}
    updated = []
    for path, source in reports:
        data = json.loads(path.read_text())
        if data.get("schema_version") != 1 or data.get("timezone") != "UTC" or not isinstance(data.get("runs"), list):
            raise ValueError(f"Rapport de pipeline invalide : {path}")
        report_time = datetime.fromisoformat(data["updated_at"])
        updated.append(report_time)
        for original in data["runs"]:
            run = dict(original)
            if source is not None:
                run["source_workspace"] = source
            run_id = run["id"]
            if not isinstance(run_id, str) or not run_id or "source_workspace" not in run:
                raise ValueError(f"Exécution invalide dans {path}.")
            phase_times = [phase["started_at"] for phase in run["phases"]]
            latest = max([run["started_at"], *phase_times, *([run["finished_at"]] if run["finished_at"] else [])])
            rank = (datetime.fromisoformat(latest), report_time)
            if run_id not in runs or rank >= runs[run_id][0]:
                runs[run_id] = (rank, run)
    merged_runs = sorted((entry[1] for entry in runs.values()), key=lambda run: (run["started_epoch"], run["id"]))
    if not merged_runs:
        raise ValueError(f"Rapports de pipeline vides pour {tile}.")
    start = min(run["started_epoch"] for run in merged_runs)
    last_update = max(updated)
    result = {
        "schema_version": 1,
        "timezone": "UTC",
        "tile": tile.name,
        "runs": merged_runs,
        "started_at": timestamp(start),
        "updated_at": timestamp(last_update.timestamp()),
        "finished_at": None if any(run["status"] == "running" for run in merged_runs)
                       else timestamp(last_update.timestamp()),
        "history_span_seconds": max(0., last_update.timestamp() - start),
    }
    fd, temporary = tempfile.mkstemp(prefix=".pipeline_report.", dir=output.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return True


class Reporter:
    def __init__(self, workspace, name):
        self.workspace = Path(workspace)
        self.name = name
        self.run_id = None

    def __enter__(self):
        self.run_id = update(self.workspace, "start", name=self.name,
                             parent=os.environ.get("PIPELINE_REPORT_PARENT_ID"))
        return self

    def phase(self, name):
        update(self.workspace, "phase", run_id=self.run_id, phase=name)

    def __exit__(self, kind, error, traceback):
        update(self.workspace, "finish", run_id=self.run_id, code=1 if error else 0,
               statistics={"error": str(error)} if error else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "phase", "finish", "merge-grid"))
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--name")
    parser.add_argument("--id")
    parser.add_argument("--phase")
    parser.add_argument("--exit-code", type=int, default=0)
    parser.add_argument("--parent")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--allow-missing", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "merge-grid":
            if args.output is None:
                raise ValueError("--output est requis pour merge-grid.")
            if merge_grid_reports(args.workspace, args.output, allow_missing=args.allow_missing):
                print(f"[rapport] {args.output}")
            return
        result = update(args.workspace, args.action, name=args.name, run_id=args.id,
                        phase=args.phase, code=args.exit_code, parent=args.parent)
        if args.action == "start":
            print(result)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"[ERREUR] Rapport pipeline : {error}\n")


if __name__ == "__main__":
    main()
