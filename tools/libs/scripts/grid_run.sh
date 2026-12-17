#!/usr/bin/env bash
# Mode GRID des lanceurs launch_images_to_3dgs.sh et launch_panoramax_to_3dgs.sh (--grid).
# Sourcé, pas exécuté. Local par défaut ; --slurm soumet un job tableau Slurm (une tâche gpu:1 par
# dalle, au plus NUM_GPUS tâches simultanées). Chaque tâche relance le lanceur avec --tile ID.
#
# Chaque dalle est une exécution indépendante du pipeline (images ou Panoramax), calculée avec
# une marge puis clippée à l'emprise de la dalle. Sorties : GRID_OUTPUT_DIR/splats/<dalle>.splat,
# Sorties : GRID_OUTPUT_DIR/splats/<dalle>.splat, <dalle>.pipeline_report.json, colmap/<stem>/{cameras,images,points3D}.bin
# (sparse d'initialisation de chaque dalle), manifest.json, logs/grid.log et work/<dalle>/tile.log.

source "$(dirname -- "${BASH_SOURCE[0]}")/shell_helpers.sh"
source "$(dirname -- "${BASH_SOURCE[0]}")/pipeline_config.sh"
source "$(dirname -- "${BASH_SOURCE[0]}")/pipeline_slurm.sh"
source "$(dirname -- "${BASH_SOURCE[0]}")/../../export/export.sh"

# Valide la configuration avec les mêmes contrôles que les lanceurs mono-dalle, avant toute soumission Slurm.
# Chaque validation tourne dans un sous-shell : un échec affiche les erreurs puis arrête la soumission.
grid_validate_config() {
  local repo_root="$1" grid_source="$2" config="$3"
  case "$grid_source" in
    images)
      (
        source "$repo_root/tools/libs/common.sh"
        load_config "$config" ""
      ) || die "Configuration invalide : aucune tâche Slurm soumise."
      ;;
    panoramax)
      (
        source "$repo_root/tools/libs/scripts/pipeline_config.sh"
        load_pipeline_defaults "$repo_root" panoramax
        source "$config"
        source "$repo_root/tools/panoramax/validate_config.sh"
        GRID_VALIDATE=true validate_config slurm
      ) || die "Configuration invalide : aucune tâche Slurm soumise."
      ;;
  esac
}

