#!/usr/bin/env bash
# Télécharge (vérification SHA-256) et enregistre les poids optionnels de Spirula : spirula weights set.
# Spirula exige cet enregistrement par compte et par HOME, avant d'utiliser ces modèles.
# Fichiers placés à côté du modèle SAM3 : <spirula-studio>/models/<modèle>.<extension> (SPIRULA_MODELS_DIR pour un autre dossier).
#
# Poids gérés (options de la configuration) :
#   TRAIN_SP_GEOMETRY_MODEL : moge2-vits, moge2-vitb, moge2-vitl, metric3d-vit-small, metric3d-vit-large
#   SFM_SP_FEATURES / SFM_SP_MATCHER : loma-b128, loma-b, loma-r, loma-l, loma-g (avec leur détecteur et descripteur)
# Les autres modèles (ALIKED, SAM 2.1, Marigold...) utilisent le téléchargement intégré de Spirula.
#
# Usage : bash install/spirula/install_weights.sh [--config FICHIER] [--all] [--no-download] [modèle|modèle=fichier ...]
#   sans argument      : moge2-vitb (défaut de TRAIN_SP_GEOMETRY_MODEL), plus tout <modèle>.* déjà présent dans models/
#   --config FICHIER   : les modèles demandés par cette configuration (géométrie, features, matcher LoMa)
#   --all              : tous les modèles gérés (plusieurs Go)
#   modèle             : ce modèle, téléchargé s'il n'est pas dans models/ ; modèle=fichier : fichier existant (relatif : sous models/)
#   --no-download      : n'enregistre que les fichiers déjà présents
# SPIRULA_WEIGHTS="..." remplace les arguments modèle. SPIRULA_BIN pour un binaire précis.
# Il revient à l'utilisateur de vérifier que la licence de chaque fichier autorise son usage. Appelé par install_spirula.sh.
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../tools/libs/scripts/spirula_common.sh
source "$script_dir/../../tools/libs/scripts/spirula_common.sh"
project_root="$(cd -- "$script_dir/../.." && pwd)"

hf() { echo "https://huggingface.co/$1/resolve/main/$2"; }
loma() { echo "https://github.com/davnords/storage/releases/download/loma/$1"; }

# weights_spec ID : "extension URL SHA-256" du fichier choisi (versions publiées, SHA-256 contrôlé par Spirula).
weights_spec() {
  case "$1" in
    moge2-vits) echo "pt $(hf microsoft/moge-2-vits-normal model.pt) 79a16621928c2bf0ed04659218c55c01075e950507f40bb3332fb4c873d3e1dc" ;;
    moge2-vitb) echo "pt $(hf microsoft/moge-2-vitb-normal model.pt) 16b8110e86d5dc5a849db120ca96ef3a223fd30b0c9146d1d81db504073da5f6" ;;
    moge2-vitl) echo "pt $(hf microsoft/moge-2-vitl-normal model.pt) 280741fd09bc3f403ccff9967784c2a391b52d2c0742ae3efdb21d9f90cc1a01" ;;
    metric3d-vit-small) echo "onnx $(hf onnx-community/metric3d-vit-small onnx/model_fp16.onnx) 4afcc0893dbb3c0c63e270f8bb24bfa63ccf2dc68ab9c0c3601fdae4f0aafd9b" ;;
    metric3d-vit-large) echo "onnx $(hf onnx-community/metric3d-vit-large onnx/model_fp16.onnx) bede661725a7e1808f2cd69d07f3d2a6e5b011a1bde4128e5df9d21232224d8e" ;;
    loma-dad) echo "onnx $(loma loma_detector.onnx) b6af99c5e730034ac9b675d1ebe05d0679af4569a3c26f10a6a50f91e02dc512" ;;
    loma-dedode-b) echo "onnx $(loma loma_descriptor_dedode_b.onnx) 82660a364299013618fe649092ebc4f617559f6a77e1ab5a3412be62a47ddc2d" ;;
    loma-dedode-g) echo "onnx $(loma loma_descriptor_dedode_g_bf16.onnx) 679b3ead5385b2bf0424548ed027edd48f96eb8b7cddcb42344e899cf0d97e7b" ;;
    loma-b128) echo "onnx $(loma loma_matcher_B128.onnx) e71ad490d13713374433a7ef99a7b4f4877d09338e40f347b7e64cc90150ee16" ;;
    loma-b) echo "onnx $(loma loma_matcher_B.onnx) ba5a2773b29cace19f1240e14e5a080cca3eaf9f69a7adb829a1d470557001c7" ;;
    loma-r) echo "onnx $(loma loma_matcher_R.onnx) 6c55247068568861d983b6005d9c401a4c62b8f8ea75d1a6925f13b0211407b5" ;;
    loma-l) echo "onnx $(loma loma_matcher_L.onnx) 918da5427f37c3d9e05264a58a4d05729f87d459c3d5d69add7ce72eeacea66d" ;;
    loma-g) echo "onnx $(loma loma_matcher_G.onnx) 62134cde779ed1031982c13c2c1952ed14856d715e97072364821a91f6276cf9" ;;
    *) return 1 ;;
  esac
}
all_ids=(moge2-vits moge2-vitb moge2-vitl metric3d-vit-small metric3d-vit-large
         loma-dad loma-dedode-b loma-dedode-g loma-b128 loma-b loma-r loma-l loma-g)

