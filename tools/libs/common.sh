#!/usr/bin/env bash
# Shared configuration for local execution and Slurm submission.
source "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../libs/scripts" && pwd)/shell_helpers.sh"

# Modèle SAM 3 par défaut : models/ de spirula-studio (SPIRULA_ROOT, sinon
# dépôt adjacent au projet, puis parent du dossier de SPIRULA_BIN).
default_spirula_model() {
  local root dir candidate files
  local roots=()
  [[ -z "${SPIRULA_ROOT:-}" ]] || roots+=("$SPIRULA_ROOT")
  if [[ -n "${repo_root:-}" ]]; then
    candidate="$(dirname "$repo_root")/spirula-studio"
    [[ "$candidate" == "${SPIRULA_ROOT:-}" ]] || roots+=("$candidate")
  fi
  if [[ "${SPIRULA_BIN:-}" == */* ]]; then
    candidate="$(dirname "$(dirname "$SPIRULA_BIN")")"
    [[ "$candidate" == "${SPIRULA_ROOT:-}" ]] || roots+=("$candidate")
  fi
  for root in "${roots[@]}"; do
    dir="$root/models"
    [[ -d "$dir" ]] || continue
    if [[ -f "$dir/sam3-q4_0.ggml" ]]; then
      printf '%s\n' "$dir/sam3-q4_0.ggml"; return 0
    fi
    shopt -s nullglob
    files=("$dir"/*.ggml)
    shopt -u nullglob
    if [[ ${#files[@]} -eq 1 ]]; then
      printf '%s\n' "${files[0]}"; return 0
    fi
  done
  printf '[ALERTE] Aucun modèle SAM 3 par défaut trouvé dans les dossiers models/ de Spirula Studio ; renseignez TRAIN_MASKS_SPIRULA_MODEL.\n' >&2
}

load_config() {
  local config="$1" images="${2:-}" name replacement directory spirula_candidate
  local config_errors=0
  [[ -f "$config" ]] || die "Configuration introuvable : $config"
  set -a
  source "$repo_root/tools/libs/scripts/pipeline_config.sh"
  load_pipeline_defaults "$repo_root" libs
  source "$config"
  reject_legacy_config || exit 1
  reject_panoramax_params
  init_sfm_geometry_config "${COLMAP_METHOD:-spirula}"
  for name in INPUT_IMAGES_DIR INPUT_RECURSIVE MASKS_SPIRULA_MODEL MASKS_SPIRULA_DEVICE \
    MASKS_LABELS MASKS_CONFIDENCE MASKS_DILATE MASKS_MAX_FRACTION; do
    if [[ "${!name+x}" == x ]]; then
      case "$name" in
        INPUT_IMAGES_DIR) replacement=SFM_IMAGES_DIR ;;
        INPUT_RECURSIVE) replacement=SFM_IMAGES_RECURSIVE ;;
        MASKS_SPIRULA_DEVICE) replacement=SPIRULA_DEVICE ;;
        *) replacement="SFM_$name / TRAIN_$name" ;;
      esac
      die "Ancien paramètre $name : utiliser $replacement."
    fi
  done
  SFM_IMAGES_DIR="${images:-${SFM_IMAGES_DIR:-}}"
  local adjacent_spirula_root="$(dirname "$repo_root")/spirula-studio"
  SPIRULA_ROOT="${SPIRULA_ROOT:-$adjacent_spirula_root}"
  # Un SPIRULA_BIN absent, ou un chemin non exécutable, déclenche la recherche
  # de build*/spirula dans SPIRULA_ROOT puis dans le spirula-studio voisin.
  local configured_spirula_bin="${SPIRULA_BIN:-}"
  if [[ -z "$configured_spirula_bin" ||
        ( "$configured_spirula_bin" == */* && ! -x "$configured_spirula_bin" ) ]]; then
    shopt -s nullglob
    local spirula_roots=("$SPIRULA_ROOT")
    [[ "$adjacent_spirula_root" == "$SPIRULA_ROOT" ]] ||
      spirula_roots+=("$adjacent_spirula_root")
    local spirula_candidates=()
    for directory in "${spirula_roots[@]}"; do
      spirula_candidates+=("$directory"/build*/spirula)
    done
    shopt -u nullglob
    SPIRULA_BIN="${configured_spirula_bin:-spirula}"
    for spirula_candidate in "${spirula_candidates[@]}"; do
      if [[ -x "$spirula_candidate" ]]; then
        SPIRULA_BIN="$spirula_candidate"
        [[ -z "$configured_spirula_bin" ]] ||
          echo "[AVERTISSEMENT] SPIRULA_BIN introuvable ($configured_spirula_bin) : utilisation de $SPIRULA_BIN." >&2
        break
      fi
    done
  fi
  SFM_PREPARE_IMAGES="${SFM_PREPARE_IMAGES:-false}"
  HLOC_NUM_NEIGHBORS="${HLOC_NUM_NEIGHBORS:-20}"
  SFM_CAMERA_MODEL="${SFM_CAMERA_MODEL:-opencv}"
  GEOREF_FROM_EXIF="${GEOREF_FROM_EXIF:-true}"
  if [[ -n "${BBOX:-}" && "$GEOREF_FROM_EXIF" != true &&
        -z "${GEOREF_GPX_FILE:-}" && -z "${SFM_SP_POSITIONS:-}" ]]; then
    die "BBOX exige un géoréférencement : activer GEOREF_FROM_EXIF ou fournir des positions métriques ou un GPX."
  fi
  local default_mask_backend=spirula
  [[ "$TRAIN_BACKEND" != nerfstudio ]] || default_mask_backend=segmentation
  TRAIN_MASKS_BACKEND="${TRAIN_MASKS_BACKEND:-$default_mask_backend}"
  TRAIN_MASKS_PYTHON="${TRAIN_MASKS_PYTHON:-$PYTHON_BIN}"
  TRAIN_MASKS_SPIRULA_MODEL="${TRAIN_MASKS_SPIRULA_MODEL:-$(default_spirula_model)}"
  TRAIN_MASKS_IGNORE_LABELS="${TRAIN_MASKS_IGNORE_LABELS-}"
  TRAIN_MASKS_EMPTY_LABELS="${TRAIN_MASKS_EMPTY_LABELS-sky}"
  inherit_sfm_masks_config
  EXPORT_SPLAT_NAME="${EXPORT_SPLAT_NAME:-scene.splat}"
  SLURM_PARTITION="${SLURM_PARTITION:-jz}"
  set +a
  [[ "$SFM_IMAGES_DIR" == /* && -d "$SFM_IMAGES_DIR" ]] ||
    die "SFM_IMAGES_DIR doit être un dossier existant avec un chemin absolu."
  [[ "${OUTPUT_DIR:-}" == /* ]] || die "OUTPUT_DIR doit être un chemin absolu."
  SFM_IMAGES_DIR="$(resolve_path "$SFM_IMAGES_DIR")"
  OUTPUT_DIR="$(resolve_path "$OUTPUT_DIR")"
  [[ "$OUTPUT_DIR/" != "$SFM_IMAGES_DIR/"* ]] ||
    die "OUTPUT_DIR doit être distinct et extérieur au dossier d'images."
  export SFM_IMAGES_DIR OUTPUT_DIR
  source "$repo_root/tools/libs/scripts/pipeline_lidar.sh"
  load_lidar_config || exit 1

  reject_legacy_config || exit 1
  validate_bbox_config
  validate_sfm_geometry_config
  validate_spirula_photometric_config "$TRAIN_BACKEND" "$COLMAP_METHOD"
  for name in SFM_MAX_IMAGE_SIZE SFM_ALIKED_MAX_FEATURES NUM_CPUS \
    SPLIT_NUM_BLOCKS TRAIN_NUM_ITER NUM_GPUS; do
    config_positive_integer "$name" "${!name}"
  done
  validate_training_config
  config_choice SFM_IMAGES_RECURSIVE "$SFM_IMAGES_RECURSIVE" 'true|false'
  config_choice PIPELINE_RESUME "$PIPELINE_RESUME" 'true|false'
  config_choice PIPELINE_CLEANUP_ON_SUCCESS "${PIPELINE_CLEANUP_ON_SUCCESS:-false}" 'true|false'
  config_choice REMOVE_LOCKS "$REMOVE_LOCKS" 'true|false'
  if [[ "$REMOVE_LOCKS" == true && "$PIPELINE_RESUME" != true ]]; then
    config_error "REMOVE_LOCKS=true exige PIPELINE_RESUME=true."
  fi
  config_choice SFM_FILTER_DENSITY "$SFM_FILTER_DENSITY" 'true|false'
  config_choice SFM_PREPARE_IMAGES "$SFM_PREPARE_IMAGES" 'true|false'
  if [[ "$SFM_PREPARE_IMAGES" == true && "$COLMAP_METHOD" != spirula ]]; then
    config_error "SFM_PREPARE_IMAGES=true exige COLMAP_METHOD=spirula."
  fi
  if ! awk -v v="$SFM_DENSITY_VOTE_FRACTION" 'BEGIN { exit !(v > 0 && v < 1) }'; then
    config_error "SFM_DENSITY_VOTE_FRACTION='$SFM_DENSITY_VOTE_FRACTION' doit être dans ]0,1[."
  fi
  if ! awk -v v="$SFM_DENSITY_FAR_SUPPORT_RATE" 'BEGIN { exit !(v > 0 && v <= 1) }'; then
    config_error "SFM_DENSITY_FAR_SUPPORT_RATE='$SFM_DENSITY_FAR_SUPPORT_RATE' doit être dans ]0,1]."
  fi
  if ! awk -v lo="$SFM_DENSITY_Z_LOW_QUANTILE" -v hi="$SFM_DENSITY_Z_HIGH_QUANTILE" 'BEGIN { exit !(lo >= 0 && lo < hi && hi <= 1) }'; then
    config_error "SFM_DENSITY_Z_LOW_QUANTILE/SFM_DENSITY_Z_HIGH_QUANTILE doivent vérifier 0 <= bas < haut <= 1."
  fi
  if ! awk -v v="$SFM_DENSITY_PLANAR_QUANTILE" 'BEGIN { exit !(v > 0 && v <= 1) }'; then
    config_error "SFM_DENSITY_PLANAR_QUANTILE='$SFM_DENSITY_PLANAR_QUANTILE' doit être dans ]0,1]."
  fi
  if ! [[ "$SFM_DENSITY_MIN_VIEWS" =~ ^[1-9][0-9]*$ ]]; then
    config_error "SFM_DENSITY_MIN_VIEWS='$SFM_DENSITY_MIN_VIEWS' doit être un entier >= 1."
  fi
  config_choice COLMAP_METHOD "$COLMAP_METHOD" 'spirula|colmap|nerfstudio|orientations|hloc'
  if [[ "${SFM_MVS_DENSIFY:-false}" == true ]] &&
     [[ "$(printf '%s' "${SFM_CAMERA_MODEL:-}" | tr '[:upper:]' '[:lower:]')" == equirectangular ]]; then
    config_error "SFM_MVS_DENSIFY=true est incompatible avec SFM_CAMERA_MODEL=equirectangular (panoramas 360°) : COLMAP ne dé-distord pas ce modèle."
  fi
  [[ -z "$IMAGE_MASK" || -f "$IMAGE_MASK" ]] ||
    config_error "IMAGE_MASK doit être un fichier existant."
  config_positive_integer SFM_EQUIRECTANGULAR_VIEW_SIZE "$SFM_EQUIRECTANGULAR_VIEW_SIZE"
  if [[ "$COLMAP_METHOD" == hloc && "$HLOC_CAMERA_MODEL" == EQUIRECTANGULAR ]]; then
    [[ "$SFM_EQUIRECTANGULAR_VIEW_SIZE" =~ ^[1-9][0-9]*$ ]] &&
      (( SFM_EQUIRECTANGULAR_VIEW_SIZE >= 2 )) || config_error "SFM_EQUIRECTANGULAR_VIEW_SIZE doit être >= 2."
    [[ -z "$SFM_MASKS_DIR" && -z "$TRAIN_MASKS_DIR" ]] ||
      config_error "La projection 360 ne prend pas en charge les masques externes."
    [[ "${SFM_MVS_DENSIFY:-false}" != true ]] ||
      config_error "SFM_MVS_DENSIFY=true n'est pas compatible avec la projection 360."
    [[ -z "$GEOREF_GPX_FILE" ]] ||
      config_error "GEOREF_GPX_FILE n'est pas encore compatible avec la projection 360 ; les GPS EXIF sont utilisés."
    [[ "${LIDAR_COLMAP_ALIGN:-false}" != true && "${LIDAR_CLEAN:-false}" != true ]] ||
      config_error "Le traitement LiDAR n'est pas encore compatible avec la projection 360."
  fi
  config_choice SFM_COLMAP_USE_GPU "$SFM_COLMAP_USE_GPU" 'true|false'
  config_choice SFM_COLMAP_MATCHING "$SFM_COLMAP_MATCHING" 'exhaustive|sequential'
  config_choice TRAIN_BACKEND "$TRAIN_BACKEND" 'spirula|nerfstudio'
  if [[ "$TRAIN_BACKEND" == nerfstudio ]]; then
    config_positive_integer TRAIN_NS_DOWNSCALE_FACTOR "$TRAIN_NS_DOWNSCALE_FACTOR"
  fi
  if [[ "$COLMAP_METHOD" == orientations ]]; then
    for name in ORIENTATIONS_JSON LIDAR_PLY; do
      [[ "${!name}" == /* && -s "${!name}" ]] ||
        config_error "$name doit être un fichier existant avec un chemin absolu."
    done
  fi
  if [[ "$COLMAP_METHOD" == nerfstudio && ( "$SFM_MASKS" == on || -n "$IMAGE_MASK" ) ]]; then
    config_error "ns-process-data ne transmet pas les masques SfM ; utiliser COLMAP_METHOD=colmap ou spirula, ou désactiver SFM_MASKS et IMAGE_MASK."
  fi
  if [[ "$COLMAP_METHOD" == nerfstudio ]]; then
    config_choice SFM_CAMERA_MODE "$SFM_CAMERA_MODE" 'single'
    config_choice SFM_CAMERA_MODEL "$SFM_CAMERA_MODEL" 'opencv|pinhole|simple_pinhole|opencv_fisheye'
  fi
  if [[ "$COLMAP_METHOD" == hloc ]]; then
    config_choice HLOC_PAIRS "$HLOC_PAIRS" 'retrieval|exhaustive'
    config_positive_integer HLOC_NUM_NEIGHBORS "$HLOC_NUM_NEIGHBORS"
    config_choice HLOC_CAMERA_MODEL "$HLOC_CAMERA_MODEL" 'OPENCV|SIMPLE_RADIAL|RADIAL|PINHOLE|SIMPLE_PINHOLE|FULL_OPENCV|EQUIRECTANGULAR'
    config_choice SFM_CAMERA_MODE "$SFM_CAMERA_MODE" 'folder|single|image'
    config_choice SFM_CAMERA_SPLIT "$SFM_CAMERA_SPLIT" 'false'
  fi
  if [[ "$COLMAP_METHOD" == orientations && ( "$SFM_MASKS" == on || -n "$IMAGE_MASK" ) ]]; then
    config_error "La conversion d'orientations ne calcule pas de SfM : définir SFM_MASKS=off et retirer IMAGE_MASK."
  fi
  if [[ "$TRAIN_BACKEND" == nerfstudio && "$TRAIN_MASKS" == on && "$TRAIN_MASKS_BACKEND" != segmentation ]]; then
    config_error "Nerfstudio : utiliser TRAIN_MASKS_BACKEND=segmentation avec Mask2Former ou SegFormer."
  fi
  config_choice GEOREF_ALLOW_UNCERTAIN "$GEOREF_ALLOW_UNCERTAIN" 'true|false'
  config_choice GEOREF_POSITIONS_MODE "$GEOREF_POSITIONS_MODE" 'check|fallback|align'
  config_choice GEOREF_POSITIONS_TIME_OFFSET "$GEOREF_POSITIONS_TIME_OFFSET" 'true|false'
  config_choice GEOREF_POSITIONS_USE_ALTITUDE "$GEOREF_POSITIONS_USE_ALTITUDE" 'true|false'
  config_choice GEOREF_ALIGN_METHOD "$GEOREF_ALIGN_METHOD" 'offset-mode|consensus'
  config_choice GEOREF_VERTICAL_METHOD "$GEOREF_VERTICAL_METHOD" 'fit|tilt|manhattan-world|image-orientation'
  awk -v x="$GEOREF_POSITIONS_MAX_ERROR" 'BEGIN { exit !(x ~ /^[0-9]+([.][0-9]+)?$/ && x + 0 > 0) }' ||
    config_error "GEOREF_POSITIONS_MAX_ERROR='$GEOREF_POSITIONS_MAX_ERROR' doit être un nombre strictement positif (mètres)."
  awk -v x="$GEOREF_POSITIONS_MAX_SHIFT" 'BEGIN { exit !(x ~ /^[0-9]+([.][0-9]+)?$/ && x + 0 > 0) }' ||
    config_error "GEOREF_POSITIONS_MAX_SHIFT='$GEOREF_POSITIONS_MAX_SHIFT' doit être un nombre strictement positif (mètres)."
  config_choice GEOREF_FROM_EXIF "$GEOREF_FROM_EXIF" 'true|false'
  config_crs GEOREF_CRS "$GEOREF_CRS"
  if [[ -n "$GEOREF_GPX_FILE" ]]; then
    [[ "$GEOREF_GPX_FILE" == /* && -f "$GEOREF_GPX_FILE" ]] ||
      config_error "GEOREF_GPX_FILE doit être un fichier GPX existant, chemin absolu."
  fi
  config_choice TRAIN_CLEAN "$TRAIN_CLEAN" 'true|false'
  config_choice SFM_GROUND_ENRICH "$SFM_GROUND_ENRICH" 'true|false'
  config_choice SFM_GROUND_SURFACE_MODEL "$SFM_GROUND_SURFACE_MODEL" 'poly2|gaussian'
  awk -v x="$SFM_GROUND_OVERSHOOT_TOLERANCE_M" 'BEGIN { exit !(x ~ /^[0-9]+([.][0-9]+)?$/) }' ||
    config_error "SFM_GROUND_OVERSHOOT_TOLERANCE_M='$SFM_GROUND_OVERSHOOT_TOLERANCE_M' doit être un nombre positif (mètres)."
  awk -v x="$SFM_GROUND_MAX_CAMERA_DISTANCE_M" 'BEGIN { exit !(x ~ /^[0-9]+([.][0-9]+)?$/ && x + 0 > 0) }' ||
    config_error "SFM_GROUND_MAX_CAMERA_DISTANCE_M='$SFM_GROUND_MAX_CAMERA_DISTANCE_M' doit être un nombre strictement positif (mètres)."
  validate_sfm_spirula_config  config_choice SFM_CAMERA_MODE "$SFM_CAMERA_MODE" 'folder|single|image'
  config_choice SFM_CAMERA_SPLIT "$SFM_CAMERA_SPLIT" 'true|false'
  config_positive_integer SFM_CAMERA_SPLIT_MIN_IMAGES "$SFM_CAMERA_SPLIT_MIN_IMAGES"
  config_positive_integer SFM_PARTIAL_MIN_IMAGES "$SFM_PARTIAL_MIN_IMAGES"
  [[ "$SFM_PARTIAL_MIN_FRACTION" =~ ^0?\.[0-9]+$|^1(\.0+)?$ ]] &&
    awk -v v="$SFM_PARTIAL_MIN_FRACTION" 'BEGIN { exit !(v > 0 && v <= 1) }' ||
    config_error "SFM_PARTIAL_MIN_FRACTION='$SFM_PARTIAL_MIN_FRACTION' doit être dans ]0, 1]."
  if [[ "$SFM_CAMERA_SPLIT" == true && ( "$COLMAP_METHOD" != spirula || "$SFM_CAMERA_MODE" == image ) ]]; then
    config_error "SFM_CAMERA_SPLIT=true exige COLMAP_METHOD=spirula et SFM_CAMERA_MODE folder ou single."
  fi
  if [[ "$COLMAP_METHOD" == spirula && "$SFM_SP_PAIRS" == sequential && "$SFM_CAMERA_SPLIT" == true ]]; then
    config_error "SFM_SP_PAIRS=sequential exige SFM_CAMERA_SPLIT=false : les sous-dossiers de caméras ne préservent pas l'ordre temporel global."
  fi
  validate_merge_config
  [[ -n "$SFM_CAMERA_MODEL" ]] || config_error "SFM_CAMERA_MODEL ne doit pas être vide."
  validate_masks_config true
  [[ "$EXPORT_SPLAT_NAME" != */* && "$EXPORT_SPLAT_NAME" != .* && ( "$EXPORT_SPLAT_NAME" != *.* || "$EXPORT_SPLAT_NAME" == *.splat ) ]] ||
    config_error "EXPORT_SPLAT_NAME doit être un nom sans chemin, avec ou sans extension .splat."
  EXPORT_SPLAT_NAME="${EXPORT_SPLAT_NAME%.splat}.splat"
  [[ -z "$SLURM_GPU_TYPE" || "$SLURM_GPU_TYPE" =~ ^[a-zA-Z0-9_-]+$ ]] ||
    config_error "SLURM_GPU_TYPE invalide."
  ((config_errors == 0)) || exit 1
}
