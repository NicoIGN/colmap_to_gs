#!/usr/bin/env bash
set -Eeuo pipefail
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
script_dir="$repo_root/tools/libs"
source "$repo_root/tools/export/export.sh"
source "$repo_root/tools/libs/scripts/redo.sh"
source "$repo_root/tools/georef/georef.sh"
source "$repo_root/tools/sfm/sparse_density.sh"
source "$repo_root/tools/sfm/sparse_ground.sh"
source "$repo_root/tools/sfm/mvs_stage.sh"

usage() {
  echo "Usage : bash scripts/local/images_to_3dgs.sh CONFIG [--images DIR] [--validate-only] [--phase all|prepare|georef|mask-setup|mask-sfm|mask-train|train-block|merge] [--block INDEX] [--redo]"
}
[[ "${1:-}" != --help && "${1:-}" != -h ]] || { usage; exit 0; }
[[ $# -ge 1 ]] || { usage >&2; exit 1; }
config="$1"; shift
source "$repo_root/tools/libs/scripts/shell_helpers.sh"
reject_grid_params "$config"
images=""; phase=all; block=""; validate_only=false; redo=false
while (($#)); do
  case "$1" in
    --validate-only) validate_only=true; shift ;;
    --redo) redo=true; shift ;;
    --images|--phase|--block)
      [[ $# -ge 2 && -n "$2" ]] || { usage >&2; exit 1; }
      case "$1" in
        --images) images="$2" ;;
        --phase) phase="$2" ;;
        --block) block="$2" ;;
      esac
      shift 2 ;;
    *) usage >&2; exit 1 ;;
  esac
done
source "$script_dir/common.sh"
load_config "$config" "$images"
case "$phase" in all|prepare|georef|mask-setup|mask-sfm|mask-train|train-block|merge) ;; *) die "Étape inconnue : $phase" ;; esac
if [[ "$phase" == train-block ]]; then
  [[ "$block" =~ ^(0|[1-9][0-9]*)$ ]] && ((block < SPLIT_NUM_BLOCKS)) ||
    die "--block doit être compris entre 0 et $((SPLIT_NUM_BLOCKS - 1))."
elif [[ -n "$block" ]]; then
  die "--block nécessite --phase train-block."
fi
if [[ "$redo" == true ]]; then
  redo_check_full_phase "$phase"
fi
command -v "$PYTHON_BIN" >/dev/null || die "Python introuvable : $PYTHON_BIN"
if [[ "$TRAIN_BACKEND" == nerfstudio ]]; then
  if [[ "$phase" == all || "$phase" == train-block ]]; then
    "$PYTHON_BIN" "$repo_root/tools/libs/python/nerfstudio_runtime.py"
  fi
elif [[ "$phase" != merge ]]; then
  command -v "$SPIRULA_BIN" >/dev/null || die "Spirula introuvable : $SPIRULA_BIN"
fi

if [[ "$validate_only" == true ]]; then
  for prefix in SFM_MASKS TRAIN_MASKS; do
    [[ "${!prefix}" == on ]] || continue
    dir_key="${prefix}_DIR"
    [[ -z "${!dir_key}" ]] || continue
    backend_key="${prefix}_BACKEND"
    backend="${!backend_key}"
    if [[ "$backend" == spirula ]]; then
      mask_python="$PYTHON_BIN"
      command -v "$SPIRULA_BIN" >/dev/null ||
        die "Spirula requis pour les masques mais introuvable : $SPIRULA_BIN"
    else
      python_key="${prefix}_PYTHON"
      mask_python="${!python_key}"
    fi
    command -v "$mask_python" >/dev/null ||
      die "Python des masques introuvable : $mask_python"
    imports='import numpy; from PIL import Image'
    required_modules="numpy, Pillow"
    if [[ "$backend" == segmentation ]]; then
      imports+='; import torch, transformers'
      required_modules+=", torch, transformers"
    fi
    dilate_key="${prefix}_DILATE"
    dilate="${!dilate_key}"
    needs_scipy=false
    if [[ "$dilate" == auto ]]; then
      if [[ "$prefix" == SFM_MASKS ]]; then
        needs_scipy=true
      elif [[ -z "$(printf '%s' "$TRAIN_MASKS_IGNORE_LABELS" | tr -d '[:space:]')" ]]; then
        needs_scipy=false
      else
        needs_scipy=true
      fi
    elif awk -v value="$dilate" 'BEGIN { exit !(value > 0) }'; then
      needs_scipy=true
    fi
    if [[ "$needs_scipy" == true ]]; then
      imports+='; import scipy'
      required_modules+=", scipy"
    fi
    "$mask_python" -c "$imports" >/dev/null 2>&1 ||
      die "Dépendances Python manquantes pour les masques ($backend, $mask_python). Vérifier $required_modules."
  done
  echo "[prévalidation] Configuration, Spirula/modèle et dépendances des masques disponibles."
  exit 0
