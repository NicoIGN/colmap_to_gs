
#!/usr/bin/env bash

set -Eeuo pipefail

# ===============================================================
# Configuration
# ===============================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

SPIRULA_URL="https://github.com/harry7557558/spirula-studio.git"
# Version figée de Spirula : tag (ou branche) du dépôt amont, extrait par l'installateur.
SPIRULA_GIT_TAG="${SPIRULA_GIT_TAG:-v2026.11.27}"
REPO_DIR="${SPIRULA_REPO_DIR:-$(dirname "${PROJECT_ROOT}")/spirula-studio}"

SAM3_MODEL_URL="https://huggingface.co/PABannier/sam3.cpp/resolve/main/sam3-q4_0.ggml"
SAM3_MODEL_PATH="${SPIRULA_SAM3_MODEL:-${REPO_DIR}/models/sam3-q4_0.ggml}"

# GUI désactivée par défaut : elle nécessite X11 et OpenGL (SPIRULA_BUILD_GUI=ON pour l'activer).
SPIRULA_BUILD_GUI="${SPIRULA_BUILD_GUI:-OFF}"

# ===============================================================
# Logging et gestion des erreurs
# ===============================================================

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="/tmp/spirula_install_${TIMESTAMP}.log"

mkdir -p "$(dirname "${LOG_FILE}")"
exec > >(tee -a "${LOG_FILE}") 2>&1

log() {
    echo "[Spirula] $*"
}

die() {
    log "[ERREUR] $*"
    exit 1
}

on_error() {
    local status=$?
    local line="${1:-?}"

    echo
    log "[ERREUR] Échec ligne ${line} (code ${status})."
    log "[ERREUR] Log : ${LOG_FILE}"

    exit "${status}"
}

trap 'on_error $LINENO' ERR

# ===============================================================
# Arguments
# ===============================================================

CLEAN=0
UPDATE=0
KEEP_ARTIFACTS=0

usage() {
    cat <<EOF
Usage : $0 [OPTIONS]

Sans option : ne fait rien si l'exécutable spirula existe, sinon compile.

Options :
  --update   Met à jour le dépôt et recompile en conservant les artefacts existants
  --clean    Supprime la compilation existante, puis met à jour le dépôt et recompile tout
  --keep-artifacts  Conserve les fichiers objets (.o) après compilation (défaut : supprimés)
  --help     Affiche cette aide

Variables :
  SPIRULA_JOBS       Nombre de jobs de compilation
  SPIRULA_REPO_DIR   Répertoire du dépôt Spirula
  SPIRULA_SAM3_MODEL Chemin du modèle SAM3
  SPIRULA_BUILD_GUI  ON pour compiler l'interface graphique (OFF par défaut)
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --clean)
            CLEAN=1
            ;;
        --update)
            UPDATE=1
            ;;
        --keep-artifacts)
            KEEP_ARTIFACTS=1
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            die "Argument inconnu : $1"
            ;;
    esac
    shift
done

# ===============================================================
# Informations système
# ===============================================================

log "Projet : ${PROJECT_ROOT}"
log "Dépôt Spirula : ${REPO_DIR}"
log "Log : ${LOG_FILE}"

if [[ -z "${CONDA_PREFIX:-}" ]]; then
    die "CONDA_PREFIX absent. Lancer ce script dans l'environnement gsplat."
fi

if [[ ! -d "${CONDA_PREFIX}" ]]; then
    die "Environnement Conda introuvable : ${CONDA_PREFIX}"
fi

log "Environnement Conda : ${CONDA_PREFIX}"

OS="$(uname -s)"

case "${OS}" in
    Linux)
        BUILD_DIR="build_vulkan"
        ;;
    Darwin)
        BUILD_DIR="build"
        ;;
    *)
        die "Système non supporté : ${OS}"
        ;;
esac

log "Système : ${OS}"
log "Répertoire de compilation : ${BUILD_DIR}"

if [[ "${CLEAN}" -eq 0 && "${UPDATE}" -eq 0 && -x "${REPO_DIR}/${BUILD_DIR}/spirula" ]]; then
    log "Exécutable Spirula déjà présent : ${REPO_DIR}/${BUILD_DIR}/spirula"
    log "Rien à faire. Utiliser --update (recompiler en gardant les artefacts) ou --clean (tout recompiler)."
    exit 0
