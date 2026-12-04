#!/usr/bin/env bash

set -Eeuo pipefail

# Installe le convertisseur 3dgs-ply-3dtiles-converter (https://github.com/razor-ai/3dgs-ply-3dtiles-converter)
# dans <dossier parent de colmap_to_gs>/3dtiles, à côté du dépôt, comme spirula-studio.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

CONVERTER_URL="${PLY_3DTILES_REPO_URL:-https://github.com/razor-ai/3dgs-ply-3dtiles-converter.git}"
CONVERTER_REF="${PLY_3DTILES_GIT_REF:-main}"
REPO_DIR="${PLY_3DTILES_CONVERTER_ROOT:-$(dirname "${PROJECT_ROOT}")/3dtiles}"
CLEAN=false

die() {
  echo "[3dtiles] [ERREUR] $*" >&2
  exit 1
}

usage() {
  cat <<EOF
Usage : bash install/3dtiles/install_3dtiles.sh [--repo-dir PATH] [--repo-url URL] [--ref REF] [--clean]

  --repo-dir PATH  dossier d'installation ; défaut : <colmap_to_gs>/../3dtiles (ou \$PLY_3DTILES_CONVERTER_ROOT)
  --repo-url URL   dépôt à cloner ; défaut : dépôt officiel
  --ref REF        branche, tag ou commit ; défaut : main (ou \$PLY_3DTILES_GIT_REF)
  --clean          supprime le dossier existant et réinstalle
  -h, --help       affiche cette aide
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo-dir) [[ $# -ge 2 ]] || die "--repo-dir attend un chemin."; REPO_DIR="$2"; shift 2 ;;
    --repo-url) [[ $# -ge 2 ]] || die "--repo-url attend une URL."; CONVERTER_URL="$2"; shift 2 ;;
    --ref) [[ $# -ge 2 ]] || die "--ref attend une valeur."; CONVERTER_REF="$2"; shift 2 ;;
    --clean) CLEAN=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Option inconnue : $1" ;;
  esac
done

command -v git >/dev/null || die "git introuvable."
command -v node >/dev/null || die "node introuvable (Node.js 18+ requis)."
command -v npm >/dev/null || die "npm introuvable."
node_major="$(node -p 'process.versions.node.split(".")[0]')"
(( node_major >= 18 )) || die "Node.js 18+ requis (actuel : $(node -v))."

if [[ "$CLEAN" == true && -e "$REPO_DIR" ]]; then
  rm -rf -- "$REPO_DIR"
fi

if [[ -d "$REPO_DIR/.git" ]]; then
  echo "[3dtiles] Dépôt existant : $REPO_DIR"
  git -C "$REPO_DIR" fetch --quiet origin "$CONVERTER_REF"
  git -C "$REPO_DIR" checkout --quiet FETCH_HEAD
else
  [[ ! -e "$REPO_DIR" ]] || die "$REPO_DIR existe sans dépôt git ; utiliser --clean ou un autre --repo-dir."
  echo "[3dtiles] Clonage de $CONVERTER_URL dans $REPO_DIR"
  git clone --quiet "$CONVERTER_URL" "$REPO_DIR"
  git -C "$REPO_DIR" checkout --quiet "$CONVERTER_REF"
fi

echo "[3dtiles] Installation des dépendances npm"
if [[ -f "$REPO_DIR/package-lock.json" ]]; then
  npm ci --prefix "$REPO_DIR" --no-audit --no-fund
else
  npm install --prefix "$REPO_DIR" --no-audit --no-fund
fi

entry="$REPO_DIR/bin/3dgs-ply-3dtiles-converter.js"
[[ -f "$entry" ]] || die "Point d'entrée absent : $entry"
node "$entry" --help >/dev/null 2>&1 || die "Le convertisseur ne répond pas à --help."

echo "[3dtiles] Convertisseur installé : $REPO_DIR (commit $(git -C "$REPO_DIR" rev-parse --short HEAD))"
echo "[3dtiles] Pour un autre emplacement : export PLY_3DTILES_CONVERTER_ROOT=$REPO_DIR"
