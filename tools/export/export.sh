#!/usr/bin/env bash
# Caller supplies repo_root, PYTHON_BIN and OUTPUT_DIR, and sources georef.sh and pipeline_lidar.sh.
# Coordinate-frame selection stays upstream.

cleanup_pipeline_artifacts() {
  [[ "${PIPELINE_CLEANUP_ON_SUCCESS:-false}" == true && "${PIPELINE_DEFER_CLEANUP:-false}" != true ]] || return 0
  local workspace="$1" final="$2" config_file="${config:-${config_path:-}}" key
  local args=(--workspace "$workspace" --final "$final")
  [[ "${3:-false}" != true ]] || args+=(--grid-tile)
  [[ -z "$config_file" ]] || args+=(--protect "$config_file")
  for key in SFM_IMAGES_DIR SFM_MASKS_DIR TRAIN_MASKS_DIR IMAGE_MASK SFM_SP_POSITIONS \
    GRID_POSITIONS GEOREF_GPX_FILE ORIENTATIONS_JSON LIDAR_PLY LIDAR_COLMAP_GEOREF \
    LIDAR_CLEAN_GEOREF SFM_MASKS_MODEL TRAIN_MASKS_MODEL SFM_MASKS_SPIRULA_MODEL \
    TRAIN_MASKS_SPIRULA_MODEL SPIRULA_ROOT VIDEO; do
    [[ -z "${!key:-}" ]] || args+=(--protect "${!key}")
  done
  "${PYTHON_BIN:-python3}" "$repo_root/tools/libs/python/pipeline_cleanup.py" "${args[@]}"
}

# Tail commun : référence géographique puis nettoyage LiDAR du splat final.
finalize_splat() {
  local splat="$1" pipeline="$2" stats="$3"
  [[ -s "$splat" ]] || {
    printf '[ERREUR] Splat final absent ou vide : %s\n' "$splat" >&2
    return 1
  }
  georef_export "$splat"
  "$PYTHON_BIN" "$repo_root/tools/libs/python/splat_metadata.py" \
    --splat "$splat" --pipeline "$pipeline" --stats "$stats"
  georef_lidar_env
  lidar_pipeline_hook clean --workspace "$OUTPUT_DIR" --splat "$splat"
}

# Tail commun images, vidéo et Panoramax : les blocs sont déjà filtrés par export_ply
# (support 3σ et filtre contextuel), puis fusionnés et reçoivent la référence géographique.
# Args: gs_root block_count final_splat pipeline stats_path
# Copie le sparse COLMAP consommé par l'entraînement (blocs) dans <dossier du splat>/colmap, avant nettoyage.
# Nom : <stem du splat>[<tag>]_cameras.bin (un bloc), ou <stem>[<tag>]_block_NNN_cameras.bin (plusieurs blocs).
# Si gauge_txt est fourni, il est copié dans chaque dossier de modèle/bloc exporté.
# Args: blocks_dir final_splat [tag] [gauge_txt]
export_init_sparse() {
  local blocks="$1" final="$2" tag="${3:-}" gauge="${4:-}" root stem dir id dest bin
  [[ -d "$blocks" ]] || return 0
  stem="$(basename -- "$final" .splat)"
  root="$(dirname -- "$final")/colmap/$stem$tag"
  for dir in "$blocks"/block_*/; do
    [[ -d "$dir" ]] || continue
    id="$(basename -- "$dir")"
    dest="$root"
    (( SPLIT_NUM_BLOCKS > 1 )) && dest="$root/$id"
    mkdir -p "$dest"
    for bin in cameras.bin images.bin points3D.bin; do
      cp -f -- "$dir$bin" "$dest/$bin" || return 1
    done
    [[ -z "$gauge" || ! -f "$gauge" ]] || cp -f -- "$gauge" "$dest/gauge.txt" || return 1
  done
}

# Copie inputs.json (entrées du run) à côté du splat final : <stem>_inputs.json, avant nettoyage.
# Args: inputs_json final_splat
export_inputs_marker() {
  local inputs="$1" final="$2"
  [[ -f "$inputs" ]] || return 0
  cp -f -- "$inputs" "$(dirname -- "$final")/$(basename -- "$final" .splat)_inputs.json"
}

# Copie le repère géographique (gauge.txt) dans <dossier du splat>/colmap, avec le sparse exporté.
# Args: gauge_txt final_splat
export_gauge() {
  local gauge="$1" final="$2" dest
  [[ -f "$gauge" ]] || return 0
  dest="$(dirname -- "$final")/colmap/$(basename -- "$final" .splat)"
  mkdir -p "$dest"
  cp -f -- "$gauge" "$dest/gauge.txt"
}

finish_block_splats() {
  local gs_root="$1" count="$2" final="$3" pipeline="$4" stats="$5"
  local index id
  local inputs=()
  redo_check_blocks "$gs_root" "$count"
  for ((index=0; index<count; index++)); do
    printf -v id 'block_%03d' "$index"
    inputs+=("$gs_root/$id/splats/$id.splat")
  done
  pipeline_report_phase "fusion des splats des blocs"
  merge_pipeline_splats "$final" "$MERGE_STRENGTH" "${inputs[@]}"
  pipeline_report_phase "référence géographique et nettoyage LiDAR"
  finalize_splat "$final" "$pipeline" "$stats"
  export_init_sparse "$(dirname -- "$gs_root")/blocks" "$final" "" "$(dirname -- "$gs_root")/georef/0/gauge.txt"
  export_inputs_marker "$(dirname -- "$gs_root")/inputs.json" "$final"
  export_gauge "$(dirname -- "$gs_root")/georef/0/gauge.txt" "$final"
  touch -- "$OUTPUT_DIR/.merge_done"
}

merge_pipeline_splats() {
  local output="$1" strength="$2"
  shift 2
  if [[ $# -eq 1 && "${1##*.}" == "${output##*.}" ]]; then
    cp -f "$1" "$output"
  else
    "$PYTHON_BIN" "$repo_root/tools/export/merge_splats.py" \
      "$@" --output "$output" --strength "$strength"
  fi
  [[ -s "$output" ]] || {
    printf '[ERREUR] Splat fusionné absent ou vide : %s\n' "$output" >&2
    return 1
  }
}
