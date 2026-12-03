#!/usr/bin/env bash
# Marge de sélection autour de BBOX pour les images hors grille, en unités du CRS (GEOREF_CRS).
BBOX_MARGIN="0"
# Emprise de sélection hors grille : xmin,ymin,xmax,ymax dans GEOREF_CRS. Absente des défauts volontairement (interdite en mode grille) ; à renseigner dans config.sh. Sélectionne les images, ne découpe pas le splat.
# BBOX="xmin,ymin,xmax,ymax"
