#!/usr/bin/env bash
# Enregistre les fichiers de poids des modèles de géométrie de Spirula (spirula weights set).
# Spirula exige cet enregistrement par compte et par HOME, avant TRAIN_SP_GEOMETRY=true.
# Les fichiers se déposent à côté du modèle SAM3 : <spirula-studio>/models/ (SPIRULA_MODELS_DIR pour un autre dossier),
# nommés <modèle>.<extension>, par exemple models/moge2-vitb.safetensors.
# Usage : bash install/spirula/install_weights.sh                  enregistre tout <modèle>.* présent dans models/
#         bash install/spirula/install_weights.sh moge2-vitb       un modèle, fichier cherché dans models/
#         bash install/spirula/install_weights.sh moge2-vitb=/chemin/fichier   (chemin relatif : sous models/)
# SPIRULA_WEIGHTS="moge2-vitb=/chemin/fichier ..." remplace les arguments. SPIRULA_BIN pour un binaire précis.
# Appelé par install_spirula.sh.
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../tools/libs/scripts/spirula_common.sh
source "$script_dir/../../tools/libs/scripts/spirula_common.sh"

spirula_bin="${SPIRULA_BIN:-$(default_spirula_bin)}"
if [[ "$spirula_bin" == */* ]]; then
  [[ -x "$spirula_bin" ]] || { echo "[ERREUR] Spirula introuvable : $spirula_bin" >&2; exit 1; }
else
  command -v "$spirula_bin" >/dev/null 2>&1 || { echo "[ERREUR] Spirula introuvable (lancer install_spirula.sh d'abord)." >&2; exit 1; }
fi

project_root="$(cd -- "$script_dir/../.." && pwd)"
models_dir="${SPIRULA_MODELS_DIR:-${SPIRULA_REPO_DIR:-$(dirname "$project_root")/spirula-studio}/models}"
known_ids=(moge2-vits moge2-vitb moge2-vitl metric3d-vit-small metric3d-vit-large)

entries=("$@")
# shellcheck disable=SC2206
[[ $# -gt 0 || -z "${SPIRULA_WEIGHTS:-}" ]] || entries=(${SPIRULA_WEIGHTS})
if (( ${#entries[@]} == 0 )); then
  for id in "${known_ids[@]}"; do
    compgen -G "$models_dir/$id.*" >/dev/null && entries+=("$id")
  done
fi

if (( ${#entries[@]} == 0 )); then
  echo "[poids] Aucun fichier de poids dans $models_dir. Poids enregistrés :"
  "$spirula_bin" weights list || true
  echo "[poids] Déposer <modèle>.<extension> (ex. moge2-vitb.safetensors) dans $models_dir puis relancer, ou :"
  echo "[poids]   \"$spirula_bin\" weights set moge2-vitb <fichier>"
  exit 0
fi

for entry in "${entries[@]}"; do
  id="${entry%%=*}"
  if [[ "$id" == "$entry" ]]; then
    candidates=("$models_dir/$id".*)
    [[ -e "${candidates[0]}" && ${#candidates[@]} -eq 1 ]] ||
      { echo "[ERREUR] $id : un seul fichier $models_dir/$id.* attendu (trouvé : ${#candidates[@]})." >&2; exit 1; }
    file="${candidates[0]}"
  else
    file="${entry#*=}"
    [[ "$file" == /* ]] || file="$models_dir/$file"
  fi
  [[ -s "$file" ]] || { echo "[ERREUR] Fichier de poids absent ou vide : $file" >&2; exit 1; }
  echo "[poids] Enregistrement de $id : $file"
  "$spirula_bin" weights set "$id" "$file" --yes
done
echo "[poids] Terminé."
"$spirula_bin" weights list || true