fi

mkdir -p "$OUTPUT_DIR/logs"
lock="$OUTPUT_DIR/.${phase}-${block:-all}.lock"
lock_helper="$repo_root/tools/libs/python/pipeline_lock.py"
"$PYTHON_BIN" "$lock_helper" "$lock" --pid "$$" --resume "$PIPELINE_RESUME" --ignore "$REMOVE_LOCKS" --workspace "$OUTPUT_DIR"
trap '"$PYTHON_BIN" "$lock_helper" "$lock" --pid "$$" --release' EXIT
source "$repo_root/tools/libs/scripts/pipeline_report.sh"
pipeline_report_start "$OUTPUT_DIR" "images_to_3dgs:$phase:${block:-all}"
pipeline_exit() {
  local status=$?
  trap - EXIT
  pipeline_report_finish "$status" || { [[ "$status" != 0 ]] || status=1; }
  [[ -z "${EXPORT_SPLAT_NAME:-}" ]] || pipeline_report_export "$OUTPUT_DIR/$EXPORT_SPLAT_NAME" ||
    echo "[AVERTISSEMENT] Rapport de pipeline non exporté." >&2
  "$PYTHON_BIN" "$lock_helper" "$lock" --pid "$$" --release ||
    echo "[AVERTISSEMENT] Verrou conservé : $lock" >&2
  exit "$status"
}
trap pipeline_exit EXIT
set_stage() { stage="$1"; pipeline_report_phase "$stage"; }
stage="initialisation"
pipeline_report_phase "$stage"
trap 'status=$?; echo "[ERREUR] Étape $stage, code $status, ligne $LINENO" >&2; exit "$status"' ERR
# Sous Slurm, la sortie est déjà capturée dans logs/block-*.out : pas de copie supplémentaire.
if [[ -z "${SLURM_JOB_ID:-}" ]]; then
  exec > >(tee -a "$OUTPUT_DIR/logs/${phase}-${block:-all}.log") 2>&1
fi
# Spirula enregistre les poids par HOME, et celui des nœuds Slurm diffère du login : enregistrer au démarrage du job.
if [[ -n "${SLURM_JOB_ID:-}" && "${TRAIN_SP_GEOMETRY:-false}" == true ]]; then
  SPIRULA_BIN="$SPIRULA_BIN" bash "$repo_root/install/spirula/install_weights.sh"
fi
export PYTHONUNBUFFERED=1
export EXPORT_FILTER_MODE
sfm="$OUTPUT_DIR/sfm"
sfm_masks="$OUTPUT_DIR/feature_masks"
train_masks="$OUTPUT_DIR/train_masks"
blocks="$OUTPUT_DIR/blocks"
gs_root="$OUTPUT_DIR/gs"
[[ "$TRAIN_BACKEND" != nerfstudio ]] || gs_root="$OUTPUT_DIR/gs-nerfstudio"
selected="$OUTPUT_DIR/images"
sfm_model="$sfm/sparse/0"
[[ "$SFM_MVS_DENSIFY" != true ]] || sfm_model="$sfm/mvs/sparse/0"
# Modèle source du filtrage : géoréférencé si le recalage a réussi, sinon SfM.
georef_input() {
  if georef_applied; then
    echo "$OUTPUT_DIR/georef/0"
  else
    echo "$sfm_model"
  fi
}
# Renseigne sparse (entrée du découpage).
select_sparse() {
  sparse="$(georef_input)"
  if [[ "$SFM_FILTER_DENSITY" == true ]]; then
    sparse="$OUTPUT_DIR/sparse_clean"
  fi
}
select_sparse

