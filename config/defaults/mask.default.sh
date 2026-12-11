#!/usr/bin/env bash
# Défauts des masques SfM et d'entraînement (SAM Spirula ou segmentation locale).
# Mêmes variables que tools/panoramax.

# on|off pour chaque étape. Politiques identiques : un seul calcul réutilisé.
SFM_MASKS="off"
TRAIN_MASKS="off"
# Masque commun optionnel : 0 = masqué, toute valeur non nulle = gardé.
# Appliqué au SfM et à l'entraînement, même sans segmentation.
IMAGE_MASK=""
# Actif uniquement si TRAIN_MASKS=on. Dossiers optionnels de masques PNG déjà calculés. Chemin vide = génération
# normale ; renseigner un dossier complet pour le réutiliser sans modèle/GPU.
TRAIN_MASKS_DIR=""
TRAIN_MASKS_BACKEND="spirula" # spirula|segmentation ; défaut local : spirula. Actif uniquement si TRAIN_MASKS=on.
# Actif uniquement si TRAIN_MASKS=on. Chemin du modèle SAM Spirula (.ggml).
TRAIN_MASKS_SPIRULA_MODEL=""
# Actif uniquement si TRAIN_MASKS=on. Prompts SAM en anglais, deux groupes :
# IGNORE : pixels exclus de la perte (ex. person,car). EMPTY : appris comme espace vide (ex. sky,clouds).
# Un label ne peut pas être dans les deux groupes. Spirula : masques ternaires (1 garder, 0 vide, 2 ignorer).
TRAIN_MASKS_IGNORE_LABELS=""
TRAIN_MASKS_EMPTY_LABELS="sky"
# Actif uniquement avec Spirula (masques ternaires). Vide : désactivé. 0 ou 255 : les pixels de bord de chaque image
# ayant cette valeur de gris sont exclus de la perte (ignore), comme IMAGE_MASK.
SFM_MASKS_EDGE_VALUE=""
TRAIN_MASKS_EDGE_VALUE=""
TRAIN_MASKS_CONFIDENCE="0.5"     # [0,1]. Actif uniquement si TRAIN_MASKS=on.
TRAIN_MASKS_DILATE="0.002"      # auto ou [0,0.1[, fraction de la diagonale. Actif uniquement si TRAIN_MASKS=on.
# Actif uniquement si TRAIN_MASKS=on. 1.0 permet les vues vers le haut presque entièrement masquées.
# En dessous, un masque dépassant cette fraction est désactivé pour cette image.
TRAIN_MASKS_MAX_FRACTION="0.8"
# Actif uniquement si TRAIN_MASKS=on. Backend segmentation : modèle local Transformers et interpréteur associé.
TRAIN_MASKS_MODEL=""
TRAIN_MASKS_PYTHON="python3" # Backend segmentation : interpréteur associé. Actif uniquement si TRAIN_MASKS=on.
# Actif uniquement si TRAIN_MASKS=on. auto | cuda | cuda:N | mps | cpu (backend segmentation).
TRAIN_MASKS_DEVICE="auto"
# Actif uniquement si SFM_MASKS=on. Vide : hériter du TRAIN_MASKS_* correspondant, comme dans Panoramax.
# SFM_MASKS_DILATE a son propre défaut 0.002.
SFM_MASKS_BACKEND=""   # vide : hérite de TRAIN_MASKS_BACKEND ; spirula|segmentation. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_DIR=""  # Dossier optionnel de masques PNG SfM déjà calculés. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_SPIRULA_MODEL=""  # Chemin du modèle SAM Spirula (.ggml) pour le SfM. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_LABELS=""    # vide : union de TRAIN_MASKS_IGNORE_LABELS et TRAIN_MASKS_EMPTY_LABELS. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_CONFIDENCE=""  # [0,1] ; vide : hérite de TRAIN_MASKS_CONFIDENCE. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_DILATE="0.002"  # auto ou [0,0.1[, fraction de la diagonale. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_MAX_FRACTION=""  # [0,1] ; vide : hérite de TRAIN_MASKS_MAX_FRACTION. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_MODEL=""  # Backend segmentation SfM : modèle local Transformers. Actif uniquement si SFM_MASKS=on.
SFM_MASKS_PYTHON=""  # Backend segmentation SfM : interpréteur associé. Actif uniquement si SFM_MASKS=on.
# Actif uniquement si SFM_MASKS=on. auto | cuda | cuda:N | mps | cpu ; vide : hérite de TRAIN_MASKS_DEVICE.
SFM_MASKS_DEVICE=""
