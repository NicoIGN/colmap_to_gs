#!/usr/bin/env bash
# Défauts LiDAR optionnels (images, vidéos et Slurm) ; détails : tools/lidar/PIPELINES.md.

LIDAR_COLMAP_ALIGN=false       # true|false : aligne le SfM COLMAP sur le LiDAR
# Actif uniquement si LIDAR_COLMAP_ALIGN=true.
# all : alignement complet ; trajectory-ground : sol proche, hauteur/inclinaison seules.
LIDAR_COLMAP_ALIGNMENT_MODE=all
# Actif uniquement si LIDAR_COLMAP_ALIGN=true.
# Rayon autour de la trajectoire retenu comme sol lors de l'alignement (valeur numérique).
LIDAR_COLMAP_GROUND_CORRIDOR=10
LIDAR_COLMAP_INJECT=false      # true|false : injecte des points LiDAR (exige LIDAR_COLMAP_ALIGN=true)
LIDAR_CLEAN=false              # true|false : active le nettoyage des splats par LiDAR
# Actif uniquement si LIDAR_CLEAN=true.
# diagnostic : écrit le rapport sans retirer de splats ; apply : retire les splats.
LIDAR_CLEAN_MODE=diagnostic
# Actif uniquement si LIDAR_CLEAN=true.
# Marge autour de l'emprise LiDAR avant nettoyage (valeur numérique).
LIDAR_MARGIN=20
# Actif uniquement si LIDAR_CLEAN=true.
# Distance de rattachement d'un splat au LiDAR (valeur numérique).
LIDAR_CLEAN_DISTANCE=0.5
# Actif uniquement si LIDAR_CLEAN=true.
# Opacité minimale d'un splat pour être testé, dans [0,1].
LIDAR_CLEAN_MIN_OPACITY=0.05
# Actif uniquement si LIDAR_CLEAN=true.
# aerial : preuve vue du dessus ; proximity : preuve vue au sol.
LIDAR_CLEAN_EVIDENCE_MODE=aerial
# Actif uniquement si LIDAR_CLEAN=true.
# Hauteur (valeur numérique) au-dessus du sol LiDAR protégée du nettoyage.
LIDAR_CLEAN_GROUND_CLEARANCE=2
