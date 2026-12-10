#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=spirula_common.sh
source "$script_dir/../../libs/scripts/spirula_common.sh"
source "$script_dir/../../libs/scripts/pipeline_config.sh"
reject_legacy_config || exit 1

spirula_bin="${SPIRULA_BIN:-$(default_spirula_bin)}"
sparse_dir="${SPARSE_DIR:-}"
images_dir="${IMAGES_DIR:-}"
output_dir="${OUTPUT_DIR:-}"
train_preset="${TRAIN_SP_PRESET:-3dgs}"
clean="${TRAIN_CLEAN:-false}"
export_name="block.splat"

python_bin="${PYTHON_BIN:-python}"
export_script="${EXPORT_SCRIPT:-$script_dir/../../export/export_ply.py}"
export_filter_mode="${POSTPROCESS_FILTER_MODE:-apply}"
export_points_override=""
shape_max_aspect_ratio="${POSTPROCESS_SHAPE_MAX_ASPECT_RATIO:-}"
shape_isolation_factor="${POSTPROCESS_SHAPE_ISOLATION_FACTOR:-}"

quality="${TRAIN_SP_QUALITY:-}"
distraction_robustness="${TRAIN_SP_DISTRACTION_ROBUSTNESS:-off}"
sp_use_ppisp="${TRAIN_SP_USE_PPISP:-}"
sp_ppisp_param_type="${TRAIN_SP_PPISP_PARAM_TYPE:-}"
sp_ppisp_exposure_from_exif="${TRAIN_SP_PPISP_EXPOSURE_FROM_EXIF:-}"
sp_use_bilateral_grid="${TRAIN_SP_USE_BILATERAL_GRID:-}"
sp_bilagrid_type="${TRAIN_SP_BILAGRID_TYPE:-}"
cap_max="${TRAIN_SP_CAP_MAX:-}"
splats_per_image="${TRAIN_SP_SPLATS_PER_IMAGE:-}"
densify_loss_map_mode="${DENSIFY_LOSS_MAP_MODE:-}"
densify_score_mode="${DENSIFY_SCORE_MODE:-}"
min_init_fraction="${MIN_INIT_FRACTION:-}"
num_iterations="${TRAIN_NUM_ITER:-50000}"
train_resolution_divisor="${TRAIN_RESOLUTION_DIVISOR:-}"
max_resolution="${TRAIN_SP_MAX_RESOLUTION:-}"
growth_factor="${TRAIN_SP_GROWTH_FACTOR:-}"
controlled_growth="${TRAIN_SP_CONTROLLED_GROWTH:-true}"
refine_stop_num_iter="${TRAIN_SP_REFINE_STOP_NUM_ITER:-}"
steps_per_save="${TRAIN_SP_STEPS_PER_SAVE:-}"
floater_suppression="${TRAIN_SP_FLOATER_SUPPRESSION:-}"
warp_spherical="${TRAIN_SP_WARP_SPHERICAL:-}"
roi_sparse_dilate="${TRAIN_SP_ROI_SPARSE_DILATE:-}"
depth_supervision_weight="${TRAIN_SP_DEPTH_SUPERVISION_WEIGHT:-}"
normal_supervision_weight="${TRAIN_SP_NORMAL_SUPERVISION_WEIGHT:-}"
geometry="${TRAIN_SP_GEOMETRY:-false}"
geometry_model="${TRAIN_SP_GEOMETRY_MODEL:-moge2-vitb}"
masks_dir="${MASKS_DIR:-}"
mask_mode="${MASK_MODE:-ignore}"
mask_encoding="${MASK_ENCODING:-grayscale}"

long_axis_split_opacity_k=()
if [[ -n "${LONG_AXIS_SPLIT_OPACITY_K:-}" ]]; then
  values="${LONG_AXIS_SPLIT_OPACITY_K//,/ }"
  read -r -a long_axis_split_opacity_k <<< "$values"
fi

