# Densification optionnelle (SFM_MVS_DENSIFY), étape entre le SfM et le géoréférencement.
# Requiert repo_root, PYTHON_BIN, SFM_COLMAP_BIN, SFM_MVS_MAX_IMAGE_SIZE, SFM_MVS_GPU_INDEX et die.
#
# Usage : mvs_stage SFM_MODEL_DIR IMAGES_DIR MVS_DIR
#   Produit MVS_DIR/sparse/0 (points denses). Ce modèle remplace le sparse pour le géoréférencement,
#   le filtrage, le découpage et l'entraînement. Sans SFM_MVS_DENSIFY, ne fait rien.
mvs_stage() {
  local model="$1" images="$2" output="$3" name
  [[ "$SFM_MVS_DENSIFY" == true ]] || return 0
  if [[ ! -s "$output/sparse/0/points3D.bin" ]]; then
    "$PYTHON_BIN" "$repo_root/tools/sfm/colmap/mvs_densify.py" \
      --colmap "$SFM_COLMAP_BIN" --images "$images" \
      --sparse "$model" --output "$output" \
      --max-image-size "$SFM_MVS_MAX_IMAGE_SIZE" --gpu-index "$SFM_MVS_GPU_INDEX"
  fi
  for name in cameras images points3D; do
    [[ -s "$output/sparse/0/$name.bin" ]] || die "MVS incomplet : $name.bin"
  done
}
