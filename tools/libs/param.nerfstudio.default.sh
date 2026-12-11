#!/usr/bin/env bash
# Exemple de configuration Nerfstudio : les défauts sont chargés automatiquement
# (config/defaults/*.default.sh puis tools/libs/config.default.sh) avant ce fichier.

SFM_IMAGES_DIR="/chemin/images"
OUTPUT_DIR="/chemin/resultats-nerfstudio"
PYTHON_BIN="/chemin/conda/envs/nerfstudio/bin/python"
SPIRULA_BIN="/chemin/spirula"
COLMAP_METHOD="spirula" # ou colmap pour COLMAP/SIFT direct avec masques
TRAIN_BACKEND="nerfstudio"

# Les options d'entrainement TRAIN_SP_* de la configuration source ne
# s'appliquent pas a Nerfstudio ; les vider pour rendre ce choix explicite.
TRAIN_SP_PRESET=""
TRAIN_SP_QUALITY=""
TRAIN_SP_CAP_MAX=""
TRAIN_SP_GROWTH_FACTOR=""
TRAIN_SP_REFINE_STOP_NUM_ITER=""
TRAIN_SP_FLOATER_SUPPRESSION=""
TRAIN_SP_DISTRACTION_ROBUSTNESS=""
TRAIN_SP_USE_PPISP=""
TRAIN_SP_PPISP_PARAM_TYPE=""
TRAIN_SP_PPISP_EXPOSURE_FROM_EXIF=""
TRAIN_SP_USE_BILATERAL_GRID=""
TRAIN_SP_BILAGRID_TYPE=""

# Le tool masks genere les PNG charges par Nerfstudio.
SFM_MASKS="on"
TRAIN_MASKS="on"
TRAIN_MASKS_BACKEND="segmentation"
SFM_MASKS_BACKEND="segmentation"
TRAIN_MASKS_PYTHON="/chemin/segmentation-masks/venv/bin/python"
TRAIN_MASKS_MODEL="/chemin/segmentation-masks/models/facebook--mask2former-swin-large-mapillary-vistas-semantic"
# Alternative SegFormer :
# TRAIN_MASKS_MODEL="/chemin/segmentation-masks/models/nvidia--segformer-b5-finetuned-ade-640-640"
TRAIN_MASKS_IGNORE_LABELS="sky" # Nerfstudio : binaire, tous les labels sont exclus (pas de classe cloud dans ces deux modeles)
TRAIN_MASKS_EMPTY_LABELS=""
TRAIN_MASKS_DEVICE="auto"
TRAIN_MASKS_CONFIDENCE="0.5"

TRAIN_NS_TRAIN_BIN="/chemin/conda/envs/nerfstudio/bin/ns-train"
TRAIN_NS_EXPORT_BIN="/chemin/conda/envs/nerfstudio/bin/ns-export"
TRAIN_NS_DOWNSCALE_FACTOR="1"
TRAIN_NUM_ITER="30000"
EXPORT_SPLAT_NAME="scene-nerfstudio.splat"