usage() {
  cat <<'EOF'
Usage:
  bash tools/training/backends/train_block_spirula.sh --sparse-dir <dir> --images-dir <dir> --output-dir <dir> [options]

Important:
  - La visionneuse est désactivée.
  - Le checkpoint final attendu dépend de --num-iterations:
      {output_dir}/splats/chkpt_step-<N>.ply (splat.ply du dernier step-<N>.ckpt de Spirula, publié dans splats/ en fin d'entraînement)
  - Export post-train:
      conversion du PLY final vers splats/block_000.splat (repère monde)
      via tools/export/export_ply.py et splats/scene_transform.json
  - Marqueurs:
      .train_done = train terminé
      .export_done = export terminé

Options:
  --spirula-bin PATH
  --sparse-dir PATH
  --images-dir PATH
  --output-dir PATH
  --train-preset NAME
  --quality LEVEL           low, medium, high, ultra; explicit budgets take priority
  --distraction-robustness M off (default), mild, strong
  --cap-max N
  --splats-per-image N      Plafond = min(cap-max, images enregistrées du bloc x N)
  --densify-loss-map-mode MODE
  --densify-score-mode MODE
  --long-axis-split-opacity-k A B C
  --min-init-fraction N
  --num-iterations N
  --train-resolution-divisor N
  --max-resolution N        Plus grand côté en pixels après le diviseur ; vide : pas de limite (défaut Spirula 0)
  --growth-factor X         Croissance explicite (> 1); sinon estimation [1.001, 1.05]
  --controlled-growth B     true (défaut) : estimation du facteur ; false : pas de facteur estimé, croissance Spirula native (un facteur explicite reste utilisé)
  --refine-stop-num-iter N  Itérations finales sans densification : arrêt à num-iterations - N (dérivé en --refine-stop-iter)
  --steps-per-save N        Sauvegarde toutes les N itérations (défaut Spirula 2000) ; seul le dernier checkpoint est conservé
  --floater-suppression M   off, mild ou strong
  --depth-supervision-weight N  Poids de la perte de profondeur (vide : désactivée)
  --normal-supervision-weight N Poids de la perte de normales (vide : défaut Spirula)
  --geometry B              true : génère depths/ et normals/ avec spirula geometry (défaut false)
  --geometry-model NAME     moge2-vits|moge2-vitb|moge2-vitl|metric3d-vit-small|metric3d-vit-large|marigold-v2 (défaut moge2-vitb) ; utilisé avec --geometry true
  --warp-spherical-to-pinhole B  true (défaut Spirula) : 360 découpée en vues pinhole ; false : équirectangulaire direct
  --masks-dir PATH          Masques d'entraînement (<image>.png, 255 gardé, 0 masqué)
  --mask-mode MODE          ignore (pixels exclus de la perte) ou empty (appris vides)
  --mask-encoding ENC       grayscale (défaut, 0/255) ou ternary (1 garder, 0 vide, 2 ignorer ; correctif Spirula requis)
  --python-bin PATH
  --export-script PATH
  --export-points PATH      Points COLMAP utilisés pour la BBOX d'export (même repère que le bloc)
  --export-filter-mode MODE apply (default), diagnostic (writes rejected files), off (default exporter only)
  --shape-max-aspect-ratio R  rejette les splats plus allongés que R (>1) et isolés ; off si vide
  --shape-isolation-factor F  seuil d'isolement, multiple de la médiane (>0) ; requis avec R
  --name FILENAME           Nom de sortie (défaut: block.splat)
  --clean
EOF
}

log(){ echo "[run_spirula_block] $*"; }

canonical_path() {
  python3 - "$1" <<'PY'
from pathlib import Path
import sys
print(Path(sys.argv[1]).resolve())
PY
}

while [[ $# -gt 0 ]]; do
  if [[ "$1" == --*=* ]]; then
    option="${1%%=*}"
    value="${1#*=}"
    shift
    if [[ "$option" == "--long-axis-split-opacity-k" ]]; then
      value="${value//,/ }"
      read -r -a long_axis_split_opacity_k <<< "$value"
      continue
    fi
    set -- "$option" "$value" "$@"
  fi

  case "$1" in
    --spirula-bin) need_arg "$@"; spirula_bin="$2"; shift 2 ;;
    --sparse-dir) need_arg "$@"; sparse_dir="$2"; shift 2 ;;
    --images-dir) need_arg "$@"; images_dir="$2"; shift 2 ;;
    --output-dir) need_arg "$@"; output_dir="$2"; shift 2 ;;
    --train-preset) need_arg "$@"; train_preset="$2"; shift 2 ;;
    --quality) need_arg "$@"; quality="$2"; shift 2 ;;
    --distraction-robustness) need_arg "$@"; distraction_robustness="$2"; shift 2 ;;
    --cap-max) need_arg "$@"; cap_max="$2"; shift 2 ;;
    --splats-per-image) need_arg "$@"; splats_per_image="$2"; shift 2 ;;
    --densify-loss-map-mode) need_arg "$@"; densify_loss_map_mode="$2"; shift 2 ;;
    --densify-score-mode) need_arg "$@"; densify_score_mode="$2"; shift 2 ;;
    --long-axis-split-opacity-k)
      [[ $# -ge 4 ]] || die "--long-axis-split-opacity-k attend A B C"
      long_axis_split_opacity_k=("$2" "$3" "$4")
      shift 4
      ;;
    --min-init-fraction) need_arg "$@"; min_init_fraction="$2"; shift 2 ;;
    --num-iterations) need_arg "$@"; num_iterations="$2"; shift 2 ;;
    --train-resolution-divisor) need_arg "$@"; train_resolution_divisor="$2"; shift 2 ;;
    --max-resolution) need_arg "$@"; max_resolution="$2"; shift 2 ;;
    --growth-factor) need_arg "$@"; growth_factor="$2"; shift 2 ;;
    --controlled-growth) need_arg "$@"; controlled_growth="$2"; shift 2 ;;
    --refine-stop-num-iter) need_arg "$@"; refine_stop_num_iter="$2"; shift 2 ;;
    --steps-per-save) need_arg "$@"; steps_per_save="$2"; shift 2 ;;
    --floater-suppression) need_arg "$@"; floater_suppression="$2"; shift 2 ;;
    --depth-supervision-weight) need_arg "$@"; depth_supervision_weight="$2"; shift 2 ;;
    --normal-supervision-weight) need_arg "$@"; normal_supervision_weight="$2"; shift 2 ;;
    --geometry) need_arg "$@"; geometry="$2"; shift 2 ;;
    --geometry-model) need_arg "$@"; geometry_model="$2"; shift 2 ;;
    --warp-spherical-to-pinhole) need_arg "$@"; warp_spherical="$2"; shift 2 ;;
    --masks-dir) need_arg "$@"; masks_dir="$2"; shift 2 ;;
    --mask-mode) need_arg "$@"; mask_mode="$2"; shift 2 ;;
    --mask-encoding) need_arg "$@"; mask_encoding="$2"; shift 2 ;;
    --python-bin) need_arg "$@"; python_bin="$2"; shift 2 ;;
    --export-script) need_arg "$@"; export_script="$2"; shift 2 ;;
    --export-points) need_arg "$@"; export_points_override="$2"; shift 2 ;;
    --export-filter-mode) need_arg "$@"; export_filter_mode="$2"; shift 2 ;;
    --shape-max-aspect-ratio) need_arg "$@"; shape_max_aspect_ratio="$2"; shift 2 ;;
    --shape-isolation-factor) need_arg "$@"; shape_isolation_factor="$2"; shift 2 ;;
    --name) need_arg "$@"; export_name="$2"; shift 2 ;;
    --clean)
      if [[ "${2:-}" == "true" || "${2:-}" == "false" ]]; then
        clean="$2"; shift 2
      else
        clean=true; shift
      fi
      ;;
    -h|--help) usage; exit 0 ;;
    *) die "Argument inconnu : $1" ;;
  esac