fi

# ===============================================================
# Parallélisme
# ===============================================================

if [[ "${OS}" == "Linux" ]]; then
    CPU_COUNT="$(nproc)"
else
    CPU_COUNT="$(sysctl -n hw.ncpu)"
fi

JOBS="${SPIRULA_JOBS:-${CPU_COUNT}}"

[[ "${JOBS}" =~ ^[1-9][0-9]*$ ]] ||
    die "SPIRULA_JOBS doit être un entier positif."

export CMAKE_BUILD_PARALLEL_LEVEL="${JOBS}"

log "CPU disponibles : ${CPU_COUNT}"
log "Jobs de compilation : ${JOBS}"

# ===============================================================
# Recherche des headers
# ===============================================================

HEADER_DIRS=(
    "${CONDA_PREFIX}/include"
    /usr/include
)

find_header() {
    local relative_path="$1"
    local directory

    for directory in "${HEADER_DIRS[@]}"; do
        if [[ -r "${directory}/${relative_path}" ]]; then
            printf '%s\n' "${directory}/${relative_path}"
            return 0
        fi
    done

    return 1
}

check_header() {
    local relative_path="$1"
    local result

    if ! result="$(find_header "${relative_path}")"; then
        die "Header manquant : ${relative_path}"
    fi

    log "Header OK : ${result}"
}

# ===============================================================
# Recherche des bibliothèques
# ===============================================================

find_library() {
    local name="$1"
    local directory
    local candidate

    local directories=(
        "${CONDA_PREFIX}/lib"
        /usr/lib
        /usr/lib64
        /usr/lib/x86_64-linux-gnu
        /usr/lib/aarch64-linux-gnu
        /lib
        /lib64
        /lib/x86_64-linux-gnu
        /lib/aarch64-linux-gnu
    )

    for directory in "${directories[@]}"; do
        candidate="${directory}/${name}"

        if [[ -e "${candidate}" ]]; then
            printf '%s\n' "${candidate}"
            return 0
        fi
    done

    if command -v ldconfig >/dev/null 2>&1; then
        candidate="$(ldconfig -p 2>/dev/null |
            awk -v name="${name}" '$1 == name {print $NF; exit}')"

        if [[ -n "${candidate}" && -e "${candidate}" ]]; then
            printf '%s\n' "${candidate}"
            return 0
        fi
    fi

    return 1
}

check_library() {
    local name="$1"
    local result

    if ! result="$(find_library "${name}")"; then
        die "Bibliothèque manquante : ${name}"
    fi

    log "Bibliothèque OK : ${name} (${result})"
}

# ===============================================================
# Vérification des dépendances Linux
# ===============================================================

