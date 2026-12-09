# Filtre de densité du sparse, partagé par tools/sfm/run_standard_images.sh et Panoramax.
# Requiert repo_root, PYTHON_BIN, NUM_CPUS, SFM_DENSITY_* et die.
#
# Usage : sparse_density_stage INPUT_DIR OUTPUT_DIR GUARD_DIR...
#   Produit OUTPUT_DIR_clean (et OUTPUT_DIR_rejected) ; le marqueur .density_done
#   contient la version du filtre et les réglages, pour invalider le cache.

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  case "${1:-}" in
    -h|--help)
      cat <<'EOF'
Filtre de densité du sparse (bibliothèque sourcée par les pipelines, pas un programme autonome).

Usage (depuis un autre script) : sparse_density_stage INPUT_DIR OUTPUT_DIR [GUARD_DIR...]
  Produit OUTPUT_DIR_clean et OUTPUT_DIR_rejected.

Variables requises : repo_root, PYTHON_BIN, NUM_CPUS, SFM_DENSITY_VOTE_FRACTION,
SFM_DENSITY_FAR_SUPPORT_RATE, SFM_DENSITY_Z_LOW_QUANTILE, SFM_DENSITY_Z_HIGH_QUANTILE,
SFM_DENSITY_PLANAR_QUANTILE, SFM_DENSITY_MIN_VIEWS, et la fonction die.
Configuration : SFM_FILTER_DENSITY=true (config/defaults/sfm.default.sh).
EOF
      exit 0
      ;;
    *)
      echo "Ce fichier est une bibliothèque : utiliser --help pour l'aide." >&2
      exit 1
      ;;
  esac
fi
sparse_density_stage() {
  local input="$1" output="$2" clean cached="" key version guard
  shift 2
  clean="${output}_clean"
  local filter="$repo_root/tools/sfm/filter_sparse_density.py"
  local resume="$repo_root/tools/sfm/resume.py"

  version="$("$PYTHON_BIN" "$filter" --version)"
  [[ "$version" =~ ^[0-9]+$ ]] || die "Version du filtre de densité invalide : $version"
  awk -v v="$SFM_DENSITY_VOTE_FRACTION" 'BEGIN { exit !(v > 0 && v < 1) }' ||
    die "SFM_DENSITY_VOTE_FRACTION='$SFM_DENSITY_VOTE_FRACTION' doit être dans ]0,1[."
  awk -v v="$SFM_DENSITY_FAR_SUPPORT_RATE" 'BEGIN { exit !(v > 0 && v <= 1) }' ||
    die "SFM_DENSITY_FAR_SUPPORT_RATE='$SFM_DENSITY_FAR_SUPPORT_RATE' doit être dans ]0,1]."

  [[ "$SFM_DENSITY_MIN_VIEWS" =~ ^[1-9][0-9]*$ ]] ||
    die "SFM_DENSITY_MIN_VIEWS='$SFM_DENSITY_MIN_VIEWS' doit être un entier >= 1."
  key="$version $SFM_DENSITY_VOTE_FRACTION $SFM_DENSITY_FAR_SUPPORT_RATE $SFM_DENSITY_Z_LOW_QUANTILE $SFM_DENSITY_Z_HIGH_QUANTILE $SFM_DENSITY_PLANAR_QUANTILE $SFM_DENSITY_MIN_VIEWS"
  if [[ -f "$clean/.density_done" ]]; then
    IFS= read -r cached < "$clean/.density_done" || true
  fi
  if [[ "$cached" == "$key" ]]; then
    [[ -s "$clean/density_report.json" ]] || die "Filtrage sparse incomplet."
    "$PYTHON_BIN" "$resume" "$clean"
    return 0
  fi
  for guard in "$@"; do
    [[ ! -e "$guard" || -z "$(ls -A "$guard" 2>/dev/null)" ]] ||
      die "Réglages ou version du filtre de densité modifiés : choisir un nouvel OUTPUT_DIR pour refaire le découpage et l'entraînement."
  done
  "$PYTHON_BIN" "$filter" \
    --input "$input" --output "$output" \
    --vote-fraction "$SFM_DENSITY_VOTE_FRACTION" \
    --far-support-rate "$SFM_DENSITY_FAR_SUPPORT_RATE" \
    --z-quantiles "$SFM_DENSITY_Z_LOW_QUANTILE" "$SFM_DENSITY_Z_HIGH_QUANTILE" \
    --planar-quantile "$SFM_DENSITY_PLANAR_QUANTILE" \
    --min-views "$SFM_DENSITY_MIN_VIEWS" \
    --workers "$NUM_CPUS" --verbose
  "$PYTHON_BIN" "$resume" "$clean"
  printf '%s\n' "$key" > "$clean/.density_done"
}

# Le découpage doit partir de sparse_clean quand le filtre est actif ; un blocs/ issu d'une autre source est refusé.
# Args: blocks_dir split_source
blocks_record_split_source() {
  printf '%s\n' "$2" > "$1/.split_source"
}

# Le découpage doit partir de la source courante (sparse_clean si le filtre est actif, sparse_ground si l'enrichissement
# est actif). Source différente : blocs/ archivé puis refait, sauf si un entraînement a déjà produit des sorties.
# Args: blocks_dir gs_dir split_source
blocks_check_split_source() {
  local blocks="$1" gs="$2" source="$3" recorded="" stamp
  [[ -s "$blocks/manifest.json" ]] || return 0
  [[ -f "$blocks/.split_source" ]] && IFS= read -r recorded < "$blocks/.split_source"
  [[ "$recorded" != "$source" ]] || return 0
  [[ -z "$(ls -A "$gs" 2>/dev/null)" ]] ||
    die "Blocs découpés depuis ${recorded:-une source inconnue} au lieu de $source, avec des sorties d'entraînement déjà présentes : choisir un nouvel OUTPUT_DIR."
  stamp="$(date +%Y%m%d-%H%M%S)"
  mv -- "$blocks" "$blocks.replaced-$stamp"
  printf '[découpage] Blocs précédents (source %s) archivés dans %s : redécoupage depuis %s.\n' \
    "${recorded:-inconnue}" "$blocks.replaced-$stamp" "$source"
}
