#!/usr/bin/env bash
# Reprise explicite (--redo) commune aux pipelines images, vidéos et Panoramax.
# Le caller source shell_helpers.sh (die) avant ce fichier.

# --redo ne reprend que l'entraînement d'un bloc ou la fusion.
redo_check_phase() {
  local phase="$1"
  [[ "$phase" == train-block || "$phase" == merge ]] ||
    die "--redo nécessite --phase train-block ou merge."
}

# Pipeline images uniquement : --redo avec all ou prepare recalcul SfM et entraînement (voir redo_clean_prepare_outputs).
redo_check_full_phase() {
  local phase="$1"
  [[ "$phase" == all || "$phase" == prepare || "$phase" == train-block || "$phase" == merge ]] ||
    die "--redo nécessite --phase all, prepare, train-block ou merge."
}

# Recalcul complet (--redo avec --phase all ou prepare) : supprime SfM, géoréférencement, découpage et
# entraînement. Conserve images sélectionnées, inputs.json et masques (SAM inclus), dont la signature est vérifiée.
# Args: output_dir export_name
redo_clean_prepare_outputs() {
  local output_dir="$1" export_name="$2" stem
  stem="${export_name%.splat}"
  rm -rf -- "$output_dir/sfm" "$output_dir/georef" "$output_dir/sparse_filtered" "$output_dir/sparse_clean" \
    "$output_dir/sparse_rejected" "$output_dir/sparse_ground" "$output_dir/colmap_lidar" \
    "$output_dir/blocks" "$output_dir/gs" "$output_dir/gs-nerfstudio" "$output_dir/models" \
    "$output_dir/$stem.panoramax"
  rm -f -- "$output_dir/colmap_dataset.json" "$output_dir/.prepare_done" "$output_dir/.colmap_done" \
    "$output_dir/.georef_mode" "$output_dir/.georef_done" "$output_dir/.models_done" "$output_dir/.merge_done" \
    "$output_dir/$export_name" "$output_dir/$stem.unfiltered.splat" "$output_dir/$stem.filter.json" \
    "$output_dir/$stem.metadata.json" "$output_dir/$stem.georef.json"
}

# Chaque bloc doit avoir un splat brut non vide et un export terminé avant fusion.
# Args: gs_root block_count
redo_check_blocks() {
  local gs_root="$1" count="$2" index id
  for ((index=0; index<count; index++)); do
    printf -v id 'block_%03d' "$index"
    [[ -s "$gs_root/$id/splats/$id.splat" ]] || die "Splat brut absent : $gs_root/$id/splats/$id.splat"
    [[ -f "$gs_root/$id/.export_done" ]] || die "Export du bloc incomplet : $id"
  done
}

# Supprime les sorties produites par la fusion, sans toucher aux blocs entraînés.
# Args: output_dir gs_root export_splat_name block_count
redo_clean_merge_outputs() {
  local output_dir="$1" gs_root="$2" export_name="$3" count="$4"
  local stem="${export_name%.splat}" index id
  rm -f -- "$output_dir/.merge_done" "$output_dir/$export_name" \
    "$output_dir/$stem.unfiltered.splat" "$output_dir/$stem.filter.json" \
    "$output_dir/$stem.metadata.json" "$output_dir/$stem.georef.json"
  rm -rf -- "$output_dir/$stem.panoramax"
  for ((index=0; index<count; index++)); do
    printf -v id 'block_%03d' "$index"
    rm -f -- "$gs_root/$id/splats/$id.bbox.splat"
  done
}
