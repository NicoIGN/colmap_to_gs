# Défauts de la fusion et de l'export .splat.

# ============================================================================
# 6. Fusion et export
# ============================================================================

# Nom du fichier .splat exporté ; chaque pipeline le définit dans son config.default.sh.
EXPORT_SPLAT_NAME=""

# Fusion spatiale des scènes 3DGS déjà alignées.
# Actif uniquement si SPLIT_NUM_BLOCKS > 1.
# Taille des voxels relativement à la taille médiane des splats :
# < 1 : voxels plus petits, fusion plus prudente, davantage de détails conservés.
# > 1 : voxels plus grands, fusion plus agressive, davantage de doublons éliminés.
# Dans chaque voxel, seule la scène ayant le meilleur score moyen est conservée.
EXPORT_MERGE_STRENGTH="1.0"  # > 0 ; multiplicateur de la taille des voxels.

# Filtre contextuel des splats isolés ou aberrants (indépendant de la fusion).
# diagnostic : conserve tous les splats et exporte les candidats au rejet dans <nom>.rejected.splat.
# apply      : supprime les splats candidats au rejet.
# off        : désactive le filtre contextuel.
EXPORT_FILTER_MODE="apply"
