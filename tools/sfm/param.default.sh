#!/usr/bin/env bash
# Configuration Bash de confiance ; chemins absolus. Seuls les réglages qui diffèrent
# des défauts (config/defaults/*.default.sh) sont listés ici.
SFM_IMAGES_DIR="/chemin/images"
OUTPUT_DIR="/chemin/dataset-colmap"
SPIRULA_BIN="/chemin/spirula"
# SFM_COLMAP_* : SFM_METHOD=colmap uniquement (défauts : config/defaults/sfm.default.sh)
SFM_COLMAP_USE_GPU="false"
SFM_MAX_IMAGE_SIZE="2048"
SFM_ALIKED_MAX_FEATURES="4096"
# Pour activer les masques SfM Spirula/COLMAP direct, voir l'exemple orchestrator.
# Logs Spirula : 1 masque les temps SAM et les messages [pcs], conserve
# avertissements/erreurs et la progression du pipeline. 0 = silencieux,
# 2 = informations et temps (defaut Spirula), 3 = detaille.
# S'applique aux processus Spirula, pas seulement aux masques.
export SS_NN_LOG=1
