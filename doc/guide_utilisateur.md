# Guide utilisateur — produire et visualiser un Gaussian Splat

[Accueil du projet](../README.md)

Ce guide aide à choisir comment produire les données COLMAP et entraîner une
scène 3D. Le [README général](../README.md#1-quest-ce-que-le-3dgs-)
présente
les Gaussian Splats et le principe général. Les commandes complètes, options,
paramètres et détails de chaque outil sont documentés dans les README
spécialisés liés ci-dessous.

## 1. Installation

1. **Environnement Conda** : les librairies nécessaires aux pipelines sont contenues dans l'environnement Conda de votre plateforme, dans [`environment/`](../environment/) (`macos`, `ign.slurm`, `google.colab`). Exemple : `conda env create --yes --file environment/macos/conda_env.yml`. Ensuite, activez-le avec `conda activate gsplat`.

2. **Spirula Studio** : compilez-le avec [`install/spirula/install_spirula.sh`](../install/spirula/README.md), qui applique les bonnes options et télécharge le modèle SAM3 utilisé pour les masques.

3. **COLMAP et HLOC** : HLOC améliore la mise en correspondance des images pour la reconstruction 3D. Si vous utilisez cette option, installez-le avec `bash install/colmap/install-hloc.sh`. Voir [HLOC sur GitHub](https://github.com/cvg/Hierarchical-Localization) et le [README SfM](../tools/sfm/README.md).

## 2. Choisir un parcours

### 2.3. Utiliser un pipeline complet

Trois pipelines sont disponibles :

- Images : `bash scripts/launch_images_to_3dgs.sh CONFIG`
- Vidéo : `bash scripts/launch_videos_to_3dgs.sh CONFIG`
- Panoramax : `bash scripts/launch_panoramax_to_3dgs.sh CONFIG`

Paramètres utiles : la liste complète, par phase, est dans [la section 3](#3-préparer-les-données-et-lancer-un-calcul).

Pour un pipeline images, seuls `SFM_IMAGES_DIR` (dossier des photos, chemin absolu) et `OUTPUT_DIR` (dossier de sortie, chemin absolu, distinct du dossier d'images) sont obligatoires. Les autres paramètres ont des valeurs par défaut, lues dans `config/defaults/*.default.sh` (et `tools/libs/config.default.sh` pour le pipeline images) ; la configuration utilisateur ne contient que les surcharges. Selon le cas, il faut aussi définir les chemins propres au site : `SPIRULA_BIN` (binaire Spirula), `TRAIN_MASKS_SPIRULA_MODEL` (masques), `EXPORT_SPLAT_NAME` (export) et `SLURM_PARTITION` (avec `--slurm`).

Options des lanceurs :

- `--slurm` : soumet le calcul à Slurm, depuis le nœud de connexion. Sans `--slurm`, le calcul tourne sur la machine courante.
- `--grid` : pour les pipelines images et Panoramax, découpe une zone géoréférencée en dalles traitées indépendamment (voir les variables `GRID_*` dans [la section 3](#3-préparer-les-données-et-lancer-un-calcul)).
- `--wait` : avec `--slurm`, attend la fin du calcul. Sans lui, un retour réussi confirme seulement la soumission.
- `--prepare-only` : avec `--slurm`, arrête après la préparation des données.
- `--redo` : hors grille, refait un entraînement de bloc ou la fusion en local ; voir [reprise et phases](#reprise-et-phases).

Le lanceur, lancé avec `bash` (pas `sbatch`), choisit le mode : sans `--slurm`, le calcul tourne sur la machine courante ; avec `--slurm`, il est soumis à Slurm.

`--wait` et `--prepare-only` ne s'utilisent qu'avec `--slurm`.

`--grid` et `--slurm` se combinent : `--grid` choisit le découpage, `--slurm` choisit où le calcul s'exécute.

Exemple de configuration (images locales) :

```bash
cat > "$DATA_ROOT/config-images.sh" <<'EOF'
#!/usr/bin/env bash
SFM_IMAGES_DIR="/chemin/images"
OUTPUT_DIR="/chemin/sortie"
EOF
```

Lancement standard, sur la machine courante :

```bash
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-images.sh"
```


Lancement Slurm, depuis le nœud de connexion : soumission puis attente de la fin.

```bash
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-images.sh" --slurm --wait
```

Sortie : un `.splat` et ses métadonnées dans `OUTPUT_DIR`. Les journaux sont dans `OUTPUT_DIR/logs/`.

Sans `--wait`, un retour réussi confirme seulement la soumission. Le détail des modes et des ressources est dans le [guide Bash / Slurm](lancement_bash_slurm.md), et les autres exemples sont dans [scripts/README.md](../scripts/README.md).

Pour limiter les images à une emprise sans grille, ajouter à la configuration :

```bash
BBOX="651900,6863950,652000,6864000"
GEOREF_CRS="EPSG:2154"
BBOX_MARGIN="30"
```

La sélection utilise `SFM_SP_POSITIONS` si renseigné, sinon les GPS EXIF,
et inclut les images situées dans la marge. Un GPX seul ne fournit pas de position
par image pour cette sélection. Les images non localisables sont ignorées ; le
calcul exige un géoréférencement réussi. Cette BBOX ne découpe pas le splat final.
La sélection précède le calcul des empreintes : avec les positions métriques,
les images hors emprise ne sont pas ouvertes. Une progression indique le nombre
d'empreintes calculées parmi les images retenues.

### Reprise et phases

Pour reprendre un calcul interrompu, conserver la même configuration et le
workspace, avec `PIPELINE_RESUME="true"`. Les signatures et fichiers existants
sont vérifiés ; les étapes déjà terminées peuvent être réutilisées. Un
changement incompatible d'images ou de paramètres SfM nécessite un nouveau
workspace. Ne pas supprimer `inputs.json` pour contourner ce contrôle.

Hors grille, les phases images suivantes se lancent **en local** :

```bash
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-images.sh" --phase prepare
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-images.sh" --phase train-block --block 0
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-images.sh" --phase merge
```

`prepare` prépare les images et masques, le SfM et les blocs ; `train-block`
entraîne et exporte le bloc indiqué (sans `--block`, tous les blocs) ; `merge`
fusionne les splats de blocs déjà exportés et écrit le résultat final, sans
réentraîner ni refaire leur export. Tous les blocs doivent être terminés.

Pour forcer une phase :

```bash
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-images.sh" --phase train-block --block 0 --redo
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-images.sh" --phase merge --redo
```

`--redo` sur `train-block` supprime les sorties et marqueurs du bloc concerné et
les sorties de fusion, puis réentraîne le bloc. Il faut ensuite relancer
`--phase merge` une fois tous les blocs prêts. Sur `merge`, il vérifie d'abord les
exports des blocs, puis remplace les sorties de fusion ; il ne réentraîne pas.
Le SfM est conservé. `--redo` est refusé pour `prepare` et `all`. Dans un
workspace images multi-modèles, les blocs sont dans `models/N` : les phases
de bloc au niveau parent n'agissent pas sur ces sous-modèles ; la fusion parent
peut être relancée avec `--phase merge`.

Pour Panoramax hors grille, les phases locales utilisent des arguments
positionnels, par exemple `CONFIG train-block 0 --redo` ou `CONFIG merge --redo`.
Les lanceurs Slurm ne prennent pas ces options de phase.

En grille **images**, l'équivalent d'une fin d'export sans entraînement est :

```bash
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-grid.sh" --grid --merge-only
```

`--merge-only` refait uniquement la fusion, les métadonnées et le clip des dalles
non encore exportées, à partir de splats existants ; il ne réexporte pas les
checkpoints ni ne recalcule les masques ou le SfM. Une dalle déjà présente dans
`splats/` est ignorée ; un splat de modèle manquant provoque une erreur. Cette
option accepte `--slurm`, mais pas `--redo`, et n'existe pas pour Panoramax.
Il n'existe pas d'option `--export-only` dans les lanceurs. Voir
[l'exemple grille](../examples/grid.md#terminer-lexport-sans-relancer-lentraînement-images).
`--redo` seul en mode grille ne fonctionne pas actuellement : la phase `all`
de chaque dalle le refuse.

Ces reprises exigent les intermédiaires nécessaires. Après un nettoyage réussi
avec `PIPELINE_CLEANUP_ON_SUCCESS="true"`, ils peuvent avoir été supprimés.

## 3. Préparer les données et lancer un calcul

Le choix du moteur d'entraînement (`TRAIN_BACKEND`) se fait dans la configuration
du pipeline. **Spirula** (défaut) intègre le SfM et les masques, pilote un budget
de splats (`TRAIN_SP_QUALITY`) et produit un `.splat`. **Nerfstudio** (Splatfacto)
exige PyTorch et NVIDIA/CUDA, sans repli CPU/Metal, utilise des masques en mode
`ignore` et exporte en `.ply`. Le modèle COLMAP et le découpage restent communs
aux deux moteurs.

#### Paramètres utiles par phase

Valeurs par défaut exactes : `bash scripts/helper.sh <PARAMÈTRE>`.

**Commun**
- `SFM_IMAGES_DIR` : dossier source des photos (`--images` peut le remplacer).
- `OUTPUT_DIR` : workspace de sortie, distinct et extérieur au dossier d'images. Changer d'images ou de paramètres SfM impose un nouveau workspace.
- `BBOX` : hors grille, emprise `xmin,ymin,xmax,ymax` dans `GEOREF_CRS`. Obligatoire pour Panoramax ; optionnelle pour images, où elle sélectionne les positions des images sans découper le résultat.
- `GEOREF_CRS` : CRS commun à `BBOX`, `GRID_BBOX` et au géoréférencement. Accepte `2154`, `epsg:2154` ou `EPSG:2154` (insensible à la casse) ; normalisé en `EPSG:2154` (défaut).
- `BBOX_MARGIN` : marge autour de `BBOX` pour la sélection des images hors grille, dans les unités du CRS (défaut `0`). Les images sans position sont ignorées avec un avertissement ; une sélection vide échoue. Positions métriques `SFM_SP_POSITIONS` si fournies, sinon EXIF GPS. Le géoréférencement doit réussir.
- Les anciens noms `PANORAMAX_BBOX`, `PANORAMAX_BBOX_EPSG`, `GRID_CRS`, `BBOX_CRS` et `GEOREF_EPSG` sont refusés ; utiliser respectivement `BBOX`, `GEOREF_CRS`, `GEOREF_CRS` et `GEOREF_CRS`.
- `SPIRULA_BIN` : chemin de l'exécutable Spirula.
- `NUM_CPUS` : threads du SfM, des masques, de l'entraînement et de la fusion.
- `NUM_GPUS` : nombre de GPU, un par bloc actif.
- `TRAIN_BACKEND` : moteur d'entraînement, `spirula` (défaut) ou `nerfstudio`.
- `PIPELINE_RESUME` : `true` pour reprendre après une interruption, sans supprimer les artefacts.

**Téléchargement (Panoramax)**
- `PANORAMAX_PICTURE_TYPE` : `all`, `normal` (photos classiques) ou `360` (équirectangulaires).
- `PANORAMAX_QUALITY` : `hd`, `sd` ou `thumb`.
- `PANORAMAX_IMAGE_MAX` : nombre maximal de photos (vide = aucune limite).
- `PANORAMAX_DATETIME` : filtre de date au format ISO 8601 (vide = toutes dates).
- `PANORAMAX_FILTERS` : filtre sur les propriétés STAC ou EXIF, syntaxe `CLÉ=V1,V2;CLÉ2=V3`.
- `PANORAMAX_REPLACE_REQUEST` : `true` archive une requête différente puis retélécharge ; `false` arrête le lancement.

**SfM**
- `COLMAP_METHOD` : producteur du modèle (`spirula`, `colmap`, `hloc`, `nerfstudio`, `orientations`).
- `SFM_MAX_IMAGE_SIZE` : résolution maximale des images pour le SfM (`4096` par défaut). La réduire diminue fortement la mémoire GPU.
- `SFM_ALIKED_MAX_FEATURES` : nombre maximal de points par image (`8192` par défaut).
- `SFM_SP_QUALITY` : préréglage Spirula, de `low` à `extreme` (`high` par défaut).
- `SFM_CAMERA_MODE` : partage des intrinsèques, `folder` (défaut), `single` ou `image`.
- `SFM_CAMERA_MODEL` : force le modèle de caméra (sinon détecté : `equirectangular` pour le 360°, `opencv` sinon).
- `SFM_CAMERA_SPLIT` : `true` relance le SfM avec une caméra par modèle si Spirula en détecte plusieurs.
- `SFM_SP_PAIR_MAX_DISTANCE` : distance GPS maximale entre paires d'images, en mètres (vide = désactivé).
- `SFM_SP_POSITIONS` : fichier de positions en mètres, qui remplace les GPS EXIF pour le SfM et sert ensuite de source au géoréférencement (mode `positions`, quel que soit le backend).
- `GEOREF_GPX_FILE` : trace GPX sans position par image (prioritaire sur les positions et les GPS EXIF). Après le SfM, elle est convertie en fichier de positions par image (`image X Y Z`) puis suit le même recalage que `SFM_SP_POSITIONS`. Différences et fonctionnement : [tools/libs/README.md](../tools/libs/README.md#recalage-sur-une-trajectoire-gps).
- `GEOREF_CRS` : CRS commun, défini avec `BBOX` ci-dessus (`EPSG:2154` par défaut). Il exprime aussi l'origine projetée du rapport.

**Masques**
- `SFM_MASKS` et `TRAIN_MASKS` : `on` ou `off`, pour le SfM et l'entraînement.
- `TRAIN_MASKS_BACKEND` : `spirula` ou `segmentation` (modèle local).
- `TRAIN_MASKS_SPIRULA_MODEL` : chemin du modèle SAM Spirula (`.ggml`).
- `MASKS_ACCEPT_LICENSE` : `true` seulement après acceptation des conditions SAM 3 de Meta.
- `TRAIN_MASKS_EMPTY_LABELS` : labels SAM appris comme espace vide (`sky` par défaut).
- `TRAIN_MASKS_IGNORE_LABELS` : labels SAM exclus de la perte (vide par défaut, ex. `person,car`). Un label ne peut pas être dans les deux listes.
- `SFM_MASKS_EDGE_VALUE` / `TRAIN_MASKS_EDGE_VALUE` : vide (défaut) ; `0` ou `255` exclut les pixels de bord de chaque image ayant cette valeur de gris, du SfM ou de l'entraînement. Indépendants, s'appliquent à tous les backends.
- Avec Spirula, les masques d'entraînement suivent la convention native 0/128/255 (`train_masks_ternary/` : 255 garder, 128 vide, 0 ignorer). Priorité : `IMAGE_MASK` et bords exclus, puis labels ignore, puis labels empty. `TRAIN_MASKS_MODE` et `TRAIN_MASK_ENCODING` n'existent plus.
- Avec une ROI Spirula (`TRAIN_SP_ROI_SPARSE_DILATE`), Spirula amont binarise le masque : le vide devient garder dans la ROI et ignorer hors ROI ; la classe ignorer est conservée. Le correctif optionnel `install/spirula/patch/v2026.12.15/0004-roi-keep-mask-classes.patch.disabled` (à renommer en `.patch`, puis `--update`) conserve les classes.
- `TRAIN_MASKS_DIR` : dossier de masques PNG déjà calculés, réutilisé sans modèle ni GPU. Avec Spirula, il contient des masques 0/128/255 (0 ignorer, 128 vide, 255 garder) ; `IMAGE_MASK` et `AUTODETECT_EDGE_MASK_VALUE` restent appliqués par-dessus, et les labels SAM ne sont pas recalculés.

**Découpage**
- `SPLIT_NUM_BLOCKS` : nombre de blocs **par modèle COLMAP** (`1` = un bloc par modèle). Plusieurs modèles représentatifs peuvent donc produire plusieurs entraînements avant fusion.
- `SPLIT_OVERLAP_MAX_FRACTION` : recouvrement maximal entre blocs, entre 0 et 1 (`0.10` par défaut).

**Entraînement**
- `TRAIN_NUM_ITER` : nombre d'itérations par bloc (`20000` par défaut).
- `TRAIN_SP_QUALITY` : budget Spirula, de `low` (200 k splats) à `ultra` (10 M). Les budgets explicites priment.
- `TRAIN_SP_CAP_MAX` : nombre maximal de splats par bloc.
- `TRAIN_SP_SPLATS_PER_IMAGE` : plafond Spirula par image enregistrée du modèle d'entraînement
  (vide = désactivé). Le budget du bloc vaut
  `min(TRAIN_SP_CAP_MAX, nombre d'images du bloc × TRAIN_SP_SPLATS_PER_IMAGE)`,
  y compris en mode images, grille et Panoramax.
- `TRAIN_SP_FLOATER_SUPPRESSION` : suppression des flottants, `off`, `mild` ou `strong`.
- `TRAIN_SP_CONTROLLED_GROWTH` : `true` estime le facteur de croissance à partir du plafond ; `false` (défaut) laisse la croissance native de Spirula. Un `TRAIN_SP_GROWTH_FACTOR` explicite reste prioritaire.
- `TRAIN_SP_MAX_RESOLUTION` : plus grand côté (px) des images d'entraînement après le diviseur. Vide ou `0` (défaut) : pas de limite.
- `TRAIN_SP_GEOMETRY` : `true` génère les cartes `depths/` et `normals/` avec `spirula geometry` avant l'entraînement (`false` par défaut). Détails dans [tools/training/README.md](../tools/training/README.md#cartes-de-profondeur-et-de-normales).
- `TRAIN_SP_GEOMETRY_MODEL` : modèle de géométrie, `moge2-vitb` par défaut (`moge2-vits`, `moge2-vitl`, `metric3d-vit-small`, `metric3d-vit-large`, `marigold-v2`). `marigold-v2` exige `install/spirula/install_marigold.sh`.
- `TRAIN_SP_DEPTH_SUPERVISION_WEIGHT` : poids de la perte de profondeur (vide ou `0` = désactivée). Ne s'applique que si `depths/` existe dans le bloc.
- `TRAIN_SP_NORMAL_SUPERVISION_WEIGHT` : poids de la perte de normales (vide = défaut Spirula). Ne s'applique que si `normals/` existe dans le bloc.
- `TRAIN_NS_DOWNSCALE_FACTOR` : facteur de réduction des images (Nerfstudio uniquement, `1` = résolution native).
- `TRAIN_CLEAN` : `false` (défaut) réutilise les blocs déjà entraînés, même si leurs
  masques ont changé (avec un avertissement). `true` force leur réentraînement,
  avec Spirula ou Nerfstudio, sans toucher au SfM. Sauvegarder les anciens
  entraînements avant de l'activer.

**Nettoyage**
- `PIPELINE_CLEANUP_ON_SUCCESS` : `true` supprime les intermédiaires connus après export
  réussi (`false` par défaut) : SfM, blocs, checkpoints, copies d'images et masques générés.
  Les résultats finaux et leurs références, les logs et rapports, les entrées originales,
  les téléchargements Panoramax/LiDAR et les ressources partagées (notamment `*_MASKS_DIR`)
  sont conservés. Les liens symboliques ne sont jamais suivis lors d'une suppression.
  Les logs des intermédiaires sont archivés sous `logs/artifacts*`. En grille, le nettoyage
  intervient après la découpe réussie de chaque dalle ; les dalles en échec restent reprenables.
  Après nettoyage, les intermédiaires supprimés ne permettent plus de reprendre ou de refaire
  la fusion : utiliser cette option seulement si les résultats finaux suffisent.
- `POSTPROCESS_CLEANER` : `contextual` (filtres géométriques, défaut) ou `cleangs` (nettoyage du ciel par vues multiples, CUDA requis).
- `POSTPROCESS_FILTER_MODE` : `diagnostic` (exporte les candidats rejetés sans les retirer), `apply` (les retire, défaut) ou `off`.
  Si `SFM_FILTER_DENSITY=true` et qu'il n'y a qu'un bloc, l'export Spirula utilise
  directement les points de `sparse_clean` pour la BBOX (sauf recalage LiDAR images,
  où le bloc est dans un autre repère). Une BBOX ne garantit pas la proximité de
  chaque splat avec un point sparse.
  `sparse_clean/density_report.json` indique les bornes XYZ des points conservés
  dans `bbox_clean`. Après nettoyage, ce rapport est archivé dans `logs/artifacts/`.

**Export**
- `MERGE_STRENGTH` : multiplicateur de taille des voxels de fusion (`1.0` par défaut).
- `EXPORT_SPLAT_NAME` : nom du fichier `.splat` exporté.

**Grid** (`--grid`)
- `GRID_BBOX` : emprise globale obligatoire `xmin,ymin,xmax,ymax` dans le CRS `GEOREF_CRS` (ex. `"651000,6864000,652000,6865000"`). En mode Panoramax, l'emprise de chaque dalle est calculée automatiquement.
- `BBOX` est interdit en mode grille, même vide : seule `GRID_BBOX` définit l'emprise.
- `GEOREF_CRS` : CRS de `GRID_BBOX` et des dalles, en mètres (défaut `EPSG:2154`).
- Les paramètres `PANORAMAX_*` sont réservés au pipeline Panoramax et sont refusés dans une configuration images, avec ou sans grille.
- `GRID_TILE_SIZE` : taille nominale d'une dalle, en mètres (ex. `"200"`), avant extension.
- `GRID_OVERLAP` : extension de chaque dalle vers chacune de ses voisines, en mètres (défaut `0`). Deux voisines partagent donc deux fois cette valeur ; l'export reste limité à `GRID_BBOX`.
- `GRID_MARGIN` : marge de calcul autour de chaque dalle ; seul le résultat dans la dalle est exporté (défaut `0`).
- `GRID_POSITIONS` : positions WGS84 externes, mode images, optionnel, lignes `nom_image lat lon [alt]`. Prioritaires sur les GPS EXIF ; sans fichier, chaque image doit avoir un GPS EXIF.
- `GRID_OUTPUT_DIR` : sortie du mode GRID ; vide = `$OUTPUT_DIR/grid`.
- `tiles.geojson` contient les emprises en longitude/latitude WGS84 (EPSG:4326),
  avec leur CRS déclaré ; `epsg_native` indique le CRS d'origine `GEOREF_CRS`.
- `tiles_grid_crs.geojson` contient les mêmes emprises dans `GEOREF_CRS`
  (Lambert-93 / EPSG:2154 par défaut).
- Chaque dalle exportée possède dans `GRID_OUTPUT_DIR/splats/` un rapport
  `<dalle>.pipeline_report.json` avec les durées du pipeline et de ses sous-modèles, ainsi que, par bloc entraîné (`statistics.training`), les dernières métriques de convergence du `train.log` (`rgb_loss`, `ssim`, `psnr`, `pca_*`, `num_added`), le nombre de splats et les itérations (`iterations` / `total_iterations`).
  Voir [les rapports de durée](../tools/libs/python/PIPELINE_REPORT.md).

**Slurm**
- `SLURM_PARTITION` : partition du cluster.
- `SLURM_MEMORY` : mémoire par job (`64G` par défaut).
- `SLURM_TIME_LIMIT` : limite de temps par job (`48:00:00` par défaut).
- `SLURM_GPU_TYPE` : type de GPU (vide = `gpu:1`).
- `SLURM_ACCOUNT` et `SLURM_QOS` : compte et QoS, vides = valeurs par défaut du cluster.
- `SLURM_ENV_SETUP` : script sourcé sur chaque nœud pour charger l'environnement (modules, conda).

## 4. Consulter les guides des outils

- **Lancement Bash ou Slurm, ressources et suivi des jobs** :
  [guide de lancement](lancement_bash_slurm.md).
- **Préparation des données et sparse COLMAP** :
  [tools/prepare](../tools/prepare/README.md).
- **Choix du producteur COLMAP et conversion orientations/LiDAR** :
  [tools/sfm](../tools/sfm/README.md).
- **Conversion des poses caméra IGNF `.CON` et du LiDAR `.LAZ`** :
  [tools/con_laz_to_orientations](../tools/con_laz_to_orientations/README.md).
- **Masques de segmentation** :
  [tools/masks](../tools/masks/README.md), notamment `IMAGE_MASK` pour un
  masque commun aux images, avec ou sans segmentation.
- **Filtrage et fusion des splats** :
  [tools/export](../tools/export/README.md).
- **Nettoyage multivues du ciel** :
  [tools/libs/legacy/clean_gs](../tools/libs/legacy/clean_gs/README.md).
- **Installation de Spirula** :
  [install/spirula](../install/spirula/README.md).
- **Visualisation locale** :
  [tools/viewer](../tools/viewer/README.md).
- **Conversion d'un SPLAT géoréférencé en 3D Tiles** :
  [tools/export/export_3dtiles.md](../tools/export/export_3dtiles.md).

Ces documents détaillent les paramètres, dépendances, fichiers produits,
commandes de validation et particularités de chaque outil.

## 5. Limites, conseils pratiques et à savoir

- Une couverture suffisante de la scène et des points de vue variés sont
  importants ; des images prises presque sous le même angle peuvent mal
  contraindre la géométrie.
- Les surfaces cachées dans les images ne sont pas reconstruites de façon
  fiable par le seul apprentissage des splats.
- Les très grandes images et les scènes volumineuses peuvent demander beaucoup
  de mémoire et de temps de calcul.
- Des artefacts et des splats parasites peuvent apparaître, notamment aux
  limites de la scène ou dans les zones peu observées.
- Le résultat est une représentation visuelle complémentaire : il ne remplace
  pas automatiquement un maillage ou un produit géospatial répondant à des
  exigences métriques.
- Les scènes aériennes ou géoréférencées peuvent nécessiter des traitements
  complémentaires et ne garantissent pas à elles seules une reconstruction
  fiable.

Le pipeline Nerfstudio conserve un `transforms.json` déjà présent. Pour repartir
des paramètres COLMAP courants, supprimer ce fichier avant de relancer
`tools/libs/scripts/run.sh`. Les détails de ce comportement et des transformations sont
dans le [guide Nerfstudio](nerfstudio.md#2-entrées-et-sorties).
