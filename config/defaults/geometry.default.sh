#!/usr/bin/env bash
# Cartes de profondeur et de normales pour la supervision Spirula (tools/training/backends/train_block_spirula.sh).

# true : génère depths/ et normals/ par spirula geometry avant l'entraînement ; false : utilise seulement les cartes présentes.
TRAIN_SP_GEOMETRY="false"
# moge2 (défaut Spirula, rapide), metric3d ou marigold (détail plus fin, installation lourde).
TRAIN_SP_GEOMETRY_MODEL="moge2"
# Poids de la perte de profondeur ; vide ou 0 : désactivée (la profondeur n'est générée que si > 0).
TRAIN_SP_DEPTH_SUPERVISION_WEIGHT=""
# Poids de la perte de normales ; vide : défaut Spirula ; 0 : désactivée.
TRAIN_SP_NORMAL_SUPERVISION_WEIGHT=""
