#!/usr/bin/env bash
# Défauts de la phase SfM (reconstruction globale des poses et du nuage épars).

# Producteur du modèle : spirula | colmap | nerfstudio | hloc.
# Le mode nerfstudio appelle ns-process-data (COLMAP/SIFT) et exige NVIDIA/CUDA.
# hloc : SfM complet via Hierarchical-Localization + pycolmap (voir HLOC_*).
SFM_METHOD="spirula"

# ============================================================================
# Réutilisation d'un modèle COLMAP existant (saute tout le SfM)
# ============================================================================
# Vide (défaut) : le SfM est calculé normalement.
# Renseigné : dossier d'un modèle COLMAP déjà calculé (chemin absolu), contenant directement
# cameras.bin, images.bin et points3D.bin (gauge.txt facultatif). Typiquement le dossier
# <splats>/colmap/<nom du splat>/ écrit à la fin d'un run précédent (même après
# PIPELINE_CLEANUP_ON_SUCCESS=true).
#
# ATTENTION : quand SFM_COLMAP_DIR est renseigné, le pipeline SAUTE ces étapes :
#   - production COLMAP/SfM (SFM_METHOD et tous les SFM_SP_*, SFM_COLMAP_*, HLOC_* sont sans effet),
#   - masques SfM (SFM_MASKS et SFM_MASKS_* sont ignorés),
#   - sélection des modèles partiels et densification MVS (SFM_MVS_DENSIFY=true est refusé),
#   - géoréférencement SI le modèle contient un gauge.txt métrique (repère déjà géoréférencé).
# Il exécute ensuite normalement : sélection des images, masques d'entraînement (si TRAIN_MASKS,
# MASKS_IMAGE ou TRAIN_MASKS_EDGE_VALUE le demandent), géoréférencement (seulement si le modèle n'a pas de
# gauge.txt métrique et si GEOREF_* est configuré), filtrage de densité, découpage en blocs (SPLIT_*),
# entraînement, fusion et export.
#
# Contrôles avant tout calcul : les trois fichiers .bin sont valides, et chaque image du modèle existe dans
# SFM_IMAGES_DIR (mêmes noms relatifs que lors du calcul d'origine). Le contenu de SFM_COLMAP_DIR est mémorisé
# dans OUTPUT_DIR : le changer exige un nouvel OUTPUT_DIR.
# Refusé en mode --grid, pour Panoramax et pour les vidéos. Pour un dossier multi-blocs (block_NNN),
# indiquer un bloc précis.
SFM_COLMAP_DIR=""

# --- SFM_METHOD=hloc uniquement ---
# Extraction de points : superpoint_aachen | superpoint_max | superpoint_inloc | r2d2 |
# d2net-ss | sift | sosnet | disk | dir | netvlad | openibl | cosplace (globaux, non utilisables ici).
HLOC_FEATURES="superpoint_max"
# superpoint+lightglue | disk+lightglue | superglue | superglue-fast | NN-superpoint | NN-ratio | NN-mutual | adalam
HLOC_MATCHER="superpoint+lightglue"
# retrieval : paires des N voisins les plus proches (HLOC_RETRIEVAL) ; exhaustive : toutes les paires (coûteux).
HLOC_PAIRS="retrieval"
HLOC_RETRIEVAL="netvlad"    # descripteur global pour retrieval : netvlad | openibl | cosplace
HLOC_NUM_NEIGHBORS=10       # entier > 0, paires par image en mode retrieval
# Valeurs : OPENCV | SIMPLE_RADIAL | RADIAL | PINHOLE | SIMPLE_PINHOLE | FULL_OPENCV | EQUIRECTANGULAR (majuscules).
# EQUIRECTANGULAR projette les panoramas 2:1 en six vues pinhole de 110 degrés.
HLOC_CAMERA_MODEL="OPENCV"
# Les vues servent aussi à l'entraînement, avec focale pinhole fixée.
SFM_EQUIRECTANGULAR_VIEW_SIZE="1024"

# --- SFM_METHOD=colmap uniquement ---
# Actif uniquement si SFM_METHOD=colmap. Exécutable COLMAP (chemin absolu ou nom dans le PATH).
SFM_COLMAP_BIN="colmap"
# true | false : GPU pour l'extraction et le matching COLMAP (exige un build CUDA).
SFM_COLMAP_USE_GPU="true"
# --- Matching COLMAP direct / ns-process-data ---
# Stratégie d'appariement COLMAP / ns-process-data. exhaustive : toutes les paires ; sequential : images voisines (vidéo).
SFM_COLMAP_MATCHING="exhaustive"
# --- SFM_METHOD=nerfstudio uniquement ---
# Actif uniquement si SFM_METHOD=nerfstudio. Commande ns-process-data (chemin absolu ou nom dans le PATH).
SFM_NS_PROCESS_DATA_BIN="ns-process-data"

