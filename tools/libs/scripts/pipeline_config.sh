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

  config_choice GEOREF_USE_NON_GEOLOCALIZED_IMAGES \
    "${GEOREF_USE_NON_GEOLOCALIZED_IMAGES:?}" 'true|false'

  config_crs GEOREF_CRS "${GEOREF_CRS:?}"
  [[ "${BBOX_MARGIN:?}" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
    awk -v x="${BBOX_MARGIN:?}" 'BEGIN { exit !(x >= 0 && (x == 0 || x / 2 < x)) }' ||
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
  local sfm_backend="${1:-${SFM_METHOD:?}}"
  if [[ "$sfm_backend" != spirula ]]; then
    SFM_SP_BA_LOSS="${SFM_SP_BA_LOSS:-}"
    SFM_SP_BA_LOSS_PARAM="${SFM_SP_BA_LOSS_PARAM:-}"
  fi
}

validate_sfm_geometry_config() {
  local sfm_backend="${1:-${SFM_METHOD:?}}"
  local inliers="${SFM_MIN_INLIERS:?}"
  [[ "$inliers" =~ ^[1-9][0-9]*$ ]] &&
    awk -v x="$inliers" 'BEGIN { exit !(x >= 4 && x <= 1000000) }' ||
    config_error "SFM_MIN_INLIERS doit être un entier dans [4,1000000]."
  if [[ "$sfm_backend" == spirula ]]; then
    config_choice SFM_SP_BA_LOSS "${SFM_SP_BA_LOSS:?}" 'trivial|huber|cauchy'
  fi
  local name value
  for name in SFM_MAX_ERROR SFM_MIN_TRI_ANGLE; do
    case "$name" in
      SFM_MAX_ERROR) value="${SFM_MAX_ERROR:?}" ;;
      SFM_MIN_TRI_ANGLE) value="${SFM_MIN_TRI_ANGLE:?}" ;;
    esac
    [[ "$value" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
      awk -v x="$value" -v name="$name" 'BEGIN {
        if (name == "SFM_MAX_ERROR") exit !(x >= 0.1 && x <= 100)
        exit !(x > 0 && x <= 90)
      }' || config_error "$name hors limites : erreur [0.1,100], angle ]0,90]."
  done
  if [[ "$sfm_backend" == spirula ]]; then
    local loss_scale="${SFM_SP_BA_LOSS_PARAM:?}"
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
    [[ "${SFM_SP_POSITIONS_MODE:?}" == prior || "${SFM_SP_POSITIONS_MODE:-}" == gauge ]] ||
      config_error "SFM_SP_POSITIONS_MODE doit valoir prior ou gauge."
    [[ "${SFM_SP_POSITIONS_GPS:?}" == horizontal || "${SFM_SP_POSITIONS_GPS:-}" == full ]] ||
      config_error "SFM_SP_POSITIONS_GPS doit valoir horizontal ou full."
  fi
}

# Validations communes aux pipelines images/vidéos et Panoramax : les variables doivent être chargées
# (load_pipeline_defaults). Les masques SfM héritent de TRAIN_MASKS_* quand ils sont vides.
validate_sfm_spirula_config() {
  [[ "${SFM_METHOD:?}" == spirula ]] || return 0
  config_choice SFM_SP_FEATURES "$SFM_SP_FEATURES" 'sift|aliked-n16rot|aliked-n32|loma-b128|loma-b'
  config_choice SFM_SP_MATCHER "$SFM_SP_MATCHER" 'bruteforce|lightglue|loma-b128|loma-b|loma-r|loma-l|loma-g'
  config_choice SFM_SP_PAIRS "$SFM_SP_PAIRS" 'auto|prefilter|exhaustive|sequential'
  config_choice SFM_SP_QUALITY "$SFM_SP_QUALITY" 'low|medium|high|extreme'
  config_choice SFM_SP_PRESET "$SFM_SP_PRESET" 'video|individual|panoramax'
}