done

[[ -n "$sparse_dir" ]] || die "--sparse-dir requis"
[[ -n "$images_dir" ]] || die "--images-dir requis"
[[ -n "$output_dir" ]] || die "--output-dir requis"
[[ -d "$sparse_dir" ]] || die "Bloc introuvable : $sparse_dir"
[[ -d "$images_dir" ]] || die "Images introuvables : $images_dir"

# Le fichier doit rester directement dans le dossier splats.
[[ -n "$export_name" && "$export_name" != */* ]] ||  die "--name doit être un nom de fichier, sans chemin"
[[ "$export_name" == *.splat ]] ||  die "--name doit se terminer par .splat"


case "$clean" in
  true|1|yes|on) clean=true ;;
  false|0|no|off) clean=false ;;
  *) die "TRAIN_CLEAN invalide : $clean" ;;
esac
case "$quality" in
  ""|low|medium|high|ultra) ;;
  *) die "--quality doit être low, medium, high ou ultra." ;;
esac
case "$distraction_robustness" in
  off|mild|strong) ;;
  *) die "--distraction-robustness doit être off, mild ou strong." ;;
esac
for value in "$sp_use_ppisp" "$sp_ppisp_exposure_from_exif" "$sp_use_bilateral_grid"; do
  [[ -z "$value" || "$value" == true || "$value" == false ]] ||
    die "Les paramètres booléens TRAIN_SP_* doivent être vides, true ou false."
done
case "$sp_ppisp_param_type" in
  ""|original|rqs|no_crf|no_crf_clamp|no_crf_no_vig|no_crf_no_vig_clamp) ;;
  *) die "TRAIN_SP_PPISP_PARAM_TYPE invalide : $sp_ppisp_param_type" ;;
esac
case "$sp_bilagrid_type" in
  ""|affine|ppisp|loglinear) ;;
  *) die "TRAIN_SP_BILAGRID_TYPE invalide : $sp_bilagrid_type" ;;
esac

is_positive_integer "$num_iterations" ||
  die "--num-iterations doit être un entier > 0"

if [[ -n "$cap_max" ]]; then
  is_positive_integer "$cap_max" || die "--cap-max doit être un entier > 0"
fi
if [[ -n "$splats_per_image" ]]; then
  is_positive_integer "$splats_per_image" || die "TRAIN_SP_SPLATS_PER_IMAGE doit être un entier > 0"
  [[ -n "$cap_max" ]] || die "TRAIN_SP_SPLATS_PER_IMAGE exige TRAIN_SP_CAP_MAX ou --cap-max."
fi

if [[ -n "$train_resolution_divisor" ]]; then
  is_nonnegative_integer "$train_resolution_divisor" ||
    die "--train-resolution-divisor doit être un entier >= 0"
fi
if [[ -n "$max_resolution" ]]; then
  is_nonnegative_integer "$max_resolution" ||
    die "TRAIN_SP_MAX_RESOLUTION doit être vide ou un entier >= 0"
fi

if [[ -n "$growth_factor" ]]; then
  is_number "$growth_factor" && awk -v x="$growth_factor" 'BEGIN { exit !(x > 1) }' ||
    die "--growth-factor doit être un nombre > 1"
fi
for value in "$refine_stop_num_iter"; do
  [[ -z "$value" ]] || is_nonnegative_integer "$value" ||
    die "--refine-stop-num-iter attend un entier >= 0"
done
[[ -z "$steps_per_save" ]] || [[ "$steps_per_save" =~ ^[1-9][0-9]*$ ]] ||
  die "--steps-per-save attend un entier > 0"
case "$floater_suppression" in
  ""|off|mild|strong) ;;
  *) die "--floater-suppression attend off, mild ou strong" ;;
esac

photometric_signature="$(printf 'use_ppisp=%s\nppisp_param_type=%s\nppisp_exposure_from_exif=%s\nuse_bilateral_grid=%s\nbilagrid_type=%s' \
  "$sp_use_ppisp" "$sp_ppisp_param_type" "$sp_ppisp_exposure_from_exif" \
  "$sp_use_bilateral_grid" "$sp_bilagrid_type")"
photometric_signature_file="$output_dir/train_sp_photometric.txt"

if [[ -n "$min_init_fraction" ]]; then
  is_number "$min_init_fraction" || die "--min-init-fraction invalide"
fi
case "$warp_spherical" in
  ""|true|false) ;;
  *) die "TRAIN_SP_WARP_SPHERICAL doit être vide, true ou false." ;;
esac
case "$mask_mode" in
  ignore|empty) ;;
  *) die "--mask-mode attend ignore ou empty" ;;
esac
case "$mask_encoding" in
  grayscale|ternary) ;;
  *) die "--mask-encoding attend grayscale ou ternary" ;;
esac
if [[ "$mask_encoding" == ternary ]]; then
  help_all="$("$spirula_bin" train --help-all 2>&1 || true)"
  [[ "$help_all" == *"--mask-encoding"* ]] ||
    die "Spirula ne prend pas --mask-encoding : installer le correctif install/spirula/patch (TRAIN_MASK_ENCODING=ternary)."
fi
if [[ -n "$masks_dir" ]]; then
  [[ -d "$masks_dir" ]] || die "Masques introuvables : $masks_dir"
  masks_dir="$(canonical_path "$masks_dir")"
fi

if [[ ${#long_axis_split_opacity_k[@]} -gt 0 ]]; then
  [[ ${#long_axis_split_opacity_k[@]} -eq 3 ]] ||
    die "--long-axis-split-opacity-k attend exactement 3 valeurs"
  for value in "${long_axis_split_opacity_k[@]}"; do
    is_number "$value" || die "Valeur opacity invalide : $value"
  done
fi

sparse_dir="$(canonical_path "$sparse_dir")"
images_dir="$(canonical_path "$images_dir")"
output_dir="$(canonical_path "$output_dir")"
export_script="$(canonical_path "$export_script")"

if [[ "$spirula_bin" == */* ]]; then
  spirula_bin="$(canonical_path "$spirula_bin")"
  [[ -x "$spirula_bin" ]] || die "Exécutable introuvable : $spirula_bin"