# grid_run REPO_ROOT SOURCE CONFIG [--plan-only] [--merge-only] [--redo] [--slurm]
# SOURCE : panoramax | images.
grid_run() {
  local repo_root="$1" grid_source="$2" config plan_only=false redo=false slurm=false tile="" tile_ids=()
  local merge_only=false phase=""
  shift 2
  [[ $# -ge 1 ]] || die "CONFIG requis avec --grid."
  config="$(resolve_path "$1")"
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --plan-only) plan_only=true ;;
      --merge-only) merge_only=true ;;
      --redo) redo=true ;;
      --phase) [[ $# -ge 2 && -n "$2" ]] || die "--phase : étape attendue."
        phase="$2"; shift ;;
      --slurm) slurm=true ;;
      --tile) [[ $# -ge 2 && "$2" =~ ^tile_[0-9]{3}_[0-9]{3}$ ]] || die "--tile : identifiant de dalle attendu (ex. tile_009_008)."
        tile="$2"; tile_ids+=("$2"); shift ;;
      *) die "Option inconnue avec --grid : $1" ;;
    esac
    shift
  done
  [[ -f "$config" ]] || die "Configuration introuvable : $config"
  if [[ "$merge_only" == true ]]; then
    [[ "$grid_source" == images ]] || die "--merge-only est réservé au mode GRID images."
    [[ "$redo" != true ]] || die "--merge-only et --redo sont incompatibles."
    [[ -z "$phase" ]] || die "--merge-only et --phase sont incompatibles."
  fi

  load_pipeline_defaults "$repo_root" libs
  source "$config"
  reject_legacy_config || return 1
  [[ "${PIPELINE_CLEANUP_ON_SUCCESS:?}" == true || "${PIPELINE_CLEANUP_ON_SUCCESS:?}" == false ]] ||
    die "PIPELINE_CLEANUP_ON_SUCCESS doit valoir true ou false."
  [[ "$SPLIT_NUM_BLOCKS" == 1 ]] || die "Mode GRID : SPLIT_NUM_BLOCKS doit valoir 1 (actuel : $SPLIT_NUM_BLOCKS)."
  is_positive_integer "$NUM_CPUS" || die "NUM_CPUS doit être un entier >= 1."
  is_positive_integer "$NUM_GPUS" || die "NUM_GPUS doit être un entier >= 1."
  (( NUM_CPUS * NUM_GPUS <= 128 )) || die "Mode GRID : NUM_CPUS x NUM_GPUS doit être < 128 (actuel : $((NUM_CPUS * NUM_GPUS)))."
  case "$grid_source" in
    panoramax)
      [[ -z "${BBOX+x}" ]] || die "Mode GRID panoramax : retirer BBOX de la configuration ; utiliser GRID_BBOX pour l'emprise globale."
      [[ -z "${GRID_POSITIONS:-}" ]] || die "Mode GRID panoramax : les positions viennent de l'EXIF ; GRID_POSITIONS n'est pas utilisé."
      [[ -z "${SFM_SP_POSITIONS:-}" ]] || die "Mode GRID panoramax : SFM_SP_POSITIONS global n'est pas compatible avec les dalles ; les positions viennent de l'EXIF."
      ;;
    images) reject_panoramax_params
      [[ -z "${BBOX+x}" ]] || die "Mode GRID images : retirer BBOX ; utiliser GRID_BBOX pour l'emprise globale."
      [[ -d "${SFM_IMAGES_DIR:-}" ]] || die "Mode GRID images : SFM_IMAGES_DIR doit être un dossier existant."
      [[ -z "${GRID_POSITIONS:-}" || -f "$GRID_POSITIONS" ]] || die "GRID_POSITIONS doit être un fichier existant." ;;
    *) die "Source GRID inconnue : $grid_source" ;;
  esac
  [[ -n "${GRID_BBOX:-}" ]] || die "GRID_BBOX est requis (xmin,ymin,xmax,ymax)."
  [[ -z "${SFM_COLMAP_DIR:-}" ]] || die "SFM_COLMAP_DIR n'est pas disponible en mode --grid."
  GEOREF_CRS="$(normalize_crs "$GEOREF_CRS")" || die "GEOREF_CRS doit être un code EPSG (ex. EPSG:2154)."
  [[ -n "${OUTPUT_DIR:-}" ]] || die "OUTPUT_DIR est requis."
  if [[ "$slurm" == true ]]; then
    [[ -n "${SLURM_MEMORY:-}" ]] || die "--slurm : SLURM_MEMORY est vide ; le renseigner dans la configuration."
    [[ -n "${SLURM_TIME_LIMIT:-}" ]] || die "--slurm : SLURM_TIME_LIMIT est vide ; le renseigner dans la configuration."
    grid_validate_config "$repo_root" "$grid_source" "$config"
  fi

  local grid_py="$repo_root/tools/grid/grid_tiles.py"
  mkdir -p "$OUTPUT_DIR"
  OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"
  GRID_OUTPUT_DIR="${GRID_OUTPUT_DIR:-$OUTPUT_DIR/grid}"
  mkdir -p "$GRID_OUTPUT_DIR"
  GRID_OUTPUT_DIR="$(cd -- "$GRID_OUTPUT_DIR" && pwd)"
  local work_dir="$GRID_OUTPUT_DIR/work" log_dir="$GRID_OUTPUT_DIR/logs"
  local splat_dir="$GRID_OUTPUT_DIR/splats" colmap_dir="$GRID_OUTPUT_DIR/colmap" manifest="$GRID_OUTPUT_DIR/manifest.json"
  local export_base="${EXPORT_SPLAT_NAME:-$(basename -- "$OUTPUT_DIR").splat}"
  export_base="${export_base%.splat}"
  mkdir -p "$work_dir" "$log_dir" "$splat_dir" "$colmap_dir"

  python3 "$grid_py" plan --bbox "$GRID_BBOX" --crs "$GEOREF_CRS" --tile-size "$GRID_TILE_SIZE" \
    --overlap "$GRID_OVERLAP" --margin "$GRID_MARGIN" --output "$manifest" --protect-existing
  local tile_lines=()
  while IFS= read -r line; do tile_lines+=("$line"); done < <(python3 "$grid_py" tiles --manifest "$manifest")
  echo "[GRID] ${#tile_lines[@]} dalle(s), marge ${GRID_MARGIN} m, extension par côté voisin ${GRID_OVERLAP} m, $NUM_GPUS GPU(s), $NUM_CPUS CPU(s) par dalle."

  if [[ "$plan_only" == true ]]; then
    printf '%s\n' ${tile_lines[@]+"${tile_lines[@]}"}
    return 0
  fi

  if [[ -n "$tile" ]]; then
    local requested
    for requested in ${tile_ids[@]+"${tile_ids[@]}"}; do
      printf '%s\n' ${tile_lines[@]+"${tile_lines[@]}"} | cut -f1 | grep -qx "$requested" || die "--tile : dalle $requested absente du manifest."
    done
    (( ${#tile_ids[@]} > 1 )) || NUM_GPUS=1
  fi

  if [[ "$slurm" == true ]]; then
    grid_submit "$repo_root" "$grid_source" "$config" "$log_dir" "$redo" "${#tile_lines[@]}" "$manifest" "$work_dir" "$merge_only" "${tile_ids[*]-}" "$phase"
    return 0
  fi

  # Listes d'images par dalle, faites une seule fois avant les workers (la soumission Slurm les fait dans grid-prep).
  if [[ "$grid_source" == images && "$merge_only" != true ]]; then
    python3 "$grid_py" select-images --manifest "$manifest" --images "$SFM_IMAGES_DIR" --output-dir "$work_dir" \
      ${GRID_POSITIONS:+--positions "$GRID_POSITIONS"} ${SFM_SP_POSITIONS:+--global-metric "$SFM_SP_POSITIONS"}
  fi

  local pipeline_args=()
  [[ "$redo" != true ]] || pipeline_args=(--redo)
  [[ -z "$phase" ]] || pipeline_args+=(--phase "$phase")
  [[ "$merge_only" != true ]] || pipeline_args=(--phase merge)

  grid_run_tile() {
    local id="$1" x0="$2" y0="$3" x1="$4" y1="$5" cx0="$6" cy0="$7" cx1="$8" cy1="$9"
    local tile_dir="$work_dir/$id" run_dir splat_out tile_conf tile_splat tile_report
    run_dir="$tile_dir/run"
    tile_splat="${export_base}_$id.splat"
    splat_out="$splat_dir/$tile_splat"
    tile_report="$splat_dir/${export_base}_$id.pipeline_report.json"
    tile_conf="$tile_dir/tile.conf"

    if [[ -f "$splat_out" && "$redo" != true ]]; then
      "${PYTHON_BIN:?}" "$repo_root/tools/libs/python/pipeline_report.py" merge-grid \
        --workspace "$tile_dir" --output "$tile_report" --allow-missing || return 1
      echo "[SKIP] $id : déjà exporté"
      return 0
    fi
    if [[ "$grid_source" == images && "$merge_only" != true && -z "$(ls -A "$tile_dir/images" 2>/dev/null)" ]]; then
      echo "[WARN] $id : aucune image dans la dalle (ou seulement dans la marge), dalle non calculée"
      return 0
    fi

    mkdir -p "$tile_dir"
    # Fichier métrique propre à la dalle (images seulement) : utilisé par Spirula et par le géoréférencement.
    local metric_line="" panoramax_lines=""
    if [[ "$grid_source" == images && -f "$tile_dir/metric_positions.txt" ]]; then
      metric_line="SFM_SP_POSITIONS=\"$tile_dir/metric_positions.txt\""
    fi
    if [[ "$grid_source" == panoramax ]]; then
      panoramax_lines="BBOX=\"$cx0,$cy0,$cx1,$cy1\"
GEOREF_CRS=\"$GEOREF_CRS\""
    fi
    cat > "$tile_conf" <<EOF
# Généré par grid_run.sh : configuration utilisateur puis surcharges de la dalle.
source "$config"
OUTPUT_DIR="$run_dir"
EXPORT_SPLAT_NAME="$tile_splat"
SPLIT_NUM_BLOCKS=1
NUM_GPUS=1
$panoramax_lines
$metric_line
EOF

    echo "[tile] $id : pipeline $grid_source démarré ($(date '+%F %T'))"
    if [[ "$grid_source" == panoramax ]]; then
      PIPELINE_DEFER_CLEANUP=true bash "$repo_root/scripts/local/panoramax_to_3dgs.sh" "$tile_conf" all ${pipeline_args[@]+"${pipeline_args[@]}"} || return 1
    else
      PIPELINE_DEFER_CLEANUP=true bash "$repo_root/scripts/local/images_to_3dgs.sh" "$tile_conf" --images "$tile_dir/images" ${pipeline_args[@]+"${pipeline_args[@]}"} || return 1
    fi
    echo "[tile] $id : pipeline terminé, export et découpe ($(date '+%F %T'))"

    # Sparse d'initialisation produit par la fin de pipeline (run/colmap/<stem de la dalle>/), copié avant
    # le nettoyage de run/.
    local init_file
    if [[ -d "$run_dir/colmap" ]]; then
      cp -a -- "$run_dir/colmap/." "$colmap_dir/" || return 1
    else
      echo "[AVERTISSEMENT] $id : pas de découpage dans run/, sparse d'initialisation non copié."
    fi

    python3 "$repo_root/tools/export/filter_splat_by_bbox.py" \
      --input "$run_dir/$tile_splat" --output "$splat_out" --format splat \
      --georef "$run_dir/${tile_splat%.splat}.metadata.json" --crs "$GEOREF_CRS" \
      --bbox "$x0,$y0,$x1,$y1" --overwrite || return 1
    if [[ ! -f "$splat_out" ]]; then
      echo "[SKIP] $id : aucun splat dans la dalle après découpage, rien exporté"
      return 0
    fi
    "${PYTHON_BIN:?}" "$repo_root/tools/libs/python/pipeline_report.py" merge-grid \
      --workspace "$tile_dir" --output "$tile_report" || return 1
    cleanup_pipeline_artifacts "$tile_dir" "$splat_out" true || return 1
    echo "[OK] $id -> $splat_out"
  }

  [[ -n "$tile" ]] || rm -f "$log_dir/failed.txt"
  local pids=() worker index id x0 y0 x1 y1 cx0 cy0 cx1 cy1
  # Sans contrôle de job, bash ignore SIGINT dans les sous-shells en arrière-plan : chaque worker
  # reçoit son propre groupe de processus, et le parent le tue sur ^C / TERM.
  set -m
  for worker in $(seq 0 $((NUM_GPUS - 1))); do
    (
      export CUDA_VISIBLE_DEVICES="$worker"
      for index in "${!tile_lines[@]}"; do
        (( index % NUM_GPUS == worker )) || continue
        IFS=$'\t' read -r id x0 y0 x1 y1 cx0 cy0 cx1 cy1 <<< "${tile_lines[$index]}"
        [[ -z "$tile" || " ${tile_ids[*]-} " == *" $id "* ]] || continue
        mkdir -p "$work_dir/$id"
        echo "[START] $id (GPU $worker) : log $work_dir/$id/tile.log" | tee -a "$log_dir/grid.log"
        if grid_run_tile "$id" "$x0" "$y0" "$x1" "$y1" "$cx0" "$cy0" "$cx1" "$cy1" > "$work_dir/$id/tile.log" 2>&1; then
          echo "[END] $id : OK" | tee -a "$log_dir/grid.log"
        else
          echo "$id" >> "$log_dir/failed.txt"
          echo "[END] $id : ÉCHEC, voir $work_dir/$id/tile.log" | tee -a "$log_dir/grid.log" >&2
        fi
      done
    ) &
    pids+=("$!")
  done
  set +m
  trap 'echo "[INTERRUPTION] arrêt des dalles en cours" | tee -a "$log_dir/grid.log" >&2; kill -TERM -- "${pids[@]/#/-}" 2>/dev/null; exit 130' INT TERM
  for pid in ${pids[@]+"${pids[@]}"}; do
    wait "$pid" || true
  done
  trap - INT TERM

  [[ ! -f "$log_dir/failed.txt" ]] || die "Mode GRID : dalles en échec : $(tr '\n' ' ' < "$log_dir/failed.txt") (logs : $log_dir/grid.log et $work_dir/<dalle>/tile.log)."
  echo "[TERMINE] $(find "$splat_dir" -maxdepth 1 -type f -name '*.splat' | wc -l) dalle(s) exportée(s) dans $splat_dir"
}

# Job Slurm en tableau : une tâche par dalle (gpu:1), au plus NUM_GPUS tâches simultanées.
# Chaque tâche relance le lanceur --grid --tile <identifiant de dalle> en local dans son allocation.
grid_submit() {
  local repo_root="$1" grid_source="$2" config="$3" log_dir="$4" redo="$5" tiles="$6" manifest="$7" work_dir="$8"
  local merge_only="${9:-false}" only_tile="${10:-}" only_phase="${11:-}"
  local launcher="$repo_root/scripts/launch_${grid_source}_to_3dgs.sh" gres="gpu:1" cmd
  command -v sbatch >/dev/null || die "sbatch introuvable."
  [[ -z "${SLURM_GPU_TYPE:-}" ]] || gres="gpu:$SLURM_GPU_TYPE:1"

  printf -v cmd 'export OMP_NUM_THREADS=%q PYTHONUNBUFFERED=1; ' "$NUM_CPUS"
  [[ -z "${SLURM_ENV_SETUP:-}" ]] || printf -v cmd '%s. %q; ' "$cmd" "$SLURM_ENV_SETUP"
  printf -v cmd '%sbash %q %q --grid' "$cmd" "$launcher" "$config"
  [[ "$redo" != true ]] || cmd+=" --redo"
  [[ "$merge_only" != true ]] || cmd+=" --merge-only"
  [[ -z "$only_phase" ]] || printf -v cmd '%s --phase %q' "$cmd" "$only_phase"
  if [[ -n "$only_tile" ]]; then
    local selected=($only_tile)
    tiles=${#selected[@]}
    if (( tiles == 1 )); then
      printf -v cmd '%s --tile %q' "$cmd" "${selected[0]}"
    else
      local id_list
      printf -v id_list '%s\\n' "${selected[@]}"
      printf -v cmd '%s --tile "$(printf %%b %q | sed -n "$((SLURM_ARRAY_TASK_ID + 1))p")"' "$cmd" "$id_list"
    fi
  else
    cmd+=' --tile "$(python3 '"$(printf %q "$repo_root/tools/grid/grid_tiles.py")"' tiles --manifest '"$(printf %q "$manifest")"' | sed -n "$((SLURM_ARRAY_TASK_ID + 1))p" | cut -f1)"'
  fi

  local common=(--parsable --nodes=1 --ntasks=1 --export=ALL
    "--mem=$SLURM_MEMORY" "--time=$SLURM_TIME_LIMIT" "--chdir=$PWD")
  [[ -z "${SLURM_PARTITION:-}" ]] || common+=("--partition=$SLURM_PARTITION")
  [[ -z "${SLURM_ACCOUNT:-}" ]] || common+=("--account=$SLURM_ACCOUNT")
  [[ -z "${SLURM_QOS:-}" ]] || common+=("--qos=$SLURM_QOS")

  PIPELINE_SUBMITTED_JOBS=()
  local dependency=() prep_job=""
  if [[ "$grid_source" == images && "$merge_only" != true ]]; then
    local prep_cmd select_cmd
    printf -v select_cmd 'python3 %q select-images --manifest %q --images %q --output-dir %q' \
      "$repo_root/tools/grid/grid_tiles.py" "$manifest" "$SFM_IMAGES_DIR" "$work_dir"
    [[ -z "${GRID_POSITIONS:-}" ]] || printf -v select_cmd '%s --positions %q' "$select_cmd" "$GRID_POSITIONS"
    [[ -z "${SFM_SP_POSITIONS:-}" ]] || printf -v select_cmd '%s --global-metric %q' "$select_cmd" "$SFM_SP_POSITIONS"
    printf -v prep_cmd 'export PYTHONUNBUFFERED=1; '
    [[ -z "${SLURM_ENV_SETUP:-}" ]] || printf -v prep_cmd '%s. %q; ' "$prep_cmd" "$SLURM_ENV_SETUP"
    prep_cmd+="$select_cmd"
    pipeline_submit_job "grid-prep" "${common[@]}" --job-name=grid-prep --cpus-per-task=1 --gres=none \
      "--output=$log_dir/prep-%j.out" "--error=$log_dir/prep-%j.out" "--wrap=$prep_cmd" ||
      die "Soumission GRID (préparation) échouée."
    prep_job="$PIPELINE_JOB_ID"
    dependency=("--dependency=afterok:$prep_job" --kill-on-invalid-dep=yes)
    echo "[slurm] GRID images : préparation job $prep_job (select-images) ; log : $log_dir/prep-$prep_job.out"
  fi

  touch "$log_dir/grid.log"
  local sbatch_args=("--array=0-$((tiles - 1))%$NUM_GPUS" "--job-name=grid-$grid_source"
    "--cpus-per-task=$NUM_CPUS" "--gres=$gres" ${dependency[@]+"${dependency[@]}"}
    "--output=$log_dir/slurm-%A_%a.out" "--error=$log_dir/slurm-%A_%a.out")
  pipeline_submit_job "grid-$grid_source" "${common[@]}" "${sbatch_args[@]}" "--wrap=$cmd" ||
    die "Soumission GRID échouée."
  local job_array="$PIPELINE_JOB_ID"
  echo "[slurm] GRID $grid_source : job tableau $job_array, $tiles dalle(s), $NUM_GPUS simultanée(s) au maximum."
  echo "[slurm] Progression par dalle : $log_dir/grid.log (rempli au démarrage des dalles) ; logs dalle : $work_dir/<dalle>/tile.log"
  if [[ -n "$prep_job" ]]; then
    echo "[slurm] Suivi : squeue -j $prep_job,$job_array ; annulation : scancel $prep_job $job_array"
  else
    echo "[slurm] Suivi : squeue -j $job_array ; annulation : scancel $job_array"
  fi
}

