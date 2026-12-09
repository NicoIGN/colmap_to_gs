# Entraînement d'un bloc

[Retour à la documentation générale](../../doc/guide_utilisateur.md)

**Objectif.** Entraîner les gaussiennes d'un bloc, indépendamment de la méthode SfM.

**Organisation.** `train_block.sh` choisit le backend selon `TRAIN_BACKEND`
(`spirula` par défaut, ou `nerfstudio`) et lance `backends/` :

| Backend | Script | Rôle |
|---|---|---|
| `spirula` | `backends/train_block_spirula.sh` | Entraînement Spirula, export `export_ply.py` |
| `nerfstudio` | `backends/train_block_nerfstudio.py` | Entraînement Nerfstudio sur le bloc |

Hors dispatch par bloc, `backends/train_scene_nerfstudio.sh` entraîne une scène
unique avec Splatfacto ; il est appelé par `tools/libs/scripts/run.sh`.

Les utilitaires partagés restent dans `tools/libs/` (`scripts/` pour le shell,
`python/` pour `pipeline_lock.py`, `nerfstudio_runtime.py`).

### Région ROI depuis le sparse

`TRAIN_SP_ROI_SPARSE_DILATE` (vide = désactivé) calcule la boîte englobante des points 3D du
sparse d'entraînement, la dilate de la valeur indiquée depuis son centre (0,05 = +5 %), l'écrit
dans `roi/sparse_bbox.json` du bloc et la passe à Spirula via `--roi-region`. Les splats hors
boîte restent entraînés à faible poids (`roi_outside_weight` de Spirula). Module :
`tools/training/sparse_roi.py`.

### Budgets par image

`TRAIN_SP_SPLATS_PER_IMAGE` limite le budget Spirula aux images enregistrées du modèle
d'entraînement. La formule et le paramètre de nettoyage après réussite sont décrits dans
[le guide utilisateur](../../doc/guide_utilisateur.md#3-préparer-les-données-et-lancer-un-calcul).

### Cartes de profondeur et de normales

Les réglages sont dans `config/defaults/geometry.default.sh` : `TRAIN_SP_GEOMETRY` (true génère
`depths/` et `normals/` par `spirula geometry` avant l'entraînement), `TRAIN_SP_GEOMETRY_MODEL`
(`moge2-vitb`, `metric3d-vit-small`, `marigold-v2`, etc. : identifiants de `spirula geometry --model`), `TRAIN_SP_DEPTH_SUPERVISION_WEIGHT` (vide ou 0 : désactivée) et
`TRAIN_SP_NORMAL_SUPERVISION_WEIGHT` (vide : défaut Spirula). Les poids ne sont transmis à Spirula que si
le dossier de cartes correspondant existe dans le bloc.
