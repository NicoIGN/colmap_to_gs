# Phase de géoréférencement optionnelle, appelée après le SfM (et la densification MVS éventuelle) et avant le filtrage, le découpage et l'entraînement.
# Requiert repo_root, PYTHON_BIN, OUTPUT_DIR, GEOREF_*, et die.
#
# Modes : gpx si GEOREF_GPX_FILE est défini ; positions si SFM_SP_POSITIONS existe ;
# exif si GEOREF_FROM_EXIF=true et des coordonnées EXIF existent ; none sinon.
# Le mode est figé dans $OUTPUT_DIR/.georef_mode ; le changer exige un nouvel OUTPUT_DIR.
# Sortie commune : $OUTPUT_DIR/georef/0.

georef_resolved_mode() {
  if [[ -n "$GEOREF_GPX_FILE" ]]; then
    echo gpx
  elif [[ -n "$SFM_SP_POSITIONS" && -f "$SFM_SP_POSITIONS" ]]; then
    echo positions
  elif [[ "$GEOREF_FROM_EXIF" == true && -f "$OUTPUT_DIR/inputs.json" ]] &&
       "$PYTHON_BIN" -c 'import json, sys
metric = json.load(open(sys.argv[1])).get("gps_exif", {}).get("metric_gps", "none")
sys.exit(0 if metric != "none" else 1)' "$OUTPUT_DIR/inputs.json"; then
    echo exif
  else
    echo none
  fi
}

georef_stored_mode() {
  if [[ -f "$OUTPUT_DIR/.georef_mode" ]]; then
    cat "$OUTPUT_DIR/.georef_mode"
  else
    echo none
  fi
}

# Repère du sparse : gauge écrit les centres dans le repère des positions ; prior (Spirula) les centre sur ses images.
georef_sparse_origin() {
  if [[ "${SFM_SP_POSITIONS_MODE:-prior}" == gauge ]]; then echo positions; else echo registered-mean; fi
}

georef_check_mode() {
  local resolved stored
  resolved="$(georef_resolved_mode)"
  stored="$(georef_stored_mode)"
  if [[ -f "$OUTPUT_DIR/.georef_mode" && "$stored" != "$resolved" ]]; then
    die "Mode de géoréférencement modifié ($stored -> $resolved) : choisir un nouvel OUTPUT_DIR."
  fi
  georef_mode="$resolved"
}

# Signature des paramètres du géoréférencement : tout changement exige de recalculer georef/0.
georef_signature() {
  echo "mode=$georef_mode positions_mode=${GEOREF_POSITIONS_MODE:-} vertical=${GEOREF_VERTICAL_METHOD:-fit} max_shift=${GEOREF_POSITIONS_MAX_SHIFT:-} max_error=${GEOREF_POSITIONS_MAX_ERROR:-} time_offset=${GEOREF_POSITIONS_TIME_OFFSET:-} use_altitude=${GEOREF_POSITIONS_USE_ALTITUDE:-} align_method=${GEOREF_ALIGN_METHOD:-} crs=${GEOREF_CRS:-}"
}

# Reprise : georef/0 n'est réutilisé que si $OUTPUT_DIR/.georef_done contient la signature courante
# et si le modèle est complet ; sinon il est recalculé (une sortie incomplète est mise de côté en reprise).
georef_output_complete() {
  local output="$1" name
  for name in cameras.bin images.bin points3D.bin georef_stats.json; do
    [[ -s "$output/$name" ]] || return 1
  done
}

# Usage : georef_run SFM_MODEL_DIR
georef_run() {
  local input="$1" output="$OUTPUT_DIR/georef/0" marker="$OUTPUT_DIR/.georef_done" signature
  georef_check_mode
  signature="$(georef_signature)"
  if [[ -f "$marker" && "$(cat "$marker")" == "$signature" ]] && georef_output_complete "$output"; then
    echo "[georef] Géoréférencement déjà terminé avec ces paramètres : reprise sans recalcul."
    return 0
  fi
  rm -f -- "$marker"
  case "$georef_mode" in
    gpx)
      GEOREF_SPARSE_DIR="$(dirname -- "$input")" "$PYTHON_BIN" "$repo_root/tools/georef/georeference.py" prepare
      ;;
    exif)
      # GPS EXIF (ou sidecar XMP) → fichier de positions ENU, puis recalage par positions (align).
      rm -rf -- "$output"
      local positions_args=(--images "$OUTPUT_DIR/images")
      [[ ! -f "$OUTPUT_DIR/projection.json" ]] || positions_args=(--projection "$OUTPUT_DIR/projection.json")
      "$PYTHON_BIN" "$repo_root/tools/georef/gps_positions_file.py" "${positions_args[@]}" \
        --output "$OUTPUT_DIR/georef/gps_positions.txt"
      "$PYTHON_BIN" "$repo_root/tools/georef/georef_gps.py" --sparse "$input" --output "$output" \
        --positions "$OUTPUT_DIR/georef/gps_positions.txt" --crs "$GEOREF_CRS" --mode align \
        --max-error 20 --sparse-origin positions
      "$PYTHON_BIN" "$repo_root/tools/sfm/resume.py" "$output"
      ;;
    positions)
      # georef_gps.py --positions réutilise un georef/0 existant : on le supprime pour recalculer (align compris).
      rm -rf -- "$output"
      "$PYTHON_BIN" "$repo_root/tools/georef/georef_gps.py" --sparse "$input" --output "$output" \
        --positions "$SFM_SP_POSITIONS" --crs "$GEOREF_CRS" --mode "$GEOREF_POSITIONS_MODE" \
        --max-error "$GEOREF_POSITIONS_MAX_ERROR" --max-shift "$GEOREF_POSITIONS_MAX_SHIFT" --sparse-origin "$(georef_sparse_origin)" \
        --vertical-method "$GEOREF_VERTICAL_METHOD" --colmap-bin "$SFM_COLMAP_BIN" --images "$OUTPUT_DIR/images" \
        --time-offset "$GEOREF_POSITIONS_TIME_OFFSET" --use-altitude "$GEOREF_POSITIONS_USE_ALTITUDE" --align-method "$GEOREF_ALIGN_METHOD"
      "$PYTHON_BIN" "$repo_root/tools/sfm/resume.py" "$output"
      ;;
  esac
  printf '%s\n' "$georef_mode" > "$OUTPUT_DIR/.georef_mode"
  printf '%s\n' "$signature" > "$marker"
}