else
  spirula_bin="$(command -v "$spirula_bin")" || die "Spirula introuvable"
fi

command -v "$python_bin" >/dev/null 2>&1 ||
  die "Python introuvable : $python_bin"

[[ -f "$export_script" ]] || die "Script d'export introuvable : $export_script"
default_export_script="$(canonical_path "$script_dir/../../export/export_ply.py")"
if [[ "$export_script" == "$default_export_script" && -n "${MAX_WORLD_SCALE:-}" ]]; then
  die "MAX_WORLD_SCALE impose une limite absolue : le nouveau filtre ne l'accepte pas. Retirer cette variable ou utiliser export_ply_legacy.py via --export-script."
fi
case "$export_filter_mode" in
  diagnostic|apply|off) ;;
  *) die "Mode d'export invalide : $export_filter_mode (diagnostic, apply, off)" ;;
esac
if [[ -n "$shape_max_aspect_ratio" || -n "$shape_isolation_factor" ]]; then
  [[ -n "$shape_max_aspect_ratio" && -n "$shape_isolation_factor" ]] ||
    die "--shape-max-aspect-ratio et --shape-isolation-factor doivent être fournis ensemble."
  [[ "$shape_max_aspect_ratio" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
    awk -v v="$shape_max_aspect_ratio" 'BEGIN { exit !(v > 1) }' ||
    die "--shape-max-aspect-ratio doit être un nombre > 1 : $shape_max_aspect_ratio"
  [[ "$shape_isolation_factor" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
    awk -v v="$shape_isolation_factor" 'BEGIN { exit !(v > 0) }' ||
    die "--shape-isolation-factor doit être un nombre > 0 : $shape_isolation_factor"
fi

model_ext=""
for ext in bin txt; do
  if [[ -f "$sparse_dir/cameras.$ext" &&
        -f "$sparse_dir/images.$ext" &&
        -f "$sparse_dir/points3D.$ext" ]]; then
    model_ext="$ext"
    break
  fi
done
[[ -n "$model_ext" ]] || die "Modèle COLMAP incomplet dans $sparse_dir"
if [[ -n "$splats_per_image" ]]; then
  cap_max="$("$python_bin" "$script_dir/../splat_budget.py" \
    --sparse "$sparse_dir" --cap-max "$cap_max" --splats-per-image "$splats_per_image")"
fi

refine_stop_iter=""
if [[ -n "$refine_stop_num_iter" ]]; then
  refine_stop_iter=$(( num_iterations > refine_stop_num_iter ? num_iterations - refine_stop_num_iter : 0 ))
fi
if [[ -z "$growth_factor" && "$controlled_growth" == true ]]; then
  # Spirula grows at multiples of 100 strictly after 500 and before the stop.
  growth_estimate="$(LC_ALL=C awk \
    -v total="$num_iterations" \
    -v stop_iter="${refine_stop_iter:-14000}" \
    -v stop_tail="${refine_stop_num_iter:-2500}" \
    -v fraction="${min_init_fraction:-0.1}" 'BEGIN {
      if (fraction <= 0) exit 1
      if (fraction > 1) fraction = 1
      stop = total - stop_tail
      if (stop_iter > stop) stop = stop_iter
      if (stop > total) stop = total
      last = int((stop - 1) / 100) * 100
      cycles = int((last - 600) / 100) + 1
      if (cycles <= 0) exit 2
      raw = exp(log(1 / fraction) / cycles)
      factor = raw
      if (factor < 1.001) factor = 1.001
      if (factor > 1.05) factor = 1.05
      printf "%.12f %.12f %d %d %.12g\n", factor, raw, cycles, stop, fraction
    }')" || die "Estimation TRAIN_SP_GROWTH_FACTOR impossible : fraction initiale > 0 et au moins un cycle de croissance requis ; définir un facteur explicite ou modifier le calendrier."
  read -r growth_factor growth_raw growth_cycles growth_stop growth_fraction <<< "$growth_estimate"
  log "TRAIN_SP_GROWTH_FACTOR estimé : $growth_factor ($growth_cycles cycles avant le pas $growth_stop ; fraction initiale supposée $growth_fraction du budget ; plafond effectif ${cap_max:-non borné})."
  if awk -v x="$growth_raw" 'BEGIN { exit !(x < 1.001 || x > 1.05) }'; then
    echo "[AVERTISSEMENT] Facteur théorique $growth_raw borné à $growth_factor ; l'arrivée au plafond à l'arrêt de croissance n'est pas garantie." >&2
  fi
fi

mkdir -p "$output_dir"

lock_dir="$output_dir/.training_lock"
lock_helper="$script_dir/../../libs/python/pipeline_lock.py"
"$python_bin" "$lock_helper" "$lock_dir" --pid "$$" --resume "${PIPELINE_RESUME:-false}" --ignore "${REMOVE_LOCKS:-false}" --workspace "${OUTPUT_DIR:-$output_dir}"
trap '"$python_bin" "$lock_helper" "$lock_dir" --pid "$$" --release' EXIT

splats_dir="$output_dir/splats"
train_done_file="$output_dir/.train_done"
export_done_file="$output_dir/.export_done"

export_points="$output_dir/sparse/0/points3D.bin"
if [[ -n "$export_points_override" ]]; then
  export_points="$(canonical_path "$export_points_override")"
  [[ -s "$export_points" ]] || die "Points COLMAP pour l'export absents ou vides : $export_points"
fi
world_splat="$splats_dir/$export_name"

iteration_count=$((10#$num_iterations))
# Spirula écrit le checkpoint à chaque save (chkpt_step-<N>.ply/.tar) sans rien supprimer :
# pendant l'entraînement, on ne garde que la paire la plus récente.
prune_old_checkpoints() {
  local f step newest=""
  shopt -s nullglob
  for f in "$chkpt_dir"/*_step-*.ply; do
    step="${f##*_step-}"
    step="${step%.ply}"
    if [[ -z "$newest" ]] || (( 10#$step > 10#$newest )); then
      newest="$step"
    fi
  done
  if [[ -n "$newest" ]]; then
    for f in "$chkpt_dir"/*_step-*.ply "$chkpt_dir"/*_step-*.tar; do
      step="${f##*_step-}"
      step="${step%.*}"
      if (( 10#$step < 10#$newest )); then
        rm -f -- "$f"
      fi
    done
  fi
  shopt -u nullglob
  prune_old_step_checkpoints
}
# Spirula (save-full-checkpoint) écrit un dossier step-<N>.ckpt par sauvegarde : on ne garde que le
# plus récent, et seulement une fois qu'il est complet, pour ne pas perdre la reprise.
prune_old_step_checkpoints() {
  local dirs=() i
  shopt -s nullglob
  dirs=("$chkpt_dir"/step-*.ckpt)
  shopt -u nullglob
  (( ${#dirs[@]} > 1 )) || return 0
  local newest="${dirs[${#dirs[@]}-1]}"
  [[ -s "$newest/splat.ply" && -s "$newest/state.tar" ]] || return 0
  for ((i = 0; i < ${#dirs[@]} - 1; i++)); do
    rm -rf -- "${dirs[i]}"
  done
}
keep_latest_checkpoint_while_training() {
  while true; do
    prune_old_checkpoints
    sleep 2
  done
}

# Spirula écrit dans splats/chkpt/ ; le .ply final est exporté dans splats/.
chkpt_dir="$splats_dir/chkpt"
export_transform="$chkpt_dir/scene_transform.json"
# Le PLY final vit dans splats/ une fois publié ; sinon dans chkpt/ (fin d'entraînement non publiée).
resolve_final_ply() {
  local plys=()
  shopt -s nullglob
  # Zéro-padding : le dernier élément du glob est le step le plus récent.
  plys=("$chkpt_dir"/step-*.ckpt/splat.ply)
  (( ${#plys[@]} )) || plys=("$splats_dir"/*_step-*.ply)
  (( ${#plys[@]} )) || plys=("$chkpt_dir"/*_step-*.ply)
  # Spirula en latest-only écrit parfois un PLY final sans numéro de step (<nom>.ply).
  (( ${#plys[@]} )) || plys=("$chkpt_dir"/*.ply)
  # PLY final déjà publié (sans numéro de step) dans splats/.
  (( ${#plys[@]} )) || plys=("$splats_dir"/*.ply)
  shopt -u nullglob
  if (( ${#plys[@]} == 0 )); then
    final_ckpt=""
  else
    final_ckpt="${plys[${#plys[@]}-1]}"
  fi
}
publish_final_ply() {
  local target
  [[ "$(dirname -- "$final_ckpt")" != "$splats_dir" ]] || return 0
  if [[ "$(basename -- "$final_ckpt")" == splat.ply ]]; then
    target="$splats_dir/chkpt_$(basename -- "$(dirname -- "$final_ckpt")" .ckpt).ply"
  else
    target="$splats_dir/$(basename -- "$final_ckpt")"
  fi
  mv -f -- "$final_ckpt" "$target"
  final_ckpt="$target"
}
resolve_final_ply

mark_train_done() {
  {
    printf 'finished_at=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    printf 'reason=%s\n' "$1"
    printf 'iterations=%s\n' "$iteration_count"
  } > "$train_done_file"
}

mark_export_done() {
  {
    printf 'finished_at=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    printf 'reason=%s\n' "$1"
    printf 'output=%s\n' "$world_splat"
  } > "$export_done_file"
}

finalize_training() {
  local finalize_lock="$output_dir/.train_finalize.lock"
  "$python_bin" "$lock_helper" "$finalize_lock" --pid "$$" --resume "${PIPELINE_RESUME:-false}" --ignore "${REMOVE_LOCKS:-false}" --workspace "${OUTPUT_DIR:-$output_dir}"
  resolve_final_ply
  [[ -s "$final_ckpt" ]] ||
    die "Entraînement terminé mais PLY final Spirula introuvable dans $chkpt_dir"
  publish_final_ply
  mark_train_done "$1"
  "$python_bin" "$lock_helper" "$finalize_lock" --pid "$$" --release
}

export_world_splat() {
  [[ -s "$final_ckpt" ]] || die "Checkpoint final absent ou vide : $final_ckpt"
  [[ -s "$export_transform" ]] || die "Transformation entraînement absente : $export_transform"
  [[ -s "$export_points" ]] || die "Points COLMAP binaires absents : $export_points"

  local max_world_scale="${MAX_WORLD_SCALE:-}"
  local min_opacity="${MIN_OPACITY:-0}"
  [[ -z "$max_world_scale" ]] || is_number "$max_world_scale" ||
    die "MAX_WORLD_SCALE invalide : $max_world_scale"
  is_number "$min_opacity" || die "MIN_OPACITY invalide : $min_opacity"
  
  local export_cmd=(
      "$python_bin" "$export_script"
      --input "$final_ckpt"
      --points "$export_points"
      --transform "$export_transform"
      --output "$world_splat"
      --format splat
      --min-opacity "$min_opacity"
      --batch-size 200000
      --overwrite
  )
  [[ -z "$max_world_scale" ]] || export_cmd+=(--max-world-scale "$max_world_scale")
  if [[ "$export_script" == "$default_export_script" ]]; then
    export_cmd+=(--filter-mode "$export_filter_mode")
    if [[ -n "$shape_max_aspect_ratio" ]]; then
      export_cmd+=(--max-aspect-ratio "$shape_max_aspect_ratio" --isolation-factor "$shape_isolation_factor")
    fi
  fi

  local export_command
  export_command="$(printf '%q ' "${export_cmd[@]}")"
  if [[ "${PIPELINE_RESUME:-false}" == true && -f "$export_done_file" &&
        -s "$world_splat" && -f "$output_dir/export_command.sh" &&
        "$(cat "$output_dir/export_command.sh")" == "$export_command" ]]; then
    log "Export déjà terminé et commande inchangée : $world_splat"
    return
  fi
  log "Nettoyage + conversion monde -> .splat"
  log "Points COLMAP pour la BBOX d'export : $export_points"
  printf '%q ' "${export_cmd[@]}" > "$output_dir/export_command.sh"
  printf '\n' >> "$output_dir/export_command.sh"

  log "Export .splat en cours : $final_ckpt -> $world_splat"
  rm -f -- "$export_done_file"
  "${export_cmd[@]}" 2>&1 | tee "$output_dir/export.log"

  [[ -s "$world_splat" ]] || die "Export absent ou vide : $world_splat"
  # Publie la transformation à l'emplacement attendu par l'orchestrateur (splats/scene_transform.json).
  cp -- "$export_transform" "$splats_dir/scene_transform.json"
  mark_export_done "completed_export"
  log "Export .splat terminé : $world_splat"
  log "Marqueur export : $export_done_file"
}

masks_signature_file="$output_dir/train_masks.txt"
resume_checkpoint=""
masks_signature="masks=none"
if [[ -n "$masks_dir" ]]; then
  [[ -s "$masks_dir/masks.json" ]] || die "masks.json absent dans $masks_dir"
  masks_settings="$("$python_bin" -c 'import json, sys
print(json.dumps(json.load(open(sys.argv[1], encoding="utf-8"))["settings"], sort_keys=True))' \
    "$masks_dir/masks.json")" || die "masks.json illisible : $masks_dir/masks.json"
  masks_encoding="$("$python_bin" -c 'import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["settings"].get("encoding", "grayscale"))' \
    "$masks_dir/masks.json")" || die "masks.json illisible : $masks_dir/masks.json"
  [[ "$masks_encoding" == "$mask_encoding" ]] ||
    die "Masques en encodage $masks_encoding (dans $masks_dir) mais TRAIN_MASK_ENCODING=$mask_encoding : aligner la configuration sur le dossier de masques."
  masks_signature="$(printf 'masks=%s\nmode=%s\nsettings=%s' "$masks_dir" "$mask_mode" "$masks_settings")"
fi

if [[ "$clean" == false ]]; then
  resolve_final_ply
  training_finished=false
  if [[ -f "$train_done_file" ]]; then
    training_finished=true
  elif [[ "${PIPELINE_RESUME:-false}" == true && -s "$final_ckpt" && -f "$output_dir/train.log" ]] &&
       grep -q "Entraînement terminé" "$output_dir/train.log"; then
    training_finished=true
    log "Entraînement terminé avant interruption (PLY final présent) : finalisation sans réentraîner."
  fi
  if [[ -s "$final_ckpt" && "$training_finished" == true ]]; then
    log "Checkpoint final déjà présent. Entraînement ignoré."
    previous_photometric_signature=""
    [[ ! -f "$photometric_signature_file" ]] ||
      previous_photometric_signature="$(cat "$photometric_signature_file")"
    if [[ -z "$previous_photometric_signature" ]]; then
      echo "[AVERTISSEMENT] Les paramètres photométriques Spirula du checkpoint ne sont pas connus ; --clean pour les appliquer avec certitude." >&2
    elif [[ "$previous_photometric_signature" != "$photometric_signature" ]]; then
      echo "[AVERTISSEMENT] Ce checkpoint a été entraîné avec d'autres paramètres photométriques Spirula (voir $photometric_signature_file) ; --clean pour réentraîner." >&2
    fi
    previous_signature="masks=none"
    [[ ! -f "$masks_signature_file" ]] || previous_signature="$(cat "$masks_signature_file")"
    if [[ "$previous_signature" != "$masks_signature" ]]; then
      echo "[AVERTISSEMENT] Ce bloc a été entraîné avec d'autres masques (voir $masks_signature_file) ; --clean pour réentraîner." >&2
    fi
    finalize_training "found_final_ckpt"
    export_world_splat
    exit 0
  fi

  if [[ -f "$train_done_file" ]]; then
    [[ "${PIPELINE_RESUME:-false}" == true ]] ||
      die ".train_done présent mais checkpoint final absent : $final_ckpt"
    mv -- "$train_done_file" "$train_done_file.interrupted-$(date -u '+%Y%m%dT%H%M%S')-$$"
    log "Marqueur train sans checkpoint final : vérification des checkpoints intermédiaires."
  fi

  if [[ -d "$splats_dir" ]]; then
    [[ "${PIPELINE_RESUME:-false}" == true ]] ||
      die "Sortie partielle détectée ($splats_dir). Utiliser PIPELINE_RESUME=true ou --clean."
    [[ ! -f "$masks_signature_file" || "$(cat "$masks_signature_file")" == "$masks_signature" ]] ||
      die "Masques modifiés depuis le checkpoint partiel ; reprise refusée. Supprimer le dossier d'entraînement du bloc puis relancer : rm -rf \"$output_dir\" (ou --clean / TRAIN_CLEAN=true). Les SfM et géoréférencements sont conservés."
    [[ ! -f "$photometric_signature_file" || "$(cat "$photometric_signature_file")" == "$photometric_signature" ]] ||
      die "Paramètres photométriques modifiés depuis le checkpoint partiel ; reprise refusée."
    resume_checkpoint="$("$python_bin" "$script_dir/../../sfm/resume.py" "$chkpt_dir" --training-checkpoint)"
    if [[ -n "$resume_checkpoint" ]]; then
      log "Reprise du checkpoint : $resume_checkpoint"
    else
      partial_backup="$output_dir/interrupted-$(date -u '+%Y%m%dT%H%M%S')-$$"
      mkdir "$partial_backup"
      mv -- "$splats_dir" "$partial_backup/splats"
      log "Aucun checkpoint complet reprenable ; artefacts conservés : $partial_backup"
      log "Redémarrage de ce bloc uniquement."
    fi
  fi
fi

if [[ "$clean" == true ]]; then
  rm -rf -- "$splats_dir"
  rm -f -- "$train_done_file" "$export_done_file" "$photometric_signature_file"
fi

[[ ! -L "$output_dir/sparse" ]] || die "$output_dir/sparse ne doit pas être un lien symbolique"
[[ ! -L "$output_dir/sparse/0" ]] || die "$output_dir/sparse/0 ne doit pas être un lien symbolique"
mkdir -p "$output_dir/sparse/0"

for name in cameras images points3D rigs frames; do
  rm -f -- "$output_dir/sparse/0/$name.bin" "$output_dir/sparse/0/$name.txt"
done

for name in cameras images points3D; do
  cp "$sparse_dir/$name.$model_ext" "$output_dir/sparse/0/$name.$model_ext"
done

for name in rigs frames; do
  if [[ -f "$sparse_dir/$name.$model_ext" ]]; then
    cp "$sparse_dir/$name.$model_ext" "$output_dir/sparse/0/$name.$model_ext"
  fi
done

# Repère du géoréférencement : sans lui, le bloc entraîné n'est pas recalable dans une vue géoréférencée.
if [[ -f "$sparse_dir/gauge.txt" ]]; then
  cp "$sparse_dir/gauge.txt" "$output_dir/sparse/0/gauge.txt"
fi

if [[ -f "$sparse_dir/image_membership.json" ]]; then
  cp "$sparse_dir/image_membership.json" "$output_dir/image_membership.json"
fi

images_link="$output_dir/images"
if [[ -L "$images_link" ]]; then
  existing="$(canonical_path "$images_link")"
  [[ "$existing" == "$images_dir" ]] ||
    die "$images_link pointe vers une autre source : $existing"
elif [[ -e "$images_link" ]]; then
  die "$images_link existe et n'est pas un lien symbolique"
else
  ln -s "$images_dir" "$images_link"
fi

masks_link="$output_dir/masks"
if [[ -L "$masks_link" ]]; then
  rm -f -- "$masks_link"
elif [[ -e "$masks_link" ]]; then
  die "$masks_link existe et n'est pas un lien symbolique (Spirula le chargerait)"
fi
[[ -z "$masks_dir" ]] || ln -s "$masks_dir" "$masks_link"

case "$geometry" in true|false) ;; *) die "TRAIN_SP_GEOMETRY doit être true ou false." ;; esac
positive_weight() { [[ -n "$1" ]] && awk -v x="$1" 'BEGIN { exit !(x ~ /^[0-9]+([.][0-9]+)?$/ && x + 0 > 0) }'; }
depth_on=false
normal_on=true
positive_weight "$depth_supervision_weight" && depth_on=true
if [[ -n "$normal_supervision_weight" ]] && ! positive_weight "$normal_supervision_weight"; then
  normal_on=false
fi
if [[ "$geometry" == true && ( "$depth_on" == true || "$normal_on" == true ) ]]; then
  geometry_args=(--model "$geometry_model")
  [[ "$depth_on" != true ]] || geometry_args+=(--depth)
  [[ "$normal_on" == true ]] || geometry_args+=(--no-normal)
  log "Cartes de géométrie : modèle $geometry_model (spirula geometry)"
  "$spirula_bin" geometry "$output_dir" "${geometry_args[@]}" ||
    die "spirula geometry a échoué sur $output_dir"
fi
roi_args=()
if [[ -n "$roi_sparse_dilate" ]]; then
  [[ "$roi_sparse_dilate" =~ ^[0-9]+([.][0-9]+)?$ ]] ||
    die "TRAIN_SP_ROI_SPARSE_DILATE doit être un nombre positif ou nul : $roi_sparse_dilate"
  "$python_bin" "$script_dir/../sparse_roi.py" --sparse "$output_dir/sparse/0" \
    --output "$output_dir/roi/sparse_bbox.json" --dilate "$roi_sparse_dilate" ||
    die "Région ROI du sparse impossible pour $output_dir/sparse/0"
  roi_args=(--roi-region roi/sparse_bbox.json)
fi
depth_flag=()
normal_flag=()
if [[ "$depth_on" == true && -d "$output_dir/depths" ]]; then
  depth_flag=(--depth-supervision-weight "$depth_supervision_weight")
fi
if [[ -n "$normal_supervision_weight" && -d "$output_dir/normals" ]]; then
  normal_flag=(--normal-supervision-weight "$normal_supervision_weight")
fi

cmd=(
  "$spirula_bin" train "$train_preset"
  --data "$output_dir"
  --data-format colmap
  --colmap-recon-dir sparse/0
  --image-dir images
  --output-dir-prefix "$splats_dir"
  --output-dir-name chkpt
  --lang fr
  --disable-viewer 1
  --keep-viewer-alive 0
  --save-full-checkpoint 1
)

[[ -z "$quality" ]] || cmd+=(--quality "$quality")
[[ -z "$resume_checkpoint" ]] || cmd+=(--resume "$resume_checkpoint")
cmd+=(--distraction-robustness "$distraction_robustness")
[[ -z "$cap_max" ]] || cmd+=(--cap-max "$cap_max")
[[ -z "$densify_loss_map_mode" ]] || cmd+=(--densify-loss-map-mode "$densify_loss_map_mode")
[[ -z "$densify_score_mode" ]] || cmd+=(--densify-score-mode "$densify_score_mode")
[[ -z "$min_init_fraction" ]] || cmd+=(--min-init-fraction "$min_init_fraction")
[[ -z "$num_iterations" ]] || cmd+=(--num-iterations "$num_iterations")
[[ -z "$train_resolution_divisor" ]] || cmd+=(--train-resolution-divisor "$train_resolution_divisor")
[[ -z "$max_resolution" ]] || cmd+=(--max-resolution "$max_resolution")
[[ -z "$growth_factor" ]] || cmd+=(--growth-factor "$growth_factor")
[[ -z "$refine_stop_iter" ]] || cmd+=(--refine-stop-iter "$refine_stop_iter")
[[ -z "$refine_stop_num_iter" ]] || cmd+=(--refine-stop-num-iter "$refine_stop_num_iter")
[[ -z "$steps_per_save" ]] || cmd+=(--steps-per-save "$steps_per_save")
cmd+=(--save-only-latest-checkpoint 0)
[[ -z "$floater_suppression" ]] || cmd+=(--floater-suppression "$floater_suppression")
[[ -z "$warp_spherical" ]] || cmd+=(--warp-spherical-to-pinhole "$warp_spherical")
cmd+=(${depth_flag[@]+"${depth_flag[@]}"} ${normal_flag[@]+"${normal_flag[@]}"} ${roi_args[@]+"${roi_args[@]}"})
for pair in \
  "use-ppisp:$sp_use_ppisp" \
  "ppisp-exposure-from-exif:$sp_ppisp_exposure_from_exif" \
  "use-bilateral-grid:$sp_use_bilateral_grid"; do
  flag="${pair%%:*}"
  value="${pair#*:}"
  [[ -z "$value" ]] || {
    [[ "$value" != true ]] || value=1
    [[ "$value" != false ]] || value=0
    cmd+=("--$flag" "$value")
  }
done
[[ -z "$sp_ppisp_param_type" ]] ||
  cmd+=(--ppisp-param-type "$sp_ppisp_param_type")
[[ -z "$sp_bilagrid_type" ]] || cmd+=(--bilagrid-type "$sp_bilagrid_type")

if [[ -n "$masks_dir" && "$mask_encoding" == ternary ]]; then
  cmd+=(--mask-dir masks --load-masks 1 --mask-mode segment_and_ignore --mask-encoding ternary)
elif [[ -n "$masks_dir" ]]; then
  apply_loss_for_mask=0
  [[ "$mask_mode" != empty ]] || apply_loss_for_mask=1
  cmd+=(--mask-dir masks --load-masks 1 --apply-loss-for-mask "$apply_loss_for_mask")
else
  cmd+=(--load-masks 0)
fi

if [[ ${#long_axis_split_opacity_k[@]} -gt 0 ]]; then
  cmd+=(--long-axis-split-opacity-k "${long_axis_split_opacity_k[@]}")
fi

log "Spirula : $spirula_bin"
log "Bloc    : $sparse_dir"
log "Images  : $images_dir"
log "Sortie  : $output_dir"
log "Preset  : $train_preset"
[[ -z "$masks_dir" ]] || log "Masques : $masks_dir (mode $mask_mode)"

printf '%q ' "${cmd[@]}" > "$output_dir/train_command.sh"
printf '\n' >> "$output_dir/train_command.sh"

rm -f -- "$train_done_file" "$export_done_file"
printf '%s\n' "$masks_signature" > "$masks_signature_file"

spirula_status=0
keep_latest_checkpoint_while_training >/dev/null 2>&1 &
pruner_pid=$!

if command -v stdbuf >/dev/null 2>&1; then
  stdbuf -oL -eL "${cmd[@]}" 2>&1 | tee "$output_dir/train.log" || spirula_status=$?
else
  "${cmd[@]}" 2>&1 | tee "$output_dir/train.log" || spirula_status=$?
fi
kill "$pruner_pid" 2>/dev/null || true
wait "$pruner_pid" 2>/dev/null || true
if [[ "$spirula_status" -ne 0 ]]; then
  grep -q "Entraînement terminé" "$output_dir/train.log" ||
    die "Spirula a échoué (code $spirula_status) : voir $output_dir/train.log"
  echo "[AVERTISSEMENT] Spirula a quitté avec le code $spirula_status après la fin de l'entraînement (plantage à la sortie) ; résultat conservé." >&2
fi
prune_old_checkpoints
finalize_training "completed_training"
printf '%s\n' "$photometric_signature" > "$photometric_signature_file"
log "Entraînement terminé. PLY final : $final_ckpt"
log "Marqueur train : $train_done_file"

export_world_splat
