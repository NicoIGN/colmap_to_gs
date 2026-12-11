# Enrichissement du sol expérimental (SFM_GROUND_ENRICH), partagé par images et Panoramax.
# Requiert repo_root, PYTHON_BIN, SFM_GROUND_ENRICH, SFM_GROUND_DENSITY, SFM_GROUND_SURFACE_MODEL,
# SFM_GROUND_OVERSHOOT_TOLERANCE_M, SFM_GROUND_MAX_CAMERA_DISTANCE_M.
#
# Usage : sparse_ground_stage INPUT_DIR OUTPUT_DIR
#   Résultat dans la variable globale ground_sparse : OUTPUT_DIR si l'enrichissement réussit,
#   sinon INPUT_DIR. Un échec n'est jamais bloquant : la sortie partielle est supprimée.
sparse_ground_stage() {
  local input="$1" output="$2"
  ground_sparse="$input"
  [[ "$SFM_GROUND_ENRICH" == true ]] || return 0
  if [[ -f "$output/ground_enrich.json" ]] && "$PYTHON_BIN" "$repo_root/tools/sfm/resume.py" "$output" >/dev/null 2>&1; then
    ground_sparse="$output"
    return 0
  fi
  rm -rf -- "$output"
  if "$PYTHON_BIN" "$repo_root/tools/sfm/experimental/enrich_ground.py" \
    --input "$input" --output "$output" --density "$SFM_GROUND_DENSITY" \
    --surface-model "$SFM_GROUND_SURFACE_MODEL" --overshoot-tolerance "$SFM_GROUND_OVERSHOOT_TOLERANCE_M" \
    --max-camera-distance "$SFM_GROUND_MAX_CAMERA_DISTANCE_M"; then
    ground_sparse="$output"
  else
    echo "[AVERTISSEMENT] Enrichissement du sol ignoré ; sparse d'origine conservé." >&2
    rm -rf -- "$output"
  fi
}