check_filtered_sparse() {
  [[ -f "$sparse/.density_done" && -s "$sparse/density_report.json" ]] ||
    die "Filtrage sparse incomplet : relancer --phase prepare."
  "$PYTHON_BIN" "$repo_root/tools/sfm/resume.py" "$sparse"
}

merge_model_splats() {
  local models_text="$1" index ws gauge reference="" splat metadata
  local -a indices splats=()
  IFS=, read -ra indices <<< "$models_text"
  for index in "${indices[@]}"; do
    ws="$OUTPUT_DIR/models/$index"
    splat="$ws/$EXPORT_SPLAT_NAME"
    [[ -s "$splat" ]] || die "Splat absent pour le modèle $index : $splat"
    splats+=("$splat")
    (( ${#indices[@]} > 1 )) || continue
    gauge="$ws/georef/0/gauge.txt"
    [[ -f "$gauge" ]] || die "Repère absent pour le modèle $index : fusion impossible."
    if [[ -z "$reference" ]]; then
      reference="$gauge"
    else
      cmp -s "$reference" "$gauge" ||
        die "Modèles dans des repères différents : fusion impossible (splats conservés dans models/N/)."
    fi
  done
  metadata="$OUTPUT_DIR/models/${indices[0]}/${EXPORT_SPLAT_NAME%.*}.metadata.json"
  [[ -s "$metadata" ]] || die "Métadonnées absentes pour le modèle ${indices[0]} : $metadata"
  set_stage "fusion des splats des modèles"
  merge_pipeline_splats "$OUTPUT_DIR/$EXPORT_SPLAT_NAME" "$EXPORT_MERGE_STRENGTH" "${splats[@]}"
  "$PYTHON_BIN" "$repo_root/tools/libs/python/splat_metadata.py" \
    --splat "$OUTPUT_DIR/$EXPORT_SPLAT_NAME" --pipeline images_to_3dgs --stats "$metadata"
  for index in "${indices[@]}"; do
    export_init_sparse "$OUTPUT_DIR/models/$index/blocks" "$OUTPUT_DIR/$EXPORT_SPLAT_NAME" "_model_$index" \
      "$OUTPUT_DIR/models/$index/georef/0/gauge.txt"
  done
  export_gauge "$OUTPUT_DIR/models/${indices[0]}/georef/0/gauge.txt" "$OUTPUT_DIR/$EXPORT_SPLAT_NAME"
}

select_models_for_blocks() {
  rm -f -- "$OUTPUT_DIR/.models_done"
  [[ -d "$sfm/sparse/1" ]] || return 0
  set_stage "sélection des modèles SfM"
  local total georef_available=true largest_only=false selected_models configs_text ws_config
  total="$(find -L "$selected" -type f | wc -l | tr -d ' ')"
  [[ "$(georef_resolved_mode)" != none ]] || { georef_available=false; largest_only=true; }
  local args=(--sparse-root "$sfm/sparse" --total-images "$total"
              --min-fraction "$SFM_PARTIAL_MIN_FRACTION" --min-images "$SFM_PARTIAL_MIN_IMAGES"
              --output "$sfm/representative_models.json")
  [[ "$largest_only" != true ]] || args+=(--largest-only)
  selected_models="$("$PYTHON_BIN" "$repo_root/tools/sfm/representative_models.py" "${args[@]}")"
  [[ -n "$selected_models" ]] ||
    die "Aucun modèle SfM représentatif (SFM_PARTIAL_MIN_FRACTION=$SFM_PARTIAL_MIN_FRACTION, SFM_PARTIAL_MIN_IMAGES=$SFM_PARTIAL_MIN_IMAGES)."
  [[ "$selected_models" != 0 ]] || return 0
  echo "[modèles] Blocs par modèle : $selected_models (géoréférencement : $georef_available)"
  configs_text="$("$PYTHON_BIN" "$repo_root/tools/sfm/model_workspaces.py" \
    --parent "$OUTPUT_DIR" --config "$config" --indices "$selected_models")"
  while IFS= read -r ws_config; do
    set_stage "pipeline du sous-workspace $(dirname -- "$ws_config")"
    PIPELINE_MODEL_WORKSPACE=true PIPELINE_DEFER_CLEANUP=true bash "$repo_root/scripts/local/images_to_3dgs.sh" "$ws_config" \
      --images "$SFM_IMAGES_DIR" --phase all
  done <<< "$configs_text"
  merge_model_splats "$selected_models"
  touch "$OUTPUT_DIR/.models_done"
  echo "[modèles] Terminé : $OUTPUT_DIR/models/{$selected_models}"
  [[ "$phase" != all ]] || cleanup_pipeline_artifacts "$OUTPUT_DIR" "$OUTPUT_DIR/$EXPORT_SPLAT_NAME"
  exit 0
}

# SFM_COLMAP_DIR : saute tout le SfM ; images sélectionnées et masques d'entraînement restent produits.
import_colmap_model() {
  set_stage "import du modèle COLMAP (SFM_COLMAP_DIR)"
  "$PYTHON_BIN" "$repo_root/tools/prepare/prepare_images.py"
  rm -f -- "$OUTPUT_DIR/.prepare_done"
  if [[ "${TRAIN_MASKS:-off}" == on || -n "${MASKS_IMAGE:-}" ]]; then
    set_stage "masques d'entraînement"
    "$PYTHON_BIN" "$repo_root/tools/masks/masks.py"
  fi
  "$PYTHON_BIN" "$repo_root/tools/sfm/reuse_colmap.py" --source "$SFM_COLMAP_DIR" --output-dir "$OUTPUT_DIR"
  if [[ "$(georef_resolved_mode)" == reuse ]]; then
    echo "[sfm-colmap] Modèle géoréférencé (gauge.txt) : géoréférencement sauté."
  elif [[ "$(georef_resolved_mode)" == none ]]; then
    echo "[sfm-colmap] Modèle sans gauge et aucun GEOREF_* configuré : repère local conservé."
  fi
}

prepare() {
  if [[ -n "${SFM_COLMAP_DIR:-}" ]]; then
    [[ "${PIPELINE_MODEL_WORKSPACE:-false}" != true ]] || die "SFM_COLMAP_DIR incompatible avec les sous-workspaces de modèles."
    import_colmap_model
  elif [[ "${PIPELINE_MODEL_WORKSPACE:-false}" != true ]]; then
    set_stage "production COLMAP"
    bash "$repo_root/tools/sfm/run_standard_images.sh" "$config" --images "$SFM_IMAGES_DIR"
    select_models_for_blocks
  fi
  [[ "$SFM_MVS_DENSIFY" != true ]] || set_stage "densification MVS"
  mvs_stage "$sfm/sparse/0" "$selected" "$sfm/mvs"
  set_stage "géoréférencement"
  georef_run "$sfm_model"
  if [[ -n "${BBOX:-}" ]] && ! georef_applied; then
    die "BBOX exige un géoréférencement réussi ; vérifier les positions des images."
  fi
  if [[ "$SFM_FILTER_DENSITY" == true ]]; then
    set_stage "filtrage de densité du sparse"
    sparse_density_stage "$(georef_input)" "$OUTPUT_DIR/sparse" "$blocks" "$gs_root"
  fi
  select_sparse
  "$PYTHON_BIN" "$repo_root/tools/sfm/resume.py" "$OUTPUT_DIR" --partition prepare
  if [[ "$SFM_GROUND_ENRICH" == true ]]; then
    set_stage "enrichissement sol expérimental"
  fi
  sparse_ground_stage "$sparse" "$OUTPUT_DIR/sparse_ground"
  sparse="$ground_sparse"
  blocks_check_split_source "$blocks" "$gs_root" "$sparse"
  if [[ ! -s "$blocks/manifest.json" ]]; then
    set_stage "découpage COLMAP"
    "$PYTHON_BIN" "$repo_root/tools/sfm/colmap_split_blocks.py" \
      --input "$sparse" --output "$blocks" --num-blocks "$SPLIT_NUM_BLOCKS" \
      --overlap-max-fraction "$SPLIT_OVERLAP_MAX_FRACTION" --export-binary
    blocks_record_split_source "$blocks" "$sparse"
  fi
  "$PYTHON_BIN" - "$blocks/manifest.json" "$SPLIT_NUM_BLOCKS" <<'PY'
import json, sys
from pathlib import Path
manifest = Path(sys.argv[1])
if len(json.loads(manifest.read_text())["blocks"]) != int(sys.argv[2]):
    raise SystemExit("[ERREUR] Nombre de blocs incompatible")
for index in range(int(sys.argv[2])):
    for name in ("cameras", "images", "points3D"):
        path = manifest.parent / f"block_{index:03d}" / f"{name}.bin"
        if not path.is_file() or not path.stat().st_size:
            raise SystemExit(f"[ERREUR] Bloc incomplet : {path}")
PY
  touch "$OUTPUT_DIR/.prepare_done"
}

if [[ "$phase" == all || "$phase" == prepare ]]; then
  if [[ "$redo" == true ]]; then
    set_stage "nettoyage SfM et entraînement (masques conservés)"
    redo_clean_prepare_outputs "$OUTPUT_DIR" "$EXPORT_SPLAT_NAME"
    export PIPELINE_REDO=true
  fi
  prepare
elif [[ "$phase" == georef ]]; then
  # Refait uniquement le géoréférencement sur le SfM existant, sans filtrage, découpage ni entraînement.
  set_stage "vérification des entrées du géoréférencement"
  "$PYTHON_BIN" "$repo_root/tools/prepare/prepare_images.py" --check --phase georef
  [[ "$(georef_resolved_mode)" != reuse ]] || die "Modèle SFM_COLMAP_DIR déjà géoréférencé (gauge.txt) : rien à refaire."
  [[ "$(georef_resolved_mode)" != none ]] || die "Aucun géoréférencement configuré (GEOREF_MODE)."
  if [[ -d "$sfm/sparse/1" && "${PIPELINE_MODEL_WORKSPACE:-false}" != true ]]; then
    [[ -f "$sfm/representative_models.json" ]] || die "Modèles non sélectionnés : lancer d'abord --phase prepare."
    selected_models="$("$PYTHON_BIN" - "$sfm/representative_models.json" <<'PY'
import json, sys
from pathlib import Path
print(",".join(str(index) for index in json.loads(Path(sys.argv[1]).read_text())["selected"]))
PY
    )"
    configs_text="$("$PYTHON_BIN" "$repo_root/tools/sfm/model_workspaces.py" \
      --parent "$OUTPUT_DIR" --config "$config" --indices "$selected_models")"
    while IFS= read -r ws_config; do
      set_stage "géoréférencement du sous-workspace $(dirname -- "$ws_config")"
      PIPELINE_MODEL_WORKSPACE=true bash "$repo_root/scripts/local/images_to_3dgs.sh" "$ws_config" \
        --images "$SFM_IMAGES_DIR" --phase georef
    done <<< "$configs_text"
  else
    set_stage "géoréférencement"
    georef_run "$sfm_model"
  fi
  exit 0
elif [[ "$phase" == mask-setup ]]; then
  set_stage "préparation des entrées pour les masques"
  "$PYTHON_BIN" "$repo_root/tools/prepare/prepare_images.py" --phase mask-setup
  exit 0
elif [[ "$phase" == mask-sfm || "$phase" == mask-train ]]; then
  set_stage "vérification des entrées pour les masques"
  [[ -f "$OUTPUT_DIR/inputs.json" && -d "$selected" ]] ||
    die "Entrées des masques non préparées : relancer le lanceur Slurm."
  set_stage "calcul des masques ${phase#mask-}"
  policy="${phase#mask-}"
  "$PYTHON_BIN" "$script_dir/../masks/masks.py" --policy "$policy"
  exit 0
else
  if [[ "$phase" == merge && "${PIPELINE_MODEL_WORKSPACE:-false}" != true && -d "$OUTPUT_DIR/models" ]]; then
    selected_models="$("$PYTHON_BIN" - "$sfm/representative_models.json" <<'PY'
import json, sys
from pathlib import Path
selected = json.loads(Path(sys.argv[1]).read_text())["selected"]
if not selected:
    raise SystemExit("[ERREUR] Aucun modèle sélectionné pour la fusion.")
print(",".join(str(index) for index in selected))
PY
    )"
    merge_model_splats "$selected_models"
    touch "$OUTPUT_DIR/.models_done"
    echo "[modèles] Fusion terminée sans entraînement : $OUTPUT_DIR/$EXPORT_SPLAT_NAME"
    cleanup_pipeline_artifacts "$OUTPUT_DIR" "$OUTPUT_DIR/$EXPORT_SPLAT_NAME"
    exit 0
  fi
  if [[ -f "$OUTPUT_DIR/.models_done" && "${PIPELINE_MODEL_WORKSPACE:-false}" != true ]]; then
    echo "[modèles] Blocs traités dans models/N ; phase $phase sans effet sur le parent."
    exit 0
  fi
  set_stage "vérification du workspace"
  "$PYTHON_BIN" "$repo_root/tools/prepare/prepare_images.py" --check --phase "$([[ "$phase" == merge ]] && echo merge || echo train)"
  "$PYTHON_BIN" "$repo_root/tools/sfm/resume.py" "$OUTPUT_DIR" --partition check
  georef_check "$sfm_model"
  select_sparse
  if [[ "$SFM_FILTER_DENSITY" == true ]]; then
    check_filtered_sparse
  fi
fi
[[ "$phase" != prepare ]] || exit 0

if [[ "$redo" == true ]]; then
  [[ "$phase" != merge ]] || redo_check_blocks "$gs_root" "$SPLIT_NUM_BLOCKS"
  set_stage "nettoyage des sorties à refaire ($phase)"
  redo_clean_merge_outputs "$OUTPUT_DIR" "$gs_root" "$EXPORT_SPLAT_NAME" "$SPLIT_NUM_BLOCKS"
fi

if [[ "$phase" == all || "$phase" == train-block ]]; then
  first="${block:-0}"; last="$SPLIT_NUM_BLOCKS"
  [[ "$phase" != train-block ]] || last=$((block + 1))
  for ((index=first; index<last; index++)); do
    printf -v id 'block_%03d' "$index"
    set_stage "entraînement $id"
    args=(--sparse-dir "$blocks/$id" --images-dir "$selected" --output-dir "$gs_root/$id"
          --spirula-bin "$SPIRULA_BIN" --python-bin "$PYTHON_BIN"
          --export-filter-mode "$EXPORT_FILTER_MODE" --name "$id.splat")
    if [[ "$TRAIN_BACKEND" == spirula && "$SFM_FILTER_DENSITY" == true &&
          "$SPLIT_NUM_BLOCKS" == 1 ]]; then
      args+=(--export-points "$OUTPUT_DIR/sparse_clean/points3D.bin")
    fi
    [[ "$redo" != true ]] || args+=(--clean)
    [[ -z "${EXPORT_SHAPE_MAX_ASPECT_RATIO:-}" ]] ||
      args+=(--shape-max-aspect-ratio "$EXPORT_SHAPE_MAX_ASPECT_RATIO" --shape-isolation-factor "$EXPORT_SHAPE_ISOLATION_FACTOR")
    if [[ "$TRAIN_BACKEND" == spirula && ( "$TRAIN_MASKS" == on || -n "${MASKS_IMAGE:-}" || -n "${TRAIN_MASKS_EDGE_VALUE:-}" ) ]]; then
      args+=(--masks-dir "$OUTPUT_DIR/train_masks_ternary")
    elif [[ "$TRAIN_MASKS" == on || -n "${MASKS_IMAGE:-}" || -n "${TRAIN_MASKS_EDGE_VALUE:-}" ]]; then
      args+=(--masks-dir "$train_masks")
    fi
    bash "$repo_root/tools/training/train_block.sh" "${args[@]}"
  done
fi
[[ "$phase" != train-block ]] || exit 0

finish_block_splats "$gs_root" "$SPLIT_NUM_BLOCKS" "$OUTPUT_DIR/$EXPORT_SPLAT_NAME" \
  images_to_3dgs "$OUTPUT_DIR/georef/0/georef_stats.json"
echo "[TERMINE] $OUTPUT_DIR/$EXPORT_SPLAT_NAME"
cleanup_pipeline_artifacts "$OUTPUT_DIR" "$OUTPUT_DIR/$EXPORT_SPLAT_NAME"
