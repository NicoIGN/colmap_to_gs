#!/usr/bin/env bash
# Shared configuration primitives; sourced by the source-specific validators.

config_error() {
  printf '[ERREUR] Configuration : %s\n' "$*" >&2
  config_errors=$((config_errors + 1))
}

# 2154, epsg:2154 ou EPSG:2154 -> EPSG:2154 (sans majuscule : bash 3.2 de macOS).
normalize_crs() {
  local value
  value="$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')"
  value="${value#EPSG:}"
  [[ "$value" =~ ^[1-9][0-9]*$ ]] || return 1
  printf 'EPSG:%s\n' "$value"
}

# Charge TOUS les défauts partagés (config/defaults), puis le différentiel du pipeline.
# Une variable déjà définie par l'appelant (environnement, config exportée) est conservée.
# À appeler avant de sourcer la configuration utilisateur, qui a le dernier mot.
load_pipeline_defaults() {
  local repo_root="$1" pipeline="$2" file name i
  local -a files=() names=() flags=() values=()
  for file in "$repo_root"/config/defaults/*.default.sh "$repo_root/tools/$pipeline/config.default.sh"; do
    [[ -f "$file" ]] && files+=("$file")
  done
  for file in ${files[@]+"${files[@]}"}; do
    while IFS= read -r name; do names+=("$name"); done < <(sed -n 's/^\([A-Z][A-Z0-9_]*\)=.*/\1/p' "$file")
  done
  for name in ${names[@]+"${names[@]}"}; do
    if [[ "${!name+x}" == x ]]; then
      flags+=(1); values+=("${!name}")
    else
      flags+=(0); values+=("")
    fi
  done
  for file in ${files[@]+"${files[@]}"}; do
    source "$file"
  done
  for ((i = 0; i < ${#names[@]}; i++)); do
    [[ "${flags[$i]}" == 1 ]] || continue
    printf -v "${names[$i]}" '%s' "${values[$i]}"
  done
}

config_choice() {
  local name="$1" value="$2" allowed="$3"
  case "|$allowed|" in
    *"|$value|"*) ;;
    *) config_error "$name='$value' invalide ; valeurs autorisées : $allowed." ;;
  esac
}

config_positive_integer() {
  [[ "$2" =~ ^[1-9][0-9]*$ ]] ||
    config_error "$1='$2' doit être un entier strictement positif."
}

config_crs() {
  local normalized
  normalized="$(normalize_crs "$2")" ||
    config_error "$1='$2' doit être un code EPSG (ex. 2154, epsg:2154 ou EPSG:2154)."
  printf -v "$1" '%s' "$normalized"
}

validate_bbox_config() {
  local value="${BBOX:-}"
  config_crs GEOREF_CRS "${GEOREF_CRS:-EPSG:2154}"
  [[ "${BBOX_MARGIN:-0}" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
    awk -v x="${BBOX_MARGIN:-0}" 'BEGIN { exit !(x >= 0 && (x == 0 || x / 2 < x)) }' ||
    config_error "BBOX_MARGIN doit être un nombre fini positif ou nul."
  [[ -n "$value" ]] || return 0
  awk -v bbox="$value" 'BEGIN {
    if (split(bbox, a, ",") != 4) exit 1
    for (i=1; i<=4; i++)
      if (a[i] !~ /^[[:space:]]*[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]+)?[[:space:]]*$/ ||
          (a[i]+0 != 0 && (a[i]+0)/2 == a[i]+0)) exit 1
    exit !(a[1]+0 < a[3]+0 && a[2]+0 < a[4]+0)
  }' || config_error "BBOX='$value' attend xmin,ymin,xmax,ymax finis avec xmin<xmax et ymin<ymax."
}

init_sfm_geometry_config() {
  local sfm_backend="${1:-${COLMAP_METHOD:-spirula}}"
  SFM_MAX_ERROR="${SFM_MAX_ERROR:-2}"
  SFM_MIN_INLIERS="${SFM_MIN_INLIERS:-30}"
  SFM_MIN_TRI_ANGLE="${SFM_MIN_TRI_ANGLE:-6}"
  if [[ "$sfm_backend" == spirula ]]; then
    SFM_SP_BA_LOSS="${SFM_SP_BA_LOSS:-huber}"
    SFM_SP_BA_LOSS_PARAM="${SFM_SP_BA_LOSS_PARAM:-2}"
  else
    SFM_SP_BA_LOSS="${SFM_SP_BA_LOSS:-}"
    SFM_SP_BA_LOSS_PARAM="${SFM_SP_BA_LOSS_PARAM:-}"
  fi
}

validate_sfm_geometry_config() {
  local sfm_backend="${1:-${COLMAP_METHOD:-spirula}}"
  local inliers="${SFM_MIN_INLIERS:-30}"
  [[ "$inliers" =~ ^[1-9][0-9]*$ ]] &&
    awk -v x="$inliers" 'BEGIN { exit !(x >= 4 && x <= 1000000) }' ||
    config_error "SFM_MIN_INLIERS doit être un entier dans [4,1000000]."
  if [[ "$sfm_backend" == spirula ]]; then
    config_choice SFM_SP_BA_LOSS "${SFM_SP_BA_LOSS:-huber}" 'trivial|huber|cauchy'
  fi
  local name value
  for name in SFM_MAX_ERROR SFM_MIN_TRI_ANGLE; do
    case "$name" in
      SFM_MAX_ERROR) value="${SFM_MAX_ERROR:-2}" ;;
      SFM_MIN_TRI_ANGLE) value="${SFM_MIN_TRI_ANGLE:-6}" ;;
    esac
    [[ "$value" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
      awk -v x="$value" -v name="$name" 'BEGIN {
        if (name == "SFM_MAX_ERROR") exit !(x >= 0.1 && x <= 100)
        exit !(x > 0 && x <= 90)
      }' || config_error "$name hors limites : erreur [0.1,100], angle ]0,90]."
  done
  if [[ "$sfm_backend" == spirula ]]; then
    local loss_scale="${SFM_SP_BA_LOSS_PARAM:-2}"
    [[ "$loss_scale" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
      awk -v x="$loss_scale" 'BEGIN { exit !(x > 0 && x <= 1000) }' ||
      config_error "SFM_SP_BA_LOSS_PARAM hors limites : échelle ]0,1000]."
  fi
}

validate_spirula_photometric_config() {
  local train_backend="${1:-spirula}" sfm_backend="${2:-spirula}"
  local name value
  for name in TRAIN_SP_USE_PPISP TRAIN_SP_USE_BILATERAL_GRID \
    TRAIN_SP_PPISP_EXPOSURE_FROM_EXIF; do
    value="${!name:-}"
    [[ -z "$value" ]] || config_choice "$name" "$value" 'true|false'
    if [[ -n "$value" && "$train_backend" != spirula ]]; then
      config_error "$name est propre à Spirula et exige TRAIN_BACKEND=spirula."
    fi
  done
  value="${TRAIN_SP_PPISP_PARAM_TYPE:-}"
  [[ -z "$value" ]] || config_choice TRAIN_SP_PPISP_PARAM_TYPE "$value" \
    'original|rqs|no_crf|no_crf_clamp|no_crf_no_vig|no_crf_no_vig_clamp'
  [[ -z "$value" || "$train_backend" == spirula ]] ||
    config_error "TRAIN_SP_PPISP_PARAM_TYPE est propre à Spirula et exige TRAIN_BACKEND=spirula."
  value="${TRAIN_SP_BILAGRID_TYPE:-}"
  [[ -z "$value" ]] || config_choice TRAIN_SP_BILAGRID_TYPE "$value" \
    'affine|ppisp|loglinear'
  [[ -z "$value" || "$train_backend" == spirula ]] ||
    config_error "TRAIN_SP_BILAGRID_TYPE est propre à Spirula et exige TRAIN_BACKEND=spirula."

  value="${SFM_SP_IMAGE_EXPOSURE:-}"
  if [[ -n "$value" && ! "$value" =~ ^(auto|[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+))$ ]]; then
    config_error "SFM_SP_IMAGE_EXPOSURE doit être vide, auto ou un nombre de stops."
  fi
  [[ -z "$value" || "$sfm_backend" == spirula ]] ||
    config_error "SFM_SP_IMAGE_EXPOSURE est propre au SfM Spirula."

  value="${SFM_SP_POSITIONS:-}"
  if [[ -n "$value" ]]; then
    [[ "$sfm_backend" == spirula ]] ||
      config_error "SFM_SP_POSITIONS est propre au SfM Spirula."
    [[ -f "$value" ]] || config_error "SFM_SP_POSITIONS introuvable : $value"
    [[ "${SFM_SP_POSITIONS_MODE:-prior}" == prior || "${SFM_SP_POSITIONS_MODE:-}" == gauge ]] ||
      config_error "SFM_SP_POSITIONS_MODE doit valoir prior ou gauge."
    [[ "${SFM_SP_POSITIONS_GPS:-horizontal}" == horizontal || "${SFM_SP_POSITIONS_GPS:-}" == full ]] ||
      config_error "SFM_SP_POSITIONS_GPS doit valoir horizontal ou full."
  fi
}

reject_legacy_config() {
  local entry name replacement failed=0
  [[ -z "${TRAIN_SP_REFINE_STOP_ITER+x}" ]] ||
    die "TRAIN_SP_REFINE_STOP_ITER n'existe plus : utiliser TRAIN_SP_REFINE_STOP_NUM_ITER (itérations sans densification)."
  for entry in \
    SFM_FEATURES:SFM_SP_FEATURES SFM_MATCHER:SFM_SP_MATCHER SFM_PAIRS:SFM_SP_PAIRS \
    SFM_BA_LOSS:SFM_SP_BA_LOSS SFM_BA_LOSS_PARAM:SFM_SP_BA_LOSS_PARAM \
    SFM_PAIR_MAX_DISTANCE:SFM_SP_PAIR_MAX_DISTANCE \
    'SFM_EQUIRECTANGULAR_VIEWS:HLOC_CAMERA_MODEL=EQUIRECTANGULAR (pour les panoramas 360)' \
    TRAIN_PRESET:TRAIN_SP_PRESET TRAIN_QUALITY:TRAIN_SP_QUALITY \
    TRAIN_CAP_MAX:TRAIN_SP_CAP_MAX TRAIN_SPLATS_PER_IMAGE:TRAIN_SP_SPLATS_PER_IMAGE \
    TRAIN_GROWTH_FACTOR:TRAIN_SP_GROWTH_FACTOR \
    TRAIN_REFINE_STOP_ITER:TRAIN_SP_REFINE_STOP_NUM_ITER \
    TRAIN_REFINE_STOP_NUM_ITER:TRAIN_SP_REFINE_STOP_NUM_ITER \
    TRAIN_FLOATER_SUPPRESSION:TRAIN_SP_FLOATER_SUPPRESSION \
    TRAIN_DISTRACTION_ROBUSTNESS:TRAIN_SP_DISTRACTION_ROBUSTNESS \
    NS_PROCESS_DATA_BIN:SFM_NS_PROCESS_DATA_BIN NS_TRAIN_BIN:TRAIN_NS_TRAIN_BIN \
    NS_EXPORT_BIN:TRAIN_NS_EXPORT_BIN NS_DOWNSCALE_FACTOR:TRAIN_NS_DOWNSCALE_FACTOR \
    COLMAP_BIN:SFM_COLMAP_BIN COLMAP_USE_GPU:SFM_COLMAP_USE_GPU \
    COLMAP_MATCHING:SFM_COLMAP_MATCHING \
    BBOX_LAMBERT93:BBOX PANORAMAX_BBOX_LAMBERT93:BBOX \
    PANORAMAX_BBOX:BBOX PANORAMAX_BBOX_EPSG:GEOREF_CRS GRID_CRS:GEOREF_CRS BBOX_CRS:GEOREF_CRS \
    GEOREF_EPSG:GEOREF_CRS \
    SFM_SP_METRIC_POSITIONS:SFM_SP_POSITIONS \
    NUM_BLOCKS:SPLIT_NUM_BLOCKS OVERLAP_MAX_FRACTION:SPLIT_OVERLAP_MAX_FRACTION \
    NUM_ITER:TRAIN_NUM_ITER CAP_MAX:TRAIN_SP_CAP_MAX SPLATS_PER_IMAGE:TRAIN_SP_SPLATS_PER_IMAGE \
    GROWTH_FACTOR:TRAIN_SP_GROWTH_FACTOR REFINE_STOP_ITER:TRAIN_SP_REFINE_STOP_NUM_ITER \
    REFINE_STOP_NUM_ITER:TRAIN_SP_REFINE_STOP_NUM_ITER \
    FLOATER_SUPPRESSION:TRAIN_SP_FLOATER_SUPPRESSION CLEAN_GS:TRAIN_CLEAN \
    QUALITY:TRAIN_SP_QUALITY NUM_ITERATIONS:TRAIN_NUM_ITER CLEAN:TRAIN_CLEAN \
    SAM_ACCEPT_LICENSE:MASKS_ACCEPT_LICENSE SPLAT_NAME:EXPORT_SPLAT_NAME \
    SPLAT_MERGE_STRENGTH:MERGE_STRENGTH SPLAT_CLEANER:POSTPROCESS_CLEANER \
    SPLAT_FILTER_MODE:POSTPROCESS_FILTER_MODE \
    SPLAT_FILTER_SIZE_FACTOR:POSTPROCESS_FILTER_SIZE_FACTOR; do
    name="${entry%%:*}"
    replacement="${entry#*:}"
    if [[ "${!name+x}" == x ]]; then
      printf '[ERREUR] Configuration : ancien paramètre %s interdit ; utiliser %s.\n' \
        "$name" "$replacement" >&2
      failed=1
    fi
  done
  [[ "$failed" -eq 0 ]]
}
