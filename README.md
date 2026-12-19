# COLMAP to Gaussian Splats

Ce projet regroupe les outils nécessaires pour produire des scènes 3D en **Gaussian Splatting (3DGS)** à partir de vidéos, de photographies ou de flux d'images issus de services [Panoramax](https://panoramax.fr). Il couvre cinq grandes étapes :

- **La photogrammétrie (SfM)** : reconstruction des poses des caméras et du nuage de points 3D à partir des images, avec HLOC, COLMAP ou Spirula.

- **L'entraînement 3DGS** : génération et optimisation des gaussiennes à partir du modèle SfM. Deux moteurs d'entraînement sont disponibles : [Spirula Studio](https://github.com/harry7557558/spirula-studio), utilisé par défaut, et [Nerfstudio (Splatfacto)](https://github.com/nerfstudio-project/nerfstudio).

- **Le géoréférencement** : alignement de la reconstruction 3D dans un système de coordonnées géographiques, à partir des coordonnées GPS des images (EXIF), d'une trajectoire GPS au format GPX ou de fichiers externes contenant des positions de référence.

- **L'export et le post-traitement** : production de scènes aux formats `.splat`, `.ply` ou **3D Tiles**, avec des opérations de filtrage, de fusion et de préparation des données pour leur visualisation.

- **La visualisation 3D** : un viewer web permet d'explorer les scènes 3DGS et de les superposer à des données externes spatialement alignées : nuages de points LiDAR, bâtiments CityJSON (Roofer), couches GeoJSON ou GeoPackage et modèles SfM COLMAP.

```text
Images → reconstruction des caméras et points 3D → entraînement 3DGS → export → visualisation
```

## 1. Le Gaussian Splatting (3DGS)

Le Gaussian Splatting est une technique de représentation et de rendu de scènes 3D à partir d'un ensemble de gaussiennes tridimensionnelles optimisées à partir de photographies.

Pour une présentation de son principe, de son fonctionnement, de ses avantages et de ses limitations, consultez la [documentation dédiée au Gaussian Splatting](doc/gaussian_splatting.md).


## 2. Pipelines principaux

Le projet propose 3 pipelines complets : à partir d'une vidéo, d'un dossier d'images ou d'un flux Panoramax, ils calculent un modèle 3D Gaussian Splatting. Des informations de positionnement des images permettent de le géoréférencer. Le résultat est un fichier `.splat` accompagné d'un fichier JSON de métadonnées.

> **Pour bien démarrer, consultez le [guide utilisateur](doc/guide_utilisateur.md)** : il aide à choisir le parcours, le moteur d'entraînement et le pipeline adaptés à votre point de départ.

Exemples de lancement, sans Slurm (exécution sur la machine courante) :

```bash
bash scripts/launch_images_to_3dgs.sh /chemin/config_image.sh
bash scripts/launch_videos_to_3dgs.sh /chemin/config_video.sh
bash scripts/launch_panoramax_to_3dgs.sh /chemin/config_panoramax.sh
```
## 3. Environnement de travail

Le projet fournit des environnements Conda adaptés aux différentes plateformes, avec les dépendances nécessaires à l’exécution des outils associés. Les configurations sont disponibles dans `environment/macos/` pour macOS et `environment/ign.slurm/` pour les environnements de calcul Slurm. L’environnement correspondant peut être créé et activé avec **Conda** ou **Mamba**, en utilisant le fichier `conda_env.yml` présent dans le répertoire concerné :

```bash
# Avec Conda
conda env create -f conda_env.yml
conda activate gsplat

# Ou avec Mamba
mamba env create -f conda_env.yml
mamba activate gsplat
```

Depuis l'interface web, on importe une scène 3DGS, à laquelle on peut ajouter des données externes alignées sur le splat : LiDAR, CityJSON, GeoJSON, GeoPackage, modèle SfM COLMAP. Détails dans la [documentation du viewer](tools/viewer/README.md).

## 4. Liste des outils

Le projet est organisé par étape du traitement. Chaque README décrit les entrées, les sorties, les paramètres et les commandes disponibles.

### Acquisition et préparation des données

- [Préparation des images et extraction des frames vidéo](tools/prepare/README.md) : préparation des images, extraction de frames et inspection des informations GPS.
- [Téléchargement Panoramax](tools/panoramax/README.md) : recherche et téléchargement de photographies par emprise géographique, avec possibilité de lancer le pipeline complet vers un `.splat`.
- [Données vectorielles](tools/vector/README.md) : récupération de couches de la BD TOPO IGN ou d'OpenStreetMap et export en GeoPackage.

### Reconstruction photogrammétrique (SfM)

- [Reconstruction SfM vers COLMAP](tools/sfm/README.md) : production d'un modèle de caméras et de points 3D avec Spirula, COLMAP, Nerfstudio ou HLOC.
- [Masques de segmentation](tools/masks/README.md) : génération et validation des masques utilisés pour le SfM et l'entraînement 3DGS.
- [Mode GRID](tools/grid/README.md) : découpage d'une emprise géoréférencée en dalles indépendantes, avec sélection des images et export d'un splat par dalle.

### Entraînement 3DGS

- [Entraînement](tools/training/README.md) : entraînement d'un bloc avec Spirula ou Nerfstudio/Splatfacto.
- [Composants partagés et pipeline images](tools/libs/README.md) : fonctions communes, configuration, reprise, traitement des blocs et orchestration locale ou Slurm.

### Export et post-traitement

- [Export, filtrage et fusion](tools/export/README.md) : export des résultats, nettoyage des splats, filtrage spatial et fusion de blocs déjà alignés.
- [Conversion en 3D Tiles](tools/export/export_3dtiles.md) : conversion des splats vers le format 3D Tiles.

### Visualisation

- [Viewer web](tools/viewer/README.md) : visualisation des fichiers `.splat`, `.ply`, `.sog`, `.ksplat`, des modèles COLMAP, des trajectoires GPS, des nuages LiDAR, des données CityJSON et des couches GeoJSON ou GeoPackage.
- [Visualiseur 3D Tiles](tools/viewer/README.md#3d-tiles-avec-fond-openstreetmap) : affichage des tilesets avec CesiumJS et un fond OpenStreetMap.

### Outils complémentaires et maintenance

- [Post-traitement LiDAR](tools/legacy/lidar/README.md) : recalage et nettoyage de splats à partir de nuages LAS/LAZ.
- [Installation de Spirula Studio et SAM 3](install/spirula/README.md) : compilation de Spirula et installation du backend natif utilisé notamment pour les masques.
- [Environnements Slurm IGN](environment/ign.slurm/README.md) : environnements Conda séparés pour le pipeline et les dépendances PDAL.
- [Notebook vidéo Colab T4](environment/google.colab/README.md) : exécution du pipeline vidéo dans Google Colab.

Les scripts de lancement des pipelines et leur configuration sont décrits dans le [README des scripts](scripts/README.md).

## 5. Exemples

Des exemples de commandes sont regroupés dans le [README des exemples](examples/README.md).


## 6. Tests

Les tests Python sont regroupés dans `tests/`, avec une organisation en miroir des répertoires `tools/`, `environment/` et `install/`.

Les tests disponibles et les modalités d'exécution sont détaillés dans le [README des tests](tests/README.md).