# Un matcher LoMa exige aussi le détecteur et le descripteur (dedode-b pour b128, dedode-g sinon).
add_id() {
  local id="$1" existing
  for existing in ${entries[@]+"${entries[@]}"}; do [[ "$existing" != "$id" ]] || return 0; done
  entries+=("$id")
}
add_loma() {
  add_id "$1"; add_id loma-dad
  if [[ "$1" == loma-b128 ]]; then add_id loma-dedode-b; else add_id loma-dedode-g; fi
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi
}

config="" all=false download=true
args=()
while (( $# )); do
  case "$1" in
    --config) config="${2:?--config exige un fichier}"; shift 2 ;;
    --all) all=true; shift ;;
    --no-download) download=false; shift ;;
    -h | --help) sed -n '2,19p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) args+=("$1"); shift ;;
  esac
done

spirula_bin="${SPIRULA_BIN:-$(default_spirula_bin)}"
if [[ "$spirula_bin" == */* ]]; then
  [[ -x "$spirula_bin" ]] || { echo "[ERREUR] Spirula introuvable : $spirula_bin" >&2; exit 1; }
else
  command -v "$spirula_bin" >/dev/null 2>&1 || { echo "[ERREUR] Spirula introuvable (lancer install_spirula.sh d'abord)." >&2; exit 1; }
fi

models_dir="${SPIRULA_MODELS_DIR:-${SPIRULA_REPO_DIR:-$(dirname "$project_root")/spirula-studio}/models}"
mkdir -p "$models_dir"

entries=()
# shellcheck disable=SC2206
[[ ${#args[@]} -gt 0 || -z "${SPIRULA_WEIGHTS:-}" ]] || args=(${SPIRULA_WEIGHTS})
if [[ "$all" == true ]]; then
  for id in "${all_ids[@]}"; do add_id "$id"; done
fi
if [[ -n "$config" ]]; then
  [[ -f "$config" ]] || { echo "[ERREUR] Configuration introuvable : $config" >&2; exit 1; }
  needed="$(
    set +u
    # shellcheck disable=SC1090
    source "$project_root/tools/libs/scripts/pipeline_config.sh"
    load_pipeline_defaults "$project_root" images
    source "$config"
    [[ "${TRAIN_SP_GEOMETRY:-false}" != true ]] || echo "${TRAIN_SP_GEOMETRY_MODEL:-}"
    [[ "${SFM_METHOD:-spirula}" != spirula ]] || echo "${SFM_SP_MATCHER:-} ${SFM_SP_FEATURES:-}"
  )"
  for id in $needed; do
    case "$id" in
      loma-*) add_loma "$id" ;;
      *) weights_spec "$id" >/dev/null 2>&1 && add_id "$id" ;;
    esac
  done
fi
for entry in ${args[@]+"${args[@]}"}; do
  [[ "${entry%%=*}" == "$entry" ]] && case "$entry" in loma-b128|loma-b|loma-r|loma-l|loma-g) add_loma "$entry"; continue ;; esac
  add_id "$entry"
done
if (( ${#entries[@]} == 0 )); then
  add_id moge2-vitb
  for id in "${all_ids[@]}"; do
    compgen -G "$models_dir/$id.*" >/dev/null && add_id "$id"
  done
fi

for entry in "${entries[@]}"; do
  id="${entry%%=*}"
  file=""
  if [[ "$id" != "$entry" ]]; then
    file="${entry#*=}"
    [[ "$file" == /* ]] || file="$models_dir/$file"
  else
    candidates=()
    for found in "$models_dir/$id".*; do [[ -e "$found" ]] && candidates+=("$found"); done
    if (( ${#candidates[@]} > 1 )); then
      echo "[ERREUR] $id : un seul fichier $models_dir/$id.* attendu (trouvé : ${#candidates[@]})." >&2; exit 1
    elif (( ${#candidates[@]} == 1 )); then
      file="${candidates[0]}"
    fi
  fi
  if [[ -z "$file" ]]; then
    [[ "$download" == true ]] || { echo "[poids] $id : aucun fichier dans $models_dir, ignoré (--no-download)."; continue; }
    spec="$(weights_spec "$id")" || { echo "[ERREUR] $id : aucun fichier dans $models_dir et pas de source connue ; utiliser $id=<fichier>." >&2; exit 1; }
    read -r extension url sha <<< "$spec"
    file="$models_dir/$id.$extension"
    echo "[poids] Téléchargement de $id : $url"
    curl -fL --retry 3 --retry-delay 2 -o "$file.part" "$url" ||
      { rm -f -- "$file.part"; echo "[ERREUR] Téléchargement de $id échoué." >&2; exit 1; }
    if [[ "$(sha256_of "$file.part")" != "$sha" ]]; then
      rm -f -- "$file.part"; echo "[ERREUR] $id : SHA-256 inattendu, fichier supprimé." >&2; exit 1
    fi
    mv -- "$file.part" "$file"
  fi
  [[ -s "$file" ]] || { echo "[ERREUR] Fichier de poids absent ou vide : $file" >&2; exit 1; }
  echo "[poids] Enregistrement de $id : $file"
  "$spirula_bin" weights set "$id" "$file" --yes
done
echo "[poids] Terminé."
"$spirula_bin" weights list || true