# ============================================================================
# 2. Reconstruction SfM globale
# ============================================================================
# Ces paramètres communs sont utilisés par les producteurs compatibles
# (Spirula ou COLMAP direct). Les options spécifiques sont dans les groupes
# SFM_SP_*, SFM_COLMAP_* et SFM_NS_*.
SFM_MAX_IMAGE_SIZE="4096"
# Valeurs nerfstudio : opencv | pinhole | simple_pinhole | opencv_fisheye (underscores).
# Valeurs Spirula : opencv | pinhole | simple-pinhole | radial | full-opencv | opencv-fisheye | thin-prism-fisheye | equirectangular (tirets ; 360°).
SFM_CAMERA_MODEL="opencv"
# Spirula : focale initiale en pixels (nombre > 0). Vide = estimée par Spirula.
# Sans effet avec equirectangular ; renseignée par panoramax_to_3dgs.sh depuis le champ de vue STAC.
SFM_SP_FOCAL=""
# Nombre maximal de points extraits par image (entier > 0), ALIKED.
SFM_ALIKED_MAX_FEATURES="8192"
# Seuils géométriques partagés avec COLMAP direct ; le SfM Nerfstudio garde
# ses propres seuils. Plus strict = moins de parasites, mais couverture réduite.
SFM_MAX_ERROR="2"         # [0.1,100], pixels d'extraction : vérification + mapping
SFM_MIN_INLIERS="30"      # entier [4,1000000] par paire, pas par point 3D
SFM_MIN_TRI_ANGLE="6"     # ]0,90] degrés ; augmente = moins de faible parallaxe

