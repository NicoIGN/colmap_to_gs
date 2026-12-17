#!/usr/bin/env bash
# Enregistre les fichiers de poids des modèles de géométrie de Spirula (spirula weights set).
# Spirula exige cet enregistrement par compte et par HOME, avant TRAIN_SP_GEOMETRY=true.
# Usage : SPIRULA_WEIGHTS="moge2-vitb=/chemin/fichier moge2-vitl=/chemin/autre" bash install/spirula/install_weights.sh
#   ou    bash install/spirula/install_weights.sh moge2-vitb=/chemin/fichier ...
# Sans entrée, affiche les poids déjà enregistrés et la commande à utiliser.
# SPIRULA_BIN pour un binaire spirula précis. Appelé par install_spirula.sh.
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

entries=("$@")
# shellcheck disable=SC2206
[[ $# -gt 0 || -z "${SPIRULA_WEIGHTS:-}" ]] || entries=(${SPIRULA_WEIGHTS})

if (( ${#entries[@]} == 0 )); then
  echo "[poids] Aucun poids fourni (SPIRULA_WEIGHTS vide). Poids enregistrés :"
  "$spirula_bin" weights list || true
  echo "[poids] Avant TRAIN_SP_GEOMETRY=true : \"$spirula_bin\" weights set moge2-vitb <fichier>"
  exit 0
fi

for entry in "${entries[@]}"; do
  id="${entry%%=*}"
  file="${entry#*=}"
  [[ "$id" != "$entry" && -s "$file" ]] ||
    { echo "[ERREUR] Entrée invalide ou fichier absent : $entry (attendu : <modèle>=<fichier>)." >&2; exit 1; }
  echo "[poids] Enregistrement de $id : $file"
  "$spirula_bin" weights set "$id" "$file" --yes
done
echo "[poids] Terminé."
"$spirula_bin" weights list || true
