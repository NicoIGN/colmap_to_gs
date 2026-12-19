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

Ce mécanisme permet d'enrichir l'entraînement des Gaussian Splats avec des informations géométriques estimées directement à partir des images. Avant l'entraînement, Spirula peut calculer deux types de cartes pour chaque image : les **cartes de profondeur** (`depths/`), qui estiment la distance des surfaces par rapport à la caméra, et les **cartes de normales** (`normals/`), qui décrivent l'orientation locale de ces surfaces. Ces informations servent de supervision supplémentaire pendant l'optimisation, en complément des contraintes photométriques et de la reconstruction SfM, afin de mieux contraindre la géométrie reconstruite.

Les paramètres sont définis dans `config/defaults/geometry.default.sh` :

- **`TRAIN_SP_GEOMETRY`** : active (`true`) ou désactive (`false`) le calcul des cartes de profondeur et de normales par `spirula geometry`, avant l'entraînement.

- **`TRAIN_SP_GEOMETRY_MODEL`** : modèle utilisé pour estimer la géométrie des images. Il s'agit d'un modèle auxiliaire de prédiction de profondeur, distinct du modèle de Gaussian Splatting. Sa valeur est l'identifiant transmis à `spirula geometry --model`, sans chemin :
  - `moge2-vits`, `moge2-vitb`, `moge2-vitl` : modèles MoGe 2 de différentes tailles ;
  - `metric3d-vit-small`, `metric3d-vit-large` : modèles Metric3D ;
  - `marigold-v2` : modèle Marigold v2.

  Valeur par défaut : `moge2-vitb` (environ 0,4 seconde par image).

  L'installation de Spirula (`install/spirula/install_spirula.sh`) enregistre automatiquement les poids des trois modèles MoGe 2 avec `spirula weights set`. Il n'est donc pas nécessaire de les installer manuellement. Metric3D nécessite une activation supplémentaire dans `install_weights.sh`. Marigold utilise le téléchargement intégré de Spirula.

- **`TRAIN_SP_DEPTH_SUPERVISION_WEIGHT`** : poids de la supervision par les cartes de profondeur. Une valeur vide ou égale à `0` désactive cette supervision.

- **`TRAIN_SP_NORMAL_SUPERVISION_WEIGHT`** : poids de la supervision par les cartes de normales. Une valeur vide laisse Spirula appliquer sa valeur par défaut.

Les poids de supervision ne sont transmis à Spirula que si le dossier de cartes correspondant (`depths/` ou `normals/`) existe dans le bloc concerné. La génération des cartes et leur utilisation pendant l'entraînement sont donc deux opérations distinctes.
