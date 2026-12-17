#!/usr/bin/env bash
set -Eeuo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
script_dir="$repo_root/tools/panoramax"
source "$repo_root/tools/libs/scripts/shell_helpers.sh"
source "$repo_root/tools/libs/scripts/redo.sh"

usage() {
  cat <<'EOF'
Usage:
  bash scripts/local/panoramax_to_3dgs.sh /path/to/config.sh [all|prepare|train-block INDEX|merge] [--redo]

The config is a trusted Bash file. It overrides config/defaults/*.default.sh and
tools/panoramax/config.default.sh, which are always loaded first; only set the variables you want to change.
It defines the Panoramax bbox and its EPSG code, output directory, SfM/block/training parameters,
and final .splat name.
Default: all. prepare downloads, reconstructs and partitions; train-block trains
only one prepared zero-based block; merge requires every block to be exported.

Après le téléchargement et la sélection des photos, tout passe par images_to_3dgs.sh
(mêmes étapes, mêmes phases) : ce script ne porte que le propre de Panoramax.
EOF
}

pipeline_stage="configuration et validation des paramètres"
pipeline_error() {
  local status="$1" line="$2"
  printf '[ERREUR] Pipeline arrêté pendant : %s (code %s, ligne %s).\n' \
    "$pipeline_stage" "$status" "$line" >&2
  if [[ "$pipeline_stage" == *"photos"* && -n "${DATASET_DIR:-}" ]]; then
    printf '[ERREUR] Diagnostic téléchargement : %s/summary.json et %s/manifest.jsonl\n' \
      "$DATASET_DIR" "$DATASET_DIR" >&2
  fi
  exit "$status"
}
trap 'pipeline_error "$?" "$LINENO"' ERR

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi
redo=false
args=()
while (($#)); do
  if [[ "$1" == --redo ]]; then redo=true; else args+=("$1"); fi
  shift
done
argc="${#args[@]}"
[[ $argc -ge 1 && $argc -le 3 ]] || { usage >&2; die "Un fichier de configuration est requis."; }
config_path="${args[0]}"
phase="${args[1]:-all}"
phase_args=()
case "$phase" in
  all|prepare|merge)
    [[ $argc -le 2 ]] || die "Trop d'arguments pour $phase." ;;
  train-block)
    [[ $argc -eq 3 && "${args[2]}" =~ ^(0|[1-9][0-9]*)$ ]] ||
      die "train-block attend un indice de bloc entier positif ou nul."
    phase_args=(--block "${args[2]}") ;;
  *) die "Étape inconnue : $phase" ;;
esac
[[ "$redo" != true ]] || redo_check_phase "$phase"
[[ -f "$config_path" ]] || die "Configuration introuvable : $config_path"
config_path="$(resolve_path "$config_path")"
reject_grid_params "$config_path"
source "$repo_root/tools/libs/scripts/pipeline_config.sh"
set -a
load_pipeline_defaults "$repo_root" panoramax
source "$config_path"
set +a
source "$script_dir/validate_config.sh"
validate_config || exit 1

: "${OUTPUT_DIR:?OUTPUT_DIR doit être défini dans la configuration}"
: "${BBOX:?BBOX doit être défini dans la configuration}"

source "$repo_root/tools/libs/scripts/pipeline_report.sh"
pipeline_report_start "$OUTPUT_DIR" "panoramax_to_3dgs:$phase"
pipeline_exit() {
  local status=$?
  trap - EXIT
  pipeline_report_finish "$status" || { [[ "$status" != 0 ]] || status=1; }
  exit "$status"
}
trap pipeline_exit EXIT
set_pipeline_stage() { pipeline_stage="$1"; pipeline_report_phase "$pipeline_stage"; }
set_pipeline_stage "initialisation"

[[ -z "$PANORAMAX_IMAGE_MAX" || "$PANORAMAX_IMAGE_MAX" =~ ^[1-9][0-9]*$ ]] ||
  die "PANORAMAX_IMAGE_MAX doit être vide ou un entier positif."
[[ "$PANORAMAX_QUALITY" == hd || "$PANORAMAX_QUALITY" == sd || "$PANORAMAX_QUALITY" == thumb ]] ||
  die "PANORAMAX_QUALITY doit être hd, sd ou thumb."
[[ "$PANORAMAX_PICTURE_TYPE" == all || "$PANORAMAX_PICTURE_TYPE" == normal || "$PANORAMAX_PICTURE_TYPE" == 360 ]] ||
  die "PANORAMAX_PICTURE_TYPE doit être all, normal ou 360."
if [[ "$PANORAMAX_PICTURE_TYPE" == 360 && "${COLMAP_METHOD:-spirula}" == spirula && "${SFM_CAMERA_MODEL:-opencv}" != equirectangular ]]; then
  echo "[config] PANORAMAX_PICTURE_TYPE=360 : SFM_CAMERA_MODEL=equirectangular (au lieu de ${SFM_CAMERA_MODEL:-opencv})." >&2
  SFM_CAMERA_MODEL=equirectangular
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "Python introuvable : $PYTHON_BIN"

mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"
DATASET_DIR="$OUTPUT_DIR/panoramax"
SELECTED_DIR="$OUTPUT_DIR/panoramax_images"
SELECTION_DIR="$OUTPUT_DIR/panoramax_selection"
POSITIONS_FILE="$OUTPUT_DIR/panoramax_positions.txt"
IMAGES_CONFIG="$OUTPUT_DIR/panoramax_images_config.sh"
download_done="$DATASET_DIR/.download_done"
download_lock="$DATASET_DIR/.download.lock"
download_lock_helper="$repo_root/tools/libs/python/pipeline_lock.py"
download_images() {
  local bbox_args request_status=0 archive download_status=0
  if [[ -e "$DATASET_DIR/request.json" ]]; then
    "$PYTHON_BIN" - \
    "$DATASET_DIR/request.json" "$BBOX" "$GEOREF_CRS" "$PANORAMAX_API_URL" \
    "$PANORAMAX_DATETIME" "$PANORAMAX_QUALITY" "$PANORAMAX_IMAGE_MAX" "$PANORAMAX_PICTURE_TYPE" \
    "$PANORAMAX_PROVIDER" "$PANORAMAX_FILTERS" <<'PY' || request_status=$?
import json
import sys

path, bbox, bbox_epsg, api_url, datetime, quality, image_max, picture_type, provider, filters = sys.argv[1:]
stac_types = {"all": "all", "normal": "normal", "360": "360"}


def parse_filters(spec):
    parsed = []
    for item in spec.split(";"):
        if not item.strip():
            continue
        key, _, values = item.partition("=")
        parsed.append({"key": key.strip(), "values": [v.strip() for v in values.split(",") if v.strip()]})
    return parsed or None


with open(path, encoding="utf-8") as stream:
    previous = json.load(stream)
expected = {
    "bbox": [float(value) for value in bbox.split(",")],
    "bbox_epsg": int(bbox_epsg.rsplit(":", 1)[-1]),
    "api_url": api_url,
    "datetime": datetime or None,
    "quality": quality,
    "image_max": int(image_max) if image_max else None,
    "picture_type": stac_types[picture_type],
    "provider": provider or None,
    "filters": parse_filters(filters),
}
for key, value in expected.items():
    actual = previous.get(key, 2154 if key == "bbox_epsg" else None)
    if key == "picture_type" and actual is None:
        actual = "all"
    if key == "api_url":
        actual = actual.rstrip("/")
        value = value.rstrip("/")
    if actual != value:
        print(
            f"[pipeline] {path} appartient à une autre requête "
            f"({key}: {actual!r} != {value!r}).", file=sys.stderr,
        )
        raise SystemExit(3)
PY
  fi
  if ((request_status == 3)); then
    case "$PANORAMAX_REPLACE_REQUEST" in
      true|1|yes|on) ;;
      *) die "Choisir un OUTPUT_DIR neuf, ou PANORAMAX_REPLACE_REQUEST=\"true\" pour archiver $DATASET_DIR et retélécharger." ;;
    esac
    # Archive rather than delete: old photos, SfM and blocks stay recoverable.
    archive="$DATASET_DIR.replaced-$(date +%Y%m%d-%H%M%S)"
    [[ ! -e "$archive" ]] || die "Archive déjà présente : $archive"
    mv -- "$DATASET_DIR" "$archive"
    printf '[pipeline] Ancienne requête archivée dans %s (à supprimer manuellement si inutile).\n' "$archive"
  elif ((request_status != 0)); then
    die "Lecture impossible de $DATASET_DIR/request.json (code $request_status)."
  fi

  stray_photos=""
  for images_dir in "$DATASET_DIR/images" "$DATASET_DIR"/*/images; do
    [[ -d "$images_dir" ]] || continue
    [[ "$images_dir" == "$DATASET_DIR/images" || -d "${images_dir%/images}/metadata" ]] || continue
    stray_photos="$(find "$images_dir" -type f -print -quit 2>/dev/null)"
    [[ -z "$stray_photos" ]] || break
  done
  if [[ ! -e "$DATASET_DIR/request.json" && -n "$stray_photos" ]]; then
    die "$DATASET_DIR contient des photos sans request.json ; choisir un OUTPUT_DIR neuf."
  fi

  bbox_args=(--bbox "$BBOX" --crs "$GEOREF_CRS" \
    --output-dir "$DATASET_DIR" \
    --api-url "$PANORAMAX_API_URL" --quality "$PANORAMAX_QUALITY")
  [[ -z "$PANORAMAX_DATETIME" ]] || bbox_args+=(--datetime "$PANORAMAX_DATETIME")
  [[ -z "$PANORAMAX_IMAGE_MAX" ]] || bbox_args+=(--image-max "$PANORAMAX_IMAGE_MAX")
  [[ -z "$PANORAMAX_PROVIDER" ]] || bbox_args+=(--provider "$PANORAMAX_PROVIDER")
  bbox_args+=(--picture-type "$PANORAMAX_PICTURE_TYPE")
  if [[ -n "$PANORAMAX_FILTERS" ]]; then
    IFS=';' read -r -a panoramax_filter_items <<< "$PANORAMAX_FILTERS"
    for panoramax_filter_item in "${panoramax_filter_items[@]}"; do
      [[ -z "${panoramax_filter_item//[[:space:]]/}" ]] || bbox_args+=(--filter "$panoramax_filter_item")
    done
  fi
  if [[ "${PIPELINE_RESUME:-false}" == true && -f "$download_done" ]]; then
    printf '[pipeline] Téléchargement déjà terminé (%s) : étape ignorée.\n' "$download_done"
  else
    rm -f -- "$download_done"
    mkdir -p -- "$DATASET_DIR"
    "$PYTHON_BIN" "$download_lock_helper" "$download_lock" --pid "$$" \
      --resume "${PIPELINE_RESUME:-false}" --ignore "${REMOVE_LOCKS:-false}" --workspace "$OUTPUT_DIR" \
      || die "Téléchargement Panoramax verrouillé : $download_lock"
    printf '[pipeline] Téléchargement Panoramax dans %s\n' "$DATASET_DIR"
    set_pipeline_stage "téléchargement des photos Panoramax"
    download_status=0
    "$PYTHON_BIN" "$script_dir/download.py" "${bbox_args[@]}" || download_status=$?
    "$PYTHON_BIN" "$download_lock_helper" "$download_lock" --pid "$$" --release
    ((download_status == 0)) || {
      printf '[ERREUR] échec du téléchargement des photos Panoramax (code %s).\n' "$download_status" >&2
      printf '[ERREUR] Diagnostic téléchargement : %s/summary.json et %s/manifest.jsonl\n' \
        "$DATASET_DIR" "$DATASET_DIR" >&2
      exit "$download_status"
    }
    touch -- "$download_done"
  fi

  # The downloader retains old files for manual resume. The dedicated pipeline
  # directory must contain exactly this run's successful/reused manifest images.
  set_pipeline_stage "validation des photos téléchargées"
  "$PYTHON_BIN" - "$DATASET_DIR" "$script_dir" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
from dataset_layout import image_files

manifest = root / "manifest.jsonl"
if not manifest.is_file():
    raise SystemExit(f"Manifeste absent après téléchargement : {manifest}")
expected = set()
for line in manifest.read_text(encoding="utf-8").splitlines():
    item = json.loads(line)
    if item.get("status") in ("downloaded", "reused"):
        expected.add(item["image"])
stale = sorted(
    path.relative_to(root).as_posix()
    for path in image_files(root)
    if path.relative_to(root).as_posix() not in expected
)
if stale:
    raise SystemExit(
        "Des images non sélectionnées restent dans le dossier dédié : "
        + ", ".join(stale[:5])
        + ". Choisir un OUTPUT_DIR neuf pour éviter de les inclure dans le SfM."
    )
if not expected:
    raise SystemExit("Aucune photo téléchargée ou réutilisable dans le manifeste.")
PY
}

