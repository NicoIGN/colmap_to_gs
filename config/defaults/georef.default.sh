#!/usr/bin/env bash
# Défauts du géoréférencement (phase georef) : positions métriques Spirula, GPX, CRS et recalage par positions.

# Spirula uniquement : fichier texte « nom_image X Y Z » (X, Y, Z en mètres, 4 champs par ligne),
# une ligne par image. Le nom doit correspondre à celui du modèle SfM (avec ou sans extension).
# Remplace le GPS EXIF ; incompatible avec SFM_SP_PAIR_MAX_DISTANCE en mode gauge. Vide = désactivé.
# Format décrit dans tools/sfm/README.md ; produit par tools/sfm/spirula/gps_to_metric_positions.py.
SFM_SP_POSITIONS=""
# Mode d'usage de SFM_SP_POSITIONS : prior (défaut) écrit un sidecar XMP GPS par image
# (a priori GPS dans l'ajustement, patch install/spirula/patch/v2026.11.27/0002) ; gauge passe --metric-positions
# (repère de sortie seul). Le géoréférencement reçoit le fichier dans les deux cas.
SFM_SP_POSITIONS_MODE="prior"
# Mode GPS de Spirula avec SFM_SP_POSITIONS_MODE=prior : horizontal (niveau, échelle) ou full (altitude).
SFM_SP_POSITIONS_GPS="full"
# Valeurs : true | false. Avec BBOX, conserve les images sans position GPS connue
# (EXIF ou SFM_SP_POSITIONS) au lieu de les exclure de la sélection spatiale.
# Ces images sont conservées sans pouvoir vérifier leur appartenance à la BBOX.
GEOREF_USE_NON_GEOLOCALIZED_IMAGES="false"
# ============================================================================
# Géoréférencement GPX OPTIONNEL, avant découpage
# ============================================================================
# Trace GPS (suite de points) SANS lien avec les images, à la différence de SFM_SP_POSITIONS (une position par image).
# Vide/absent : GPS EXIF utilisé automatiquement s'il est présent sur plusieurs images.
# Sinon chemin absolu de la trace. Après le SfM, gpx_to_positions.py retrouve la portion de trace parcourue
# (forme de la trajectoire, images ordonnées par _fXXXXX) et écrit georef/gpx_positions.txt (même format que
# SFM_SP_POSITIONS) ; le recalage commun georef_gps.py (--mode align) produit alors georef/0.
# Les GEOREF_POSITIONS_*, GEOREF_ALIGN_METHOD et GEOREF_VERTICAL_METHOD ne s'appliquent pas au GPX.
# Le GPX est prioritaire sur l'EXIF ; le SfM brut est conservé dans sfm/sparse/0.
GEOREF_GPX_FILE=""
# Dossier de vues pour construire la trajectoire, ex. h00_y0 ; vide = auto.
# Images ordonnées par _fXXXXX (ex. paris9_f002160.jpg), sans FPS ni horodatage.
# Nécessite >= 6 indices de frame distincts dans une trajectoire exploitable.
GEOREF_VIEW_PREFIX=""
# Valeurs : true | false. Géoréférencer depuis les coordonnées EXIF GPS si présentes et si aucun GPX n'est donné.
GEOREF_FROM_EXIF="true"
# CRS commun à BBOX, GRID_BBOX et au géoréférencement : 2154, epsg:2154 ou EPSG:2154 (normalisé en EPSG:2154).
# Origine projetée dans le rapport, PAS celui des coordonnées splat.
# Les splats restent en ENU local, pas en grandes coordonnées Lambert-93.
GEOREF_CRS="EPSG:2154"
# Géoréférencement par positions (SFM_SP_POSITIONS) : check (défaut) refuse un SfM décalé
# de plus de GEOREF_POSITIONS_MAX_SHIFT mètres ; fallback recale sans tolérance seulement un SfM non métrique (gauge.txt metric 0)
# (repère non métrique) ; align recale toujours. Peut venir de l'environnement.
GEOREF_POSITIONS_MODE="${GEOREF_POSITIONS_MODE:-check}"
# Valeurs : fit | tilt | manhattan-world | image-orientation. Utilisé seulement si les positions sont presque
# alignées (étalement < 5 % sur un axe, ex. rue droite).
# fit : suppose Z SfM = Z ENU (aucun appel COLMAP).
# tilt (défaut) : comme fit, plus la pente longitudinale du SfM (tangage) estimée sur l'écart d'altitude le long de la
#   trajectoire ; le roulis reste supposé nul. Aucun appel COLMAP, sauf si la trajectoire est quasi rectiligne
#   (étalement latéral < 5 %) : le roulis n'est alors pas observable et le géoréf passe automatiquement à
#   image-orientation (alerte dans le log ; si COLMAP échoue, tilt est conservé avec une alerte).
# manhattan-world : COLMAP cherche trois directions orthogonales dans les images (façades, sol, arêtes
#   verticales) et prend la verticale parmi elles. Pour scènes bâties avec lignes droites ; échoue sans structures.
#   Refusé avec SFM_CAMERA_MODEL=equirectangular (panoramas) : utiliser image-orientation.
# image-orientation : COLMAP moyenne l'orientation des caméras (axe bas). Pour prises de vue stables, sans
#   roulis ni tangage ; ne dépend pas du contenu.
# Les deux appellent colmap model_orientation_aligner (binaire SFM_COLMAP_BIN, dossier d'images requis).
GEOREF_VERTICAL_METHOD="tilt"
# Décalage médian maximal (mètres) toléré en check avant refus.
GEOREF_POSITIONS_MAX_SHIFT="${GEOREF_POSITIONS_MAX_SHIFT:-0.5}"
# Erreur maximale admise par image (mètres) pour le recalage par positions ; au-delà, l'image est un outlier, retiré en align.
GEOREF_POSITIONS_MAX_ERROR="${GEOREF_POSITIONS_MAX_ERROR:-1}"
# Valeurs : true | false. Corrige le décalage temporel entre le GPS et les images avant le recalage par positions :
# le décalage (en nombre d'images, fractionnaire, ±5 max) est estimé sur le SfM, d'après le numéro de frame
# (dernier nombre du nom d'image), et n'est adopté que s'il réduit nettement l'écart. Sans effet sans SFM_SP_POSITIONS.
GEOREF_POSITIONS_TIME_OFFSET="${GEOREF_POSITIONS_TIME_OFFSET:-false}"
# Valeurs : true | false. false évalue le consensus, le décalage temporel, les inliers et le RMS en horizontal seulement
# (l'altitude GPS, peu fiable, n'écarte alors plus d'image ; elle sert encore à la translation verticale).
GEOREF_POSITIONS_USE_ALTITUDE="${GEOREF_POSITIONS_USE_ALTITUDE:-true}"
# Valeurs : offset-mode | consensus. Méthode de recalage sur les positions (le GPS dérive par endroits, le SfM est plus cohérent).
# offset-mode (défaut) : rotation/échelle/pente sur un consensus large (3 m), translation = mode des écarts GPS - SfM ;
#   les images au-delà de GEOREF_POSITIONS_MAX_ERROR sont signalées mais conservées (SfM quasi rigide, GPS qui dérive).
# consensus : translation = moyenne des inliers du RANSAC sous GEOREF_POSITIONS_MAX_ERROR (ancien comportement).
GEOREF_ALIGN_METHOD="${GEOREF_ALIGN_METHOD:-offset-mode}"
# false : bloquer si ambigu ou erreur normalisée > 0.08.
# true : continuer APRÈS contrôle visuel des rapports et acceptation explicite.
# Toute solution reste approximative et doit être contrôlée sur la trace.
GEOREF_ALLOW_UNCERTAIN="false"
# Altitudes GPX brutes, sans correction géoïde. Rigs/frames COLMAP non supportés.
# Changer de GPX implique un nouveau OUTPUT_DIR, même avec TRAIN_CLEAN=true.