# Usage : georef_check SFM_MODEL_DIR
georef_check() {
  local input="$1" args
  georef_check_mode
  case "$georef_mode" in
    gpx) "$PYTHON_BIN" "$repo_root/tools/georef/georeference.py" check ;;
    exif)
      "$PYTHON_BIN" "$repo_root/tools/georef/georef_gps.py" --sparse "$OUTPUT_DIR/georef/0" \
        --positions "$OUTPUT_DIR/georef/gps_positions.txt" --crs "$GEOREF_CRS" --mode check \
        --max-error 20 --sparse-origin positions
      ;;
    positions)
      # Avec align/fallback, le recalage a déjà été appliqué : on vérifie le résultat georef/0 (repère positions).
      if [[ "$GEOREF_POSITIONS_MODE" == check ]]; then
        "$PYTHON_BIN" "$repo_root/tools/georef/georef_gps.py" --sparse "$input" \
          --positions "$SFM_SP_POSITIONS" --crs "$GEOREF_CRS" --mode check \
          --max-error "$GEOREF_POSITIONS_MAX_ERROR" --max-shift "$GEOREF_POSITIONS_MAX_SHIFT" --sparse-origin "$(georef_sparse_origin)" \
          --vertical-method "$GEOREF_VERTICAL_METHOD" --colmap-bin "$SFM_COLMAP_BIN" --images "$OUTPUT_DIR/images" \
          --time-offset "$GEOREF_POSITIONS_TIME_OFFSET" --use-altitude "$GEOREF_POSITIONS_USE_ALTITUDE" --align-method "$GEOREF_ALIGN_METHOD"
      else
        "$PYTHON_BIN" "$repo_root/tools/georef/georef_gps.py" --sparse "$OUTPUT_DIR/georef/0" \
          --positions "$SFM_SP_POSITIONS" --crs "$GEOREF_CRS" --mode check \
          --max-error "$GEOREF_POSITIONS_MAX_ERROR" --max-shift "$GEOREF_POSITIONS_MAX_SHIFT" --sparse-origin positions \
          --time-offset "$GEOREF_POSITIONS_TIME_OFFSET" --use-altitude "$GEOREF_POSITIONS_USE_ALTITUDE" --align-method "$GEOREF_ALIGN_METHOD"
      fi
      ;;
  esac
}

# Exporte la référence géographique à côté du splat final.
georef_export() {
  local splat="$1" source
  case "$(georef_stored_mode)" in
    gpx) "$PYTHON_BIN" "$repo_root/tools/georef/georeference.py" export ;;
    exif | positions)
      source=georef/gps_positions.txt
      [[ "$(georef_stored_mode)" == exif ]] || source="$SFM_SP_POSITIONS"
      "$PYTHON_BIN" - "$OUTPUT_DIR/georef/0/georef_stats.json" "$OUTPUT_DIR" "$splat" "$source" <<'PY'
import json, sys
from pathlib import Path
stats, output, splat, source = sys.argv[1:]
data = json.loads(Path(stats).read_text())
data["splat"] = Path(splat).name
data["source_positions"] = source
(Path(output) / (Path(splat).stem + ".georef.json")).write_text(json.dumps(data, indent=2) + "\n")
PY
      ;;
  esac
}

# Vrai si georef/0 est référencé : GPX, ou EXIF avec recalage réussi (status georeferenced).
georef_applied() {
  local mode stats="$OUTPUT_DIR/georef/0/georef_stats.json"
  mode="$(georef_stored_mode)"
  [[ "$mode" != none && -s "$stats" ]] || return 1
  [[ "$mode" == gpx ]] || grep -q '"status": "georeferenced"' "$stats"
}

# Transmet la référence aux nettoyages LiDAR, uniquement si le recalage a réussi.
georef_lidar_env() {
  local stats="$OUTPUT_DIR/georef/0/georef_stats.json"
  georef_applied || return 0
  if [[ "$LIDAR_COLMAP_ALIGN" == true ]]; then
    [[ -n "$LIDAR_COLMAP_GEOREF" ]] || export LIDAR_COLMAP_GEOREF="$stats"
  else
    [[ -n "$LIDAR_CLEAN_GEOREF" ]] || export LIDAR_CLEAN_GEOREF="$stats"
  fi
}