# Sélection des photos (taille majoritaire, multi-caméras, focale et 360 déduits du STAC) et positions GPS
# des métadonnées STAC : seules ces entrées sont propres à Panoramax, la suite est le pipeline images.
select_images() {
  set_pipeline_stage "sélection des photos Panoramax"
  mkdir -p -- "$SELECTION_DIR"
  "$PYTHON_BIN" "$repo_root/tools/sfm/prepare_panoramax.py" --dataset "$DATASET_DIR" \
    --output-dir "$SELECTION_DIR" --images-dir "$SELECTED_DIR" --shell >/dev/null
  if [[ -z "${SFM_SP_POSITIONS:-}" && -z "${GEOREF_GPX_FILE:-}" ]]; then
    "$PYTHON_BIN" "$repo_root/tools/georef/gps_positions_file.py" --images "$SELECTED_DIR" \
      --panoramax-dataset "$DATASET_DIR" --output "$POSITIONS_FILE"
  fi
}

# Configuration du pipeline images : la configuration utilisateur, sans les paramètres Panoramax
# (refusés par images_to_3dgs.sh), plus les valeurs déduites de la sélection.
write_images_config() {
  local selection="$SELECTION_DIR/selection.json" focal="" camera_model="" positions="${SFM_SP_POSITIONS:-}"
  if [[ -f "$selection" ]]; then
    { IFS= read -r focal; IFS= read -r camera_model; } < <("$PYTHON_BIN" - "$selection" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
print(data.get("focal_px") or "")
print(data.get("camera_model") or "")
PY
)
  fi
  [[ -n "$positions" || ! -f "$POSITIONS_FILE" ]] || positions="$POSITIONS_FILE"
  {
    printf '# Généré par panoramax_to_3dgs.sh depuis %s ; ne pas éditer.\n' "$config_path"
    printf 'source %q\n' "$script_dir/config.default.sh"
    printf 'source %q\n' "$config_path"
    printf '%s\n' 'unset BBOX ${!PANORAMAX_@}'
    [[ -z "$positions" ]] || printf 'SFM_SP_POSITIONS=%q\n' "$positions"
    if [[ "$camera_model" == equirectangular && "${COLMAP_METHOD:-spirula}" == spirula ]]; then
      printf 'SFM_CAMERA_MODEL=equirectangular\n'
    elif [[ -n "$focal" ]]; then
      printf 'SFM_SP_FOCAL=%q\n' "$focal"
    fi
    [[ ! -d "$DATASET_DIR/metadata" ]] || printf 'SFM_SP_METADATA_DIR=%q\n' "$DATASET_DIR/metadata"
  } > "$IMAGES_CONFIG"
}

