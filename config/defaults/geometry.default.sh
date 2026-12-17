#!/usr/bin/env bash
# Cartes de profondeur et de normales pour la supervision Spirula (tools/training/backends/train_block_spirula.sh).

# true : génère depths/ et normals/ par spirula geometry avant l'entraînement ; false : utilise seulement les cartes présentes.
TRAIN_SP_GEOMETRY="false"
# Actif uniquement si TRAIN_SP_GEOMETRY=true. Identifiant Spirula passé à `spirula geometry --model` (sans chemin) : moge2-vits|moge2-vitb|moge2-vitl,
# metric3d-vit-small|metric3d-vit-large, ou marigold-v2 (installer avec install/spirula/install_marigold.sh).
# moge2-vitb : défaut, rapide (~0,4 s par image).
# Les versions récentes de Spirula exigent d'enregistrer le fichier de poids une fois, avec le même compte et le même HOME que les jobs :
#   "$SPIRULA_BIN" weights set <modèle> <fichier>   (vérification : "$SPIRULA_BIN" weights list)
TRAIN_SP_GEOMETRY_MODEL="moge2-vitb"
# Poids de la perte de profondeur ; vide ou 0 : désactivée (la profondeur n'est générée que si > 0).
TRAIN_SP_DEPTH_SUPERVISION_WEIGHT=""
# Poids de la perte de normales ; vide : défaut Spirula ; 0 : désactivée.
TRAIN_SP_NORMAL_SUPERVISION_WEIGHT=""
