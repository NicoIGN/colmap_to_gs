# COLMAP to Gaussian Splats

Ce projet regroupe les outils nécessaires pour produire des scènes 3D en *Gaussian Splatting* (3DGS) à partir de vidéos, de photographies ou de flux d'images issus des services [Panoramax](https://panoramax.fr). Il couvre quatre grandes étapes :

- **La photogrammétrie (SfM)** : reconstruction des caméras et du nuage de points 3D avec HLOC, COLMAP ou Spirula.
- **L'entraînement 3DGS** : génération et optimisation des gaussiennes avec Nerfstudio (Splatfacto) ou Spirula.
- **L'export et le géoréférencement** : production de fichiers `.splat`, `.ply` ou 3D Tiles, avec possibilité de géoréférencer les scènes à partir des coordonnées GPS des images (EXIF), d'une trajectoire GPS au format GPX ou de fichiers externes de positions.
- **La visualisation 3D** : un viewer web affiche les splats alignés avec des données externes : nuages LiDAR, bâtiments CityJSON (roofer), couches GeoJSON ou GeoPackage, et données COLMAP.

```text
Images → reconstruction des caméras et points 3D → entraînement 3DGS → export → visualisation
```

## 1. Le Gaussian Splatting (3DGS)

Le Gaussian Splatting est une technique de représentation et de rendu de scènes 3D à partir d'un ensemble de gaussiennes tridimensionnelles optimisées à partir de photographies.

Pour une présentation de son principe, de son fonctionnement, de ses avantages et de ses limitations, consultez la [documentation dédiée au Gaussian Splatting](doc/gaussian_splatting.md).


## 2. Pipelines principaux

Le projet propose 3 pipelines complets : à partir d'une vidéo, d'un dossier d'images ou d'un flux Panoramax, ils calculent un modèle 3D Gaussian Splatting. Des informations de positionnement des images permettent de le géoréférencer. Chaque pipeline existe en version exécutable sur la machine courante et en version lançable sur un serveur Slurm. Le résultat est un fichier `.splat` accompagné d'un fichier JSON de métadonnées.

> **Pour bien démarrer, consultez le [guide utilisateur](doc/guide_utilisateur.md)** : il aide à choisir le parcours, le moteur d'entraînement et le pipeline adaptés à votre point de départ.

Exemples de lancement, sans Slurm (exécution sur la machine courante) :

```bash
bash scripts/launch_images_to_3dgs.sh /chemin/config_image.sh
bash scripts/launch_videos_to_3dgs.sh /chemin/config_video.sh
bash scripts/launch_panoramax_to_3dgs.sh /chemin/config_panoramax.sh
```

Avec `--slurm`, le même lanceur soumet le calcul à Slurm, depuis le nœud de connexion. Voir le [guide Bash / Slurm](doc/lancement_bash_slurm.md) et [les exemples de configuration](scripts/README.md).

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

Les exemples de commandes sont regroupés dans le [README des exemples](examples/README.md).

Ils couvrent notamment :

- le lancement des pipelines images, vidéo et Panoramax ;
- l'exécution locale ou la soumission des calculs sur Slurm ;
- le téléchargement de données Panoramax par emprise ;
- la préparation d'images et la reconstruction COLMAP ;
- le traitement de données LiDAR ;
- le mode GRID et la production de dalles géoréférencées ;
- le post-traitement et la visualisation des résultats ;
- le diagnostic du filtre de densité du modèle sparse.

Pour les commandes de lancement et les paramètres des pipelines, consulter également le [README des scripts](scripts/README.md).

## 6. Tests

Les tests Python sont regroupés dans `tests/`, avec une organisation en miroir des répertoires `tools/`, `environment/` et `install/`.

Depuis la racine du dépôt, après activation de l'environnement Python du projet :

```bash
# Exécuter tous les tests, séquentiellement
PYTHON_BIN=python tests/run_all.sh

# Exécuter les tests d'une phase (correspondant à un sous-dossier de tests/)
PYTHON_BIN=python tests/run_all.sh --phase masks

# Exécuter un test ciblé
python tests/libs/test_pipeline.py -k <nom>
```

Les tests disponibles et les modalités d'exécution sont détaillés dans le [README des tests](tests/README.md).