if [[ "${OS}" == "Linux" ]]; then

    log "Vérification des dépendances Linux"

    # -----------------------------------------------------------
    # Headers X11 / OpenGL / Vulkan
    # -----------------------------------------------------------

    REQUIRED_HEADERS=(
        vulkan/vulkan.h
        vulkan/vulkan_core.h
        vulkan/vk_platform.h
    )

    if [[ "${SPIRULA_BUILD_GUI}" == "ON" ]]; then
        REQUIRED_HEADERS+=(
            X11/X.h
            X11/Xlib.h
            X11/Xatom.h
            X11/Xresource.h
            X11/keysym.h
            X11/extensions/Xrandr.h
            X11/extensions/Xinerama.h
            X11/extensions/XInput2.h
            X11/Xcursor/Xcursor.h
            GL/gl.h
            GL/glx.h
        )
    fi

    for header in "${REQUIRED_HEADERS[@]}"; do
        check_header "${header}"
    done

    # -----------------------------------------------------------
    # Détermination du répertoire des headers Vulkan
    # -----------------------------------------------------------

    VULKAN_HEADER="$(find_header vulkan/vulkan.h)"
    VULKAN_INCLUDE_DIR="${VULKAN_HEADER%/vulkan/vulkan.h}"

    log "Vulkan_INCLUDE_DIR : ${VULKAN_INCLUDE_DIR}"

    # -----------------------------------------------------------
    # Bibliothèques
    # -----------------------------------------------------------

    REQUIRED_LIBRARIES=(
        libvulkan.so
    )

    if [[ "${SPIRULA_BUILD_GUI}" == "ON" ]]; then
        REQUIRED_LIBRARIES+=(
            libX11.so
            libXext.so
            libXrandr.so
            libXi.so
            libXcursor.so
            libXinerama.so
            libGL.so
            libGLX.so
            libOpenGL.so
        )
    fi

    for library in "${REQUIRED_LIBRARIES[@]}"; do
        check_library "${library}"
    done

    # -----------------------------------------------------------
    # Bibliothèque Vulkan pour CMake
    # -----------------------------------------------------------

    VULKAN_LIBRARY="$(find_library libvulkan.so)" ||
        die "Bibliothèque de développement libvulkan.so introuvable."

    log "Vulkan_LIBRARY : ${VULKAN_LIBRARY}"

    # -----------------------------------------------------------
    # pkg-config
    # -----------------------------------------------------------

    command -v pkg-config >/dev/null 2>&1 ||
        die "pkg-config introuvable."

    if [[ "${SPIRULA_BUILD_GUI}" == "ON" ]]; then

        REQUIRED_PC_PACKAGES=(
            x11
            xinerama
            xcursor
            xi
            xrandr
            gl
        )

        for package in "${REQUIRED_PC_PACKAGES[@]}"; do
            if pkg-config --exists "${package}"; then
                log "pkg-config OK : ${package} ($(pkg-config --modversion "${package}"))"
            else
                die "Package pkg-config manquant : ${package}"
            fi
        done

    fi

    # -----------------------------------------------------------
    # Vérification ICD
    # -----------------------------------------------------------

    ICD_FILES=(/usr/share/vulkan/icd.d/*.json)

    if [[ -f "${ICD_FILES[0]}" ]]; then
        log "ICD Vulkan détectés :"
        printf '  %s\n' "${ICD_FILES[@]}"
    else
        log "WARNING : aucun ICD Vulkan système détecté."
    fi

    # -----------------------------------------------------------
    # Vérification runtime
    # -----------------------------------------------------------

    if command -v vulkaninfo >/dev/null 2>&1; then
        if vulkaninfo --summary; then
            log "Runtime Vulkan accessible."
        else
            log "WARNING : vulkaninfo ne peut pas initialiser Vulkan."
        fi
    else
        log "WARNING : vulkaninfo indisponible."
    fi

    # -----------------------------------------------------------
    # Flags compilateur
    # -----------------------------------------------------------

    export CFLAGS="${CFLAGS:-} -I${CONDA_PREFIX}/include -I/usr/include"
    export CXXFLAGS="${CXXFLAGS:-} -I${CONDA_PREFIX}/include -I/usr/include"

    log "CFLAGS : ${CFLAGS}"
    log "CXXFLAGS : ${CXXFLAGS}"

    log "Vérification des dépendances Linux terminée."

fi

# ===============================================================
# Mise à jour du dépôt Spirula
# ===============================================================

# ===============================================================
# Correctifs locaux (install/spirula/patch/*.patch)
# ===============================================================

# Un dossier par version : patch/<SPIRULA_GIT_TAG> (ex. v2026.11.27, master) ; sinon patch/other_git_tag.
PATCH_ROOT="${SCRIPT_DIR}/patch"
if [[ -d "${PATCH_ROOT}/${SPIRULA_GIT_TAG}" ]]; then
    PATCH_DIR="${PATCH_ROOT}/${SPIRULA_GIT_TAG}"
else
    PATCH_DIR="${PATCH_ROOT}/other_git_tag"
fi
log "Correctifs : ${PATCH_DIR}"

ternary_patch_applied=0
patches_apply() {
    local p files changed optional_test
    for p in "${PATCH_DIR}"/*.patch; do
        [[ -e "${p}" ]] || continue
        local apply_options=()
        optional_test="src/data/tests/ternary_region_mask_test.cpp"
        if [[ "$(basename "${p}")" == "0004-ternary-train-masks.patch" &&
              ( -e "${REPO_DIR}/${optional_test}" || -L "${REPO_DIR}/${optional_test}" ) ]] &&
           ! git -C "${REPO_DIR}" ls-files --error-unmatch -- "${optional_test}" >/dev/null 2>&1; then
            apply_options=("--exclude=${optional_test}")
            log "[AVERTISSEMENT] Test ROI non suivi déjà présent, conservé sans modification et potentiellement obsolète : ${optional_test}"
        fi
        if git -C "${REPO_DIR}" apply ${apply_options[@]+"${apply_options[@]}"} --reverse --check "${p}" >/dev/null 2>&1; then
            log "Correctif déjà appliqué : $(basename "${p}")"
        elif git -C "${REPO_DIR}" apply ${apply_options[@]+"${apply_options[@]}"} --check "${p}" >/dev/null 2>&1; then
            log "Application du correctif : $(basename "${p}")"
            git -C "${REPO_DIR}" apply ${apply_options[@]+"${apply_options[@]}"} "${p}"
        else
            if [[ "$(basename "${p}")" == "0004-ternary-train-masks.patch" ]]; then
                log "[ERREUR] Correctif de masques ternaires non applicable : $(basename "${p}")"
                git -C "${REPO_DIR}" apply ${apply_options[@]+"${apply_options[@]}"} --check "${p}" || true
                die "Impossible de compiler Spirula sans le correctif de masques ternaires."
            fi
            files="$(git -C "${REPO_DIR}" apply --numstat "${p}" | awk '{print $3}')"
            changed=""
            if [[ -n "${REPO_HEAD_BEFORE_PULL}" ]]; then
                changed="$(git -C "${REPO_DIR}" diff --name-only "${REPO_HEAD_BEFORE_PULL}" HEAD)"
            fi
            if [[ -n "$(comm -12 <(sort -u <<<"${files}") <(sort -u <<<"${changed}"))" ]]; then
                die "Correctif non applicable, fichiers modifiés par la mise à jour : $(basename "${p}")"
            fi
            log "[AVERTISSEMENT] Correctif ignoré (fichiers non modifiés par la mise à jour) : $(basename "${p}")"
        fi
        if [[ "$(basename "${p}")" == "0004-ternary-train-masks.patch" ]]; then
            ternary_patch_applied=1
        fi
    done
}


REPO_HEAD_BEFORE_PULL=""

# Positionne le dépôt sur SPIRULA_GIT_TAG : une branche suit son origine, un tag ou un commit se détache.
checkout_spirula_version() {
    git -C "${REPO_DIR}" fetch --tags --prune origin
    if git -C "${REPO_DIR}" rev-parse --verify -q "refs/remotes/origin/${SPIRULA_GIT_TAG}" >/dev/null; then
        log "Version Spirula (branche) : ${SPIRULA_GIT_TAG}"
        git -C "${REPO_DIR}" checkout -q -B "${SPIRULA_GIT_TAG}" "origin/${SPIRULA_GIT_TAG}"
    else
        git -C "${REPO_DIR}" rev-parse --verify -q "refs/tags/${SPIRULA_GIT_TAG}" >/dev/null ||
            die "Version Spirula introuvable : ${SPIRULA_GIT_TAG} (ni branche ni tag)."
        log "Version Spirula (tag) : ${SPIRULA_GIT_TAG}"
        git -C "${REPO_DIR}" checkout -q --detach "refs/tags/${SPIRULA_GIT_TAG}"
    fi
}

if [[ -d "${REPO_DIR}/.git" ]]; then

    log "Mise à jour du dépôt Spirula"

    # Modifications locales suivies (hors dossier de build) : remises à zéro, sans sauvegarde.
    local_changes="$(git -C "${REPO_DIR}" status --porcelain --untracked-files=no -- . ":(exclude)${BUILD_DIR}")"
    if [[ -n "${local_changes}" ]]; then
        log "Modifications locales écartées (reset --hard) : $(tr '\n' ' ' <<<"${local_changes}")"
        git -C "${REPO_DIR}" reset --hard -q
    else
        log "Branche propre : aucune modification locale"
    fi

    leftovers="$(git -C "${REPO_DIR}" status --porcelain --untracked-files=no -- . ":(exclude)${BUILD_DIR}")"
    [[ -z "${leftovers}" ]] ||
        die "Modifications suivies encore présentes dans ${REPO_DIR} (avant checkout) : $(tr '\n' ' ' <<<"${leftovers}")"
    REPO_HEAD_BEFORE_PULL="$(git -C "${REPO_DIR}" rev-parse HEAD)"
    checkout_spirula_version

else

    if [[ -e "${REPO_DIR}" ]]; then
        die "Le chemin existe mais n'est pas un dépôt Git : ${REPO_DIR}"
    fi

    log "Clonage de Spirula"

    git clone "${SPIRULA_URL}" "${REPO_DIR}"
    checkout_spirula_version

fi

# ===============================================================
# Sous-modules
# ===============================================================

log "Mise à jour des sous-modules"

git -C "${REPO_DIR}" submodule sync --recursive
git -C "${REPO_DIR}" submodule update --init --recursive

patches_apply

build_target_patch_applied=0
for p in "${PATCH_ROOT}"/build-target/*.patch; do
    if git -C "${REPO_DIR}" apply --reverse --check "${p}" >/dev/null 2>&1; then
        log "Correctif de compilation ciblée déjà appliqué : $(basename "${p}")"
        build_target_patch_applied=1
        break
    elif git -C "${REPO_DIR}" apply --check "${p}" >/dev/null 2>&1; then
        log "Compilation limitée à la cible spirula : $(basename "${p}")"
        git -C "${REPO_DIR}" apply "${p}"
        build_target_patch_applied=1
        break
    fi
done
[[ "${build_target_patch_applied}" -eq 1 ]] ||
    die "Version du script de compilation Spirula non prise en charge : impossible de limiter la compilation à la cible spirula."

# ===============================================================
# Vérification du script de compilation
# ===============================================================

BUILD_SCRIPT="${REPO_DIR}/build_develop.bash"

[[ -f "${BUILD_SCRIPT}" ]] ||
    die "Script de compilation introuvable : ${BUILD_SCRIPT}"

# ===============================================================
# Préparation de la compilation
# ===============================================================

BUILD_PATH="${REPO_DIR}/${BUILD_DIR}"
SPIRULA_BIN="${BUILD_PATH}/spirula"

BUILD_CMD=(
    bash build_develop.bash
    -DSS_BACKEND=vulkan
    -DSS_BUILD_SAM=ON
    "-DSS_BUILD_GUI=${SPIRULA_BUILD_GUI}"
    -DSS_BUILD_BACKEND_TESTS=OFF
    -DCMAKE_BUILD_TYPE=Release
)

if [[ "${OS}" == "Linux" ]]; then
    BUILD_CMD+=(
        "-DVulkan_INCLUDE_DIR:PATH=${VULKAN_INCLUDE_DIR}"
        "-DVulkan_LIBRARY:FILEPATH=${VULKAN_LIBRARY}"
    )
fi

print_build_command() {
    echo "  cd $(printf '%q' "${REPO_DIR}") && \\"
    printf '  %q' "${BUILD_CMD[@]}"
    echo
}

if [[ "${CLEAN}" -eq 1 && -d "${BUILD_PATH}" ]]; then
    log "Suppression du répertoire de compilation : ${BUILD_PATH}"
    rm -rf "${BUILD_PATH}"
fi

if [[ "${CLEAN}" -eq 1 ]]; then
    log "Compilation complète (--clean)."
elif [[ "${UPDATE}" -eq 1 ]]; then
    log "Recompilation avec conservation des artefacts (--update)."
else
    log "Compilation (exécutable absent)."
fi

# ===============================================================
# Vérification Vulkan avant CMake
# ===============================================================

if [[ "${OS}" == "Linux" ]]; then

    log "Contrôle final des ressources Vulkan"

    [[ -r "${VULKAN_INCLUDE_DIR}/vulkan/vulkan.h" ]] ||
        die "Header Vulkan inaccessible : ${VULKAN_INCLUDE_DIR}/vulkan/vulkan.h"

    [[ -r "${VULKAN_INCLUDE_DIR}/vulkan/vulkan_core.h" ]] ||
        die "Header vulkan_core.h inaccessible."

    [[ -e "${VULKAN_LIBRARY}" ]] ||
        die "Bibliothèque Vulkan inaccessible : ${VULKAN_LIBRARY}"

    log "Headers Vulkan : OK"
    log "Bibliothèque Vulkan : OK"

fi

# ===============================================================
# Compilation de Spirula
# ===============================================================

log "Compilation de Spirula"

cd "${REPO_DIR}"

log "Commande de compilation :"
print_build_command

log "Parallélisme CMake : ${CMAKE_BUILD_PARALLEL_LEVEL}"

"${BUILD_CMD[@]}"

# Après compilation réussie seulement (errexit) : fichiers objets intermédiaires, recréés au prochain --update.
if [[ "${KEEP_ARTIFACTS}" -eq 0 ]]; then
    before="$(du -sk "${BUILD_PATH}" | awk '{print $1}')"
    find "${BUILD_PATH}/CMakeFiles" -type f -name '*.o' -delete 2>/dev/null || true
    after="$(du -sk "${BUILD_PATH}" | awk '{print $1}')"
    log "Artefacts de compilation supprimés : $(( (before - after) / 1024 )) Mo (binaire et bibliothèques conservés)."
fi

# ===============================================================
# Vérification de l'exécutable
# ===============================================================

if [[ ! -x "${SPIRULA_BIN}" ]]; then
    die "Exécutable Spirula introuvable ou non exécutable : ${SPIRULA_BIN}"
fi

log "Exécutable Spirula : ${SPIRULA_BIN}"

"${SPIRULA_BIN}" --version

if [[ "${ternary_patch_applied}" -eq 1 ]]; then
    if ! train_help="$("${SPIRULA_BIN}" train --help-all 2>&1)"; then
        printf '%s\n' "${train_help}" >&2
        die "Impossible de vérifier les options d'entraînement Spirula."
    fi
    [[ "${train_help}" == *"--mask-encoding"* ]] ||
        die "Le binaire compilé ne contient pas --mask-encoding malgré le correctif appliqué."
fi

# ===============================================================
# Vérification et téléchargement du modèle SAM3
# ===============================================================

log "Vérification du modèle SAM3"

MODEL_DIR="$(dirname "${SAM3_MODEL_PATH}")"
mkdir -p "${MODEL_DIR}"

if [[ -s "${SAM3_MODEL_PATH}" ]]; then

    log "Modèle SAM3 déjà présent : ${SAM3_MODEL_PATH}"

else

    log "Téléchargement du modèle SAM3"

    if command -v curl >/dev/null 2>&1; then

        curl -fL \
            --retry 3 \
            --retry-delay 2 \
            "${SAM3_MODEL_URL}" \
            -o "${SAM3_MODEL_PATH}"

    elif command -v wget >/dev/null 2>&1; then

        wget \
            --tries=3 \
            "${SAM3_MODEL_URL}" \
            -O "${SAM3_MODEL_PATH}"

    else
        die "curl ou wget est nécessaire pour télécharger le modèle SAM3."
    fi

fi

[[ -s "${SAM3_MODEL_PATH}" ]] ||
    die "Modèle SAM3 absent ou vide : ${SAM3_MODEL_PATH}"

log "Modèle SAM3 OK : ${SAM3_MODEL_PATH}"
log "Taille : $(du -h "${SAM3_MODEL_PATH}" | awk '{print $1}')"

# ===============================================================
# Variables d'environnement
# ===============================================================

log "Configuration des variables d'environnement"

cat <<EOF

===============================================================
Installation Spirula terminée
===============================================================

SPIRULA_ROOT="${REPO_DIR}"
SPIRULA_BUILD="${BUILD_PATH}"
SPIRULA_BIN="${SPIRULA_BIN}"
SPIRULA_SAM3_MODEL="${SAM3_MODEL_PATH}"

CMAKE_BUILD_PARALLEL_LEVEL="${CMAKE_BUILD_PARALLEL_LEVEL}"

Pour utiliser ces chemins dans ton environnement :

export SPIRULA_ROOT="${REPO_DIR}"
export SPIRULA_BUILD="${BUILD_PATH}"
export SPIRULA_BIN="${SPIRULA_BIN}"
export SPIRULA_SAM3_MODEL="${SAM3_MODEL_PATH}"

===============================================================

EOF

log "Installation terminée avec succès."
log "Log complet : ${LOG_FILE}"
