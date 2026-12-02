# Enrichissement du sol expérimental (SFM_GROUND_ENRICH), partagé par images et Panoramax.
# Requiert repo_root, PYTHON_BIN, SFM_GROUND_ENRICH, SFM_GROUND_DENSITY.
#
# Usage : sparse_ground_stage INPUT_DIR OUTPUT_DIR
#   Résultat dans la variable globale ground_sparse : OUTPUT_DIR si l'enrichissement réussit,
#   sinon INPUT_DIR. Un échec n'est jamais bloquant : la sortie partielle est supprimée.
sparse_ground_stage() {
  local input="$1" output="$2"
  ground_sparse="$input"
  [[ "$SFM_GROUND_ENRICH" == true ]] || return 0
  if "$PYTHON_BIN" "$repo_root/tools/sfm/experimental/enrich_ground.py" \
    --input "$input" --output "$output" --density "$SFM_GROUND_DENSITY"; then
    ground_sparse="$output"
  else
    echo "[AVERTISSEMENT] Enrichissement du sol ignoré ; sparse d'origine conservé." >&2
    rm -rf -- "$output"
  fi
}