# SFM_COLMAP_DIR : modèle COLMAP réutilisé à la place du SfM.
validate_sfm_colmap_dir_config() {
  [[ -n "${SFM_COLMAP_DIR:-}" ]] || return 0
  local name
  if [[ "$SFM_COLMAP_DIR" != /* || ! -d "$SFM_COLMAP_DIR" ]]; then
    config_error "SFM_COLMAP_DIR doit être un dossier existant, chemin absolu : $SFM_COLMAP_DIR"
    return 0
  fi
  for name in cameras images points3D; do
    [[ -s "$SFM_COLMAP_DIR/$name.bin" ]] ||
      config_error "SFM_COLMAP_DIR : $name.bin absent ou vide dans $SFM_COLMAP_DIR (indiquer le dossier d'un seul modèle, par exemple <splats>/colmap/<nom>)."
  done
  [[ "${SFM_MVS_DENSIFY:-false}" != true ]] ||
    config_error "SFM_COLMAP_DIR est incompatible avec SFM_MVS_DENSIFY=true : le SfM n'est pas recalculé."
  if [[ "${SFM_METHOD:-}" == hloc && "${HLOC_CAMERA_MODEL:-}" == EQUIRECTANGULAR ]]; then
    config_error "SFM_COLMAP_DIR n'est pas compatible avec la projection 360 (SFM_METHOD=hloc, HLOC_CAMERA_MODEL=EQUIRECTANGULAR)."
  fi
}

validate_merge_config() {
  local name
  for name in SPLIT_OVERLAP_MAX_FRACTION EXPORT_MERGE_STRENGTH; do
    [[ "${!name}" =~ ^[0-9]+([.][0-9]+)?$ ]] ||
      config_error "$name doit être un nombre positif ou nul."
  done
  awk -v o="$SPLIT_OVERLAP_MAX_FRACTION" -v s="$EXPORT_MERGE_STRENGTH" 'BEGIN {
      exit !(o < 1 && s > 0)
    }' || config_error "SPLIT_OVERLAP_MAX_FRACTION doit être < 1 et EXPORT_MERGE_STRENGTH > 0 (voir config/defaults/*.default.sh)."
}

validate_training_config() {
  local name value
  [[ "$TRAIN_BACKEND" == spirula ]] || return 0
  config_positive_integer TRAIN_SP_CAP_MAX "$TRAIN_SP_CAP_MAX"
  [[ -z "$TRAIN_SP_SPLATS_PER_IMAGE" ]] ||
    config_positive_integer TRAIN_SP_SPLATS_PER_IMAGE "$TRAIN_SP_SPLATS_PER_IMAGE"
  [[ -z "$TRAIN_SP_ROI_SPARSE_DILATE" ]] ||
    awk -v x="$TRAIN_SP_ROI_SPARSE_DILATE" 'BEGIN { exit !(x ~ /^[0-9]+([.][0-9]+)?$/) }' ||
    config_error "TRAIN_SP_ROI_SPARSE_DILATE='$TRAIN_SP_ROI_SPARSE_DILATE' doit être un nombre positif ou nul (vide = désactivé)."
  config_choice TRAIN_SP_PRESET "$TRAIN_SP_PRESET" '3dgs|360-camera|in-the-wild|centered-object|hdr|synthetic|meshing'
  config_choice TRAIN_SP_QUALITY "$TRAIN_SP_QUALITY" 'low|medium|high|ultra'
  config_choice TRAIN_SP_FLOATER_SUPPRESSION "$TRAIN_SP_FLOATER_SUPPRESSION" 'off|mild|strong'
  config_choice TRAIN_SP_DISTRACTION_ROBUSTNESS "$TRAIN_SP_DISTRACTION_ROBUSTNESS" 'off|mild|strong'
  config_choice TRAIN_SP_GEOMETRY "$TRAIN_SP_GEOMETRY" 'true|false'
  config_choice TRAIN_SP_GEOMETRY_MODEL "$TRAIN_SP_GEOMETRY_MODEL" 'moge2-vits|moge2-vitb|moge2-vitl|metric3d-vit-small|metric3d-vit-large|marigold-v2'
  for name in TRAIN_SP_DEPTH_SUPERVISION_WEIGHT TRAIN_SP_NORMAL_SUPERVISION_WEIGHT; do
    value="${!name}"
    [[ -z "$value" ]] || awk -v x="$value" 'BEGIN { exit !(x ~ /^[0-9]+([.][0-9]+)?$/) }' ||
      config_error "$name='$value' doit être vide ou un nombre positif ou nul."
  done
  [[ "$TRAIN_SP_REFINE_STOP_NUM_ITER" =~ ^[0-9]+$ ]] ||
    config_error "TRAIN_SP_REFINE_STOP_NUM_ITER doit être un entier >= 0."
  config_choice TRAIN_SP_CONTROLLED_GROWTH "$TRAIN_SP_CONTROLLED_GROWTH" 'true|false'
  [[ -z "$TRAIN_SP_MAX_RESOLUTION" || "$TRAIN_SP_MAX_RESOLUTION" =~ ^[0-9]+$ ]] ||
    config_error "TRAIN_SP_MAX_RESOLUTION doit être vide ou un entier >= 0."
  if [[ -n "$TRAIN_SP_GROWTH_FACTOR" ]]; then
    [[ "$TRAIN_SP_GROWTH_FACTOR" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
      awk -v x="$TRAIN_SP_GROWTH_FACTOR" 'BEGIN { exit !(x > 1) }' ||
      config_error "TRAIN_SP_GROWTH_FACTOR doit être vide ou > 1."
  fi
}

# check_files=true : vérifie aussi l'existence des modèles et dossiers de masques (et les résout en chemins absolus).
validate_masks_config() {
  local check_files="${1:-false}" edge_name directory name suffix prefix backend model_key
  local ignore_label empty_label
  config_choice SFM_MASKS "$SFM_MASKS" 'on|off'
  config_choice TRAIN_MASKS "$TRAIN_MASKS" 'on|off'
  config_choice MASKS_ACCEPT_LICENSE "$MASKS_ACCEPT_LICENSE" 'true|false'
  for edge_name in SFM_MASKS_EDGE_VALUE TRAIN_MASKS_EDGE_VALUE; do
    case "${!edge_name}" in
      ""|0|255) ;;
      *) config_error "$edge_name doit être vide, 0 ou 255." ;;
    esac
  done
  if [[ -n "$TRAIN_MASKS_EDGE_VALUE" && "$TRAIN_MASKS" != on ]]; then
    config_error "TRAIN_MASKS_EDGE_VALUE nécessite TRAIN_MASKS=on (sinon des masques ternaires sont générés sans SAM)."
  fi
  if [[ "$TRAIN_MASKS" == on && -z "$TRAIN_MASKS_DIR" ]]; then
    [[ -n "$(printf '%s' "$TRAIN_MASKS_IGNORE_LABELS$TRAIN_MASKS_EMPTY_LABELS" | tr -d ',[:space:]')" ]] ||
      config_error "TRAIN_MASKS_IGNORE_LABELS ou TRAIN_MASKS_EMPTY_LABELS doit contenir au moins un label."
    while IFS= read -r ignore_label; do
      [[ -n "$ignore_label" ]] || continue
      while IFS= read -r empty_label; do
        [[ "$ignore_label" != "$empty_label" ]] ||
          config_error "Le label « $ignore_label » est dans TRAIN_MASKS_IGNORE_LABELS et TRAIN_MASKS_EMPTY_LABELS."
      done < <(printf '%s' "$TRAIN_MASKS_EMPTY_LABELS" | tr ',' '\n' | tr '[:upper:]' '[:lower:]' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    done < <(printf '%s' "$TRAIN_MASKS_IGNORE_LABELS" | tr ',' '\n' | tr '[:upper:]' '[:lower:]' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
  fi
  for prefix in SFM_MASKS TRAIN_MASKS; do
    [[ "${!prefix}" == on ]] || continue
    directory="${prefix}_DIR"
    if [[ -n "${!directory}" ]]; then
      if [[ "$check_files" == true ]]; then
        [[ "${!directory}" == /* && -d "${!directory}" ]] ||
          config_error "$directory doit être un dossier existant avec un chemin absolu."
        printf -v "$directory" '%s' "$(resolve_path "${!directory}")"
        export "$directory"
      fi
      continue
    fi
    name="${prefix}_BACKEND"; backend="${!name}"
    config_choice "$name" "$backend" 'spirula|segmentation'
    if [[ "$backend" == spirula ]]; then
      model_key="${prefix}_SPIRULA_MODEL"
      [[ -n "${!model_key}" && ( "$check_files" != true || -f "${!model_key}" ) ]] ||
        config_error "$model_key doit désigner un fichier modèle SAM 3 local existant."
    else
      model_key="${prefix}_MODEL"
      [[ -n "${!model_key}" && ( "$check_files" != true || -d "${!model_key}" ) ]] ||
        config_error "$model_key doit être un modèle local (tools/masks/install.sh)."
    fi
    if [[ "$prefix" == SFM_MASKS ]]; then
      [[ -n "$(printf '%s' "$SFM_MASKS_LABELS" | tr -d ',[:space:]')" ]] ||
        config_error "SFM_MASKS_LABELS doit contenir au moins un label."
    fi
    for suffix in CONFIDENCE DILATE MAX_FRACTION; do
      name="${prefix}_$suffix"
      if [[ "$suffix" == DILATE && "${!name}" == auto ]]; then continue; fi
      [[ "${!name}" =~ ^[0-9]+([.][0-9]+)?$ ]] &&
        awk -v x="${!name}" -v field="$suffix" 'BEGIN {
          if (field == "CONFIDENCE") exit !(x <= 1)
          if (field == "DILATE") exit !(x < 0.1)
          exit !(x > 0 && x <= 1)
        }' || config_error "$name hors limites : consulter config/defaults/*.default.sh."
    done
  done
}

# Héritage SFM_MASKS_* depuis TRAIN_MASKS_* ; SFM_MASKS_LABELS vide = union des labels d'entraînement.
inherit_sfm_masks_config() {
  local suffix sfm_name train_name
  SFM_MASKS_LABELS="${SFM_MASKS_LABELS:-$(printf '%s,%s' "$TRAIN_MASKS_IGNORE_LABELS" "$TRAIN_MASKS_EMPTY_LABELS" |
    tr ',' '\n' | sed '/^[[:space:]]*$/d' | awk '!seen[$0]++' | paste -sd, -)}"
  export SFM_MASKS_LABELS
  for suffix in BACKEND PYTHON MODEL SPIRULA_MODEL CONFIDENCE MAX_FRACTION DEVICE; do
    sfm_name="SFM_MASKS_$suffix"
    train_name="TRAIN_MASKS_$suffix"
    printf -v "$sfm_name" '%s' "${!sfm_name:-${!train_name}}"
    export "$sfm_name"
  done
}

reject_legacy_config() {
  local entry name replacement failed=0
  [[ -z "${TRAIN_SP_REFINE_STOP_ITER+x}" ]] ||
    die "TRAIN_SP_REFINE_STOP_ITER n'existe plus : utiliser TRAIN_SP_REFINE_STOP_NUM_ITER (itérations sans densification)."
  for entry in \
    COLMAP_METHOD:SFM_METHOD IMAGE_MASK:MASKS_IMAGE MERGE_STRENGTH:EXPORT_MERGE_STRENGTH \
    POSTPROCESS_CLEANER:EXPORT_CLEANER POSTPROCESS_FILTER_MODE:EXPORT_FILTER_MODE \
    POSTPROCESS_FILTER_SIZE_FACTOR:EXPORT_FILTER_SIZE_FACTOR \
    POSTPROCESS_SHAPE_MAX_ASPECT_RATIO:EXPORT_SHAPE_MAX_ASPECT_RATIO \
    POSTPROCESS_SHAPE_ISOLATION_FACTOR:EXPORT_SHAPE_ISOLATION_FACTOR \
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
    SPLAT_MERGE_STRENGTH:EXPORT_MERGE_STRENGTH SPLAT_CLEANER:EXPORT_CLEANER \
    SPLAT_FILTER_MODE:EXPORT_FILTER_MODE \
    SPLAT_FILTER_SIZE_FACTOR:EXPORT_FILTER_SIZE_FACTOR; do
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
