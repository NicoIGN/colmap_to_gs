#!/usr/bin/env bash
# Installe le modèle Marigold v2 de Spirula (spirula geometry --install marigold-v2).
# Requis avant TRAIN_SP_GEOMETRY_MODEL=marigold-v2. Téléchargement d'environ 45 Go, 11 Go sur disque.
# Usage : bash install/spirula/install_marigold.sh   (SPIRULA_BIN pour un binaire spirula précis)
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

echo "[Marigold] Installation via : $spirula_bin geometry --install marigold-v2"
"$spirula_bin" geometry --install marigold-v2
echo "[Marigold] Installation terminée. Utiliser TRAIN_SP_GEOMETRY_MODEL=marigold-v2."