# Provenance de la requête Panoramax, à côté du splat final ; le géoréférencement est dans <splat>.metadata.json.
copy_provenance() {
  local target="$OUTPUT_DIR/${EXPORT_SPLAT_NAME%.splat}.panoramax" metadata_dir
  set_pipeline_stage "copie de la provenance Panoramax"
  mkdir -p -- "$target/metadata"
  cp "$DATASET_DIR/request.json" "$DATASET_DIR/summary.json" "$DATASET_DIR/manifest.jsonl" "$target/"
  for metadata_dir in "$DATASET_DIR/metadata" "$DATASET_DIR"/*/metadata; do
    [[ -d "$metadata_dir" ]] || continue
    cp -R "$metadata_dir/." "$target/metadata/"
  done
  [[ ! -f "$SELECTION_DIR/selection.json" ]] || cp "$SELECTION_DIR/selection.json" "$target/"
}

if [[ "$phase" == all || "$phase" == prepare ]]; then
  download_images
  select_images
fi
write_images_config

set_pipeline_stage "pipeline images_to_3dgs"
printf '[pipeline] Photos Panoramax sélectionnées : passage au pipeline images (étape %s).\n' "$phase"
child_args=(--images "$SELECTED_DIR" --phase "$phase")
child_args+=(${phase_args[@]+"${phase_args[@]}"})
[[ "$redo" != true ]] || child_args+=(--redo)
bash "$repo_root/scripts/local/images_to_3dgs.sh" "$IMAGES_CONFIG" "${child_args[@]}"

if [[ "$phase" == all || "$phase" == merge ]]; then
  copy_provenance
  printf '[pipeline] Provenance Panoramax : %s\n' "$OUTPUT_DIR/${EXPORT_SPLAT_NAME%.splat}.panoramax"
fi