# --- SFM_METHOD=spirula uniquement ---
# Extracteur de points : sift | aliked-n16rot | aliked-n32 | loma-b128 | loma-b.
SFM_SP_FEATURES="aliked-n16rot"
# Appariement : bruteforce | lightglue | loma-b128 | loma-b | loma-r | loma-l | loma-g.
SFM_SP_MATCHER="bruteforce"
# prefilter|auto|exhaustive|sequential ; exhaustive est coûteux.
# sequential : noms triés dans l'ordre de la vidéo, SFM_CAMERA_SPLIT=false.
SFM_SP_PAIRS="prefilter"
# prefilter : voisins retenus par image (plus petit = appariement plus court).
SFM_SP_PREFILTER_NEIGHBORS="16"
# low|medium|high|extreme : préréglage Spirula ; high plafonne les points max à 8192
# et écrase SFM_ALIKED_MAX_FEATURES. Utiliser extreme pour aller au-delà.
SFM_SP_QUALITY="high"
# Valeurs : true | false. Garde les images de la taille la plus fréquente, les lie dans images/ et déduit la focale des métadonnées Panoramax. Spirula uniquement.
SFM_PREPARE_IMAGES="false"
# video|individual|panoramax : préréglage Spirula. individual : photos géolocalisées indépendantes ; panoramax : individual + préparation des images équirectangulaires.
SFM_SP_PRESET="individual"
# Fonction de perte robuste du bundle adjustment Spirula : huber, cauchy ou trivial (aucune robustesse).
SFM_SP_BA_LOSS="huber"
SFM_SP_BA_LOSS_PARAM="2"     # ]0,1000], pixels d'extraction : Huber delta / Cauchy c
# Spirula uniquement : exposition pour l'analyse SfM, pas la correction d'entraînement.
# Vide = option omise ; sinon auto ou correction en stops (ex. 2 ou -1).
SFM_SP_IMAGE_EXPOSURE=""
# Valeurs : true | false.
# EXPÉRIMENTAL : ajoute au sparse filtré des points posés sur un sol lisse et conservateur (enveloppe des points
# bas, sans extrapolation hors de leur enveloppe convexe), avec leurs observations dans les images qui les voient.
# Appliqué avant découpage. Voir tools/sfm/experimental/enrich_ground.py.
SFM_GROUND_ENRICH="false"
# Actif uniquement si SFM_GROUND_ENRICH=true. Densité de points synthétiques (par m²) dans les zones sans points au-dessus du sol.
SFM_GROUND_DENSITY="4"
# Actif uniquement si SFM_GROUND_ENRICH=true. Modèle de surface : poly2 (polynôme de degré 2, plan si peu d'échantillons) ; gaussian (moyenne à noyau).
SFM_GROUND_SURFACE_MODEL="poly2"
# Actif uniquement si SFM_GROUND_ENRICH=true. Dépassement toléré (m) des points posés au-delà de [Zmin, Zmax] des échantillons.
SFM_GROUND_OVERSHOOT_TOLERANCE_M="0.02"
# Actif uniquement si SFM_GROUND_ENRICH=true. Distance planimétrique max (m) d'un point synthétique à un centre de caméra posée.
SFM_GROUND_MAX_CAMERA_DISTANCE_M="4"
# Nouveau OUTPUT_DIR nécessaire pour recalculer avec d'autres seuils.
# folder : intrinsèques partagés par sous-dossier ; single : une caméra ;
# image : intrinsèques indépendants par image.
SFM_CAMERA_MODE="folder"
# true : si Spirula produit plusieurs modèles d'au moins SFM_CAMERA_SPLIT_MIN_IMAGES
# images (ex. vidéo avec changement d'objectif), relance le SfM avec une caméra
# par modèle dans OUTPUT_DIR/sfm_cameras ; ancien SfM dans sfm/sparse-before-camera-split.
# Avec PIPELINE_RESUME=true, les sorties dérivées de l'ancien SfM sont archivées
# dans camera-split-backups/. Spirula uniquement, pas avec SFM_CAMERA_MODE=image.
SFM_CAMERA_SPLIT="false"
# Actif uniquement si SFM_CAMERA_SPLIT=true. Entier > 0 : taille minimale d'un modèle caméra pour déclencher le découpage.
SFM_CAMERA_SPLIT_MIN_IMAGES=50
# Modèles Spirula multiples (sparse/N), code 3 accepté si sparse/0 est valide.
# Un modèle est représentatif s'il a >= SFM_PARTIAL_MIN_IMAGES images ET
# >= SFM_PARTIAL_MIN_FRACTION du total ; un bloc et un géoréférencement par modèle.
# Exige un mode de géoréférencement (GPX, positions ou EXIF) ; sinon modèle unique.
SFM_PARTIAL_MIN_FRACTION=0.05
# Nombre minimal d'images pour qu'un modèle partiel soit retenu comme représentatif (entier >= 1).
SFM_PARTIAL_MIN_IMAGES=10
# SFM_CAMERA_MODEL non défini : détection automatique (360° -> equirectangular, sinon opencv).
# Le définir explicitement force le modèle.
# Valeurs : true | false.
# Filtre expérimental des points isolés/lointains avant découpage (CPU).
# Sorties COLMAP binaires sparse_clean et sparse_rejected ; original intact.
# Activer avant préparation ; changer après découpage exige un nouveau workspace.
SFM_FILTER_DENSITY="${SFM_FILTER_DENSITY:-false}"
# Actif uniquement si SFM_FILTER_DENSITY=true. Seuils du filtre : augmenter far-support-rate ou baisser vote-fraction = plus strict.
SFM_DENSITY_VOTE_FRACTION="${SFM_DENSITY_VOTE_FRACTION:-0.75}"   # ]0,1[
SFM_DENSITY_FAR_SUPPORT_RATE="${SFM_DENSITY_FAR_SUPPORT_RATE:-0.25}"  # ]0,1]. Actif uniquement si SFM_FILTER_DENSITY=true.
SFM_DENSITY_Z_LOW_QUANTILE="${SFM_DENSITY_Z_LOW_QUANTILE:-0.0005}"    # ]0,1[ : rejet des points sous ce quantile Z.
SFM_DENSITY_Z_HIGH_QUANTILE="${SFM_DENSITY_Z_HIGH_QUANTILE:-0.9995}"  # ]0,1[ : rejet des points au-dessus de ce quantile Z (> bas).
SFM_DENSITY_PLANAR_QUANTILE="${SFM_DENSITY_PLANAR_QUANTILE:-0.995}"   # ]0,1] : rejet de la distance planimétrique au-delà de ce quantile.
SFM_DENSITY_MIN_VIEWS="${SFM_DENSITY_MIN_VIEWS:-2}"                   # entier >= 1 : vues évaluables requises pour voter.
# Densification MVS (étape optionnelle après le SfM, avant le géoréférencement), COLMAP (patch_match_stereo + stereo_fusion).
# Nécessite un COLMAP compilé avec CUDA (usage prévu : Slurm). Les points denses
# remplacent le sparse en entrée du 3DGS ; incompatible avec SFM_CAMERA_MODEL=equirectangular.
SFM_MVS_DENSIFY="${SFM_MVS_DENSIFY:-false}"
# Actif uniquement si SFM_MVS_DENSIFY=true. Entier > 0 : plus grand côté (px) des images passées à la densification MVS.
SFM_MVS_MAX_IMAGE_SIZE="${SFM_MVS_MAX_IMAGE_SIZE:-2000}"
# Actif uniquement si SFM_MVS_DENSIFY=true. Entier >= 0 : index du GPU CUDA utilisé par MVS (0 = premier GPU).
SFM_MVS_GPU_INDEX="${SFM_MVS_GPU_INDEX:-0}"
# Photos individuelles, sans séquence.
# Sans GPX, les GPS EXIF de plusieurs images géoréférencent automatiquement le SfM.
# Un GPX configuré ci-dessous reste prioritaire sur les coordonnées EXIF.

