#!/usr/bin/env bash
# Défauts du mode GRID (dalles indépendantes, clippées à l'emprise de chaque dalle).

# Emprise globale xmin,ymin,xmax,ymax dans le CRS GEOREF_CRS.
GRID_BBOX=""
# Taille nominale d'une dalle, en unités du CRS (mètres).
GRID_TILE_SIZE=""
# Extension de chaque dalle vers chacune de ses voisines : la zone commune vaut
# deux fois cette valeur. Les emprises exportées restent limitées à GRID_BBOX.
GRID_OVERLAP="0"
# Marge de calcul autour de chaque dalle ; seul le résultat dans la dalle est exporté.
GRID_MARGIN="0"
# Positions WGS84 externes (mode images, optionnel) : lignes `nom_image lat lon [alt]`.
# Prioritaires sur les GPS EXIF ; sans fichier, chaque image doit avoir un GPS EXIF.
GRID_POSITIONS=""
# Sortie du mode GRID ; vide = $OUTPUT_DIR/grid.
GRID_OUTPUT_DIR=""
