# Note de contexte Copilot — colmap_to_gs

## Message à copier pour une nouvelle session

```text
On va travailler sur NicoIGN/colmap_to_gs (photos, vidéos ou Panoramax → 3DGS), branche review_copilot.
Pour commencer :
1. git pull sur review_copilot.
2. Lire copilot/CONTEXT.md.
3. Activer ~/.venvs/colmap_to_gs avant tout test (sinon les échecs ne sont pas une régression).
4. Chemins : utiliser $GIT_ROOT/... ou $DATA_ROOT/..., jamais absolus. Exemples : examples/ ; paramètres : scripts/helper.sh.
```

À lire en premier au démarrage d'une session. Mettre à jour après chaque changement notable.

## Projet
- Pipeline images/vidéos → 3DGS (SfM HLOC / Spirula / COLMAP / Nerfstudio, entraînement Spirula, export `.splat`).
- Points d'entrée : `scripts/launch_images_to_3dgs.sh`, `scripts/launch_videos_to_3dgs.sh` (`VIDEO`, `NUM_FRAMES` dans la configuration), `scripts/launch_panoramax_to_3dgs.sh`. Chacun prend un `<config.sh>`.
- Config : `config/defaults/*.default.sh` (défauts, chargés en premier) puis `config.sh` utilisateur (a le dernier mot).
- Règle : les valeurs par défaut vivent exclusivement dans les fichiers de défauts (`config/defaults/*.default.sh`, surcharges par pipeline dans `tools/<pipeline>/config.default.sh`). Le code (`.sh`, `.slurm`, `.py`) ne doit jamais porter de valeur par défaut propre : pas de `${VAR:-valeur}` ni de `os.environ.get("VAR", valeur)` ; lire la variable telle quelle (`"${VAR:?}"`, `os.environ["VAR"]`). `${VAR:-}` (vide) reste toléré pour tester une variable optionnelle. Les valeurs dérivées au lancement (ex. `SPIRULA_BIN`, nom du `.splat`) sont les seules exceptions. Les commentaires des défauts alimentent le helper `monparam` : un commentaire précis par paramètre.
- Avant d'ajouter un paramètre, vérifier si les paramètres existants permettent déjà de satisfaire le besoin ; privilégier leur réutilisation et éviter les réglages redondants.
- L'installateur Spirula corrige le script de build amont pour compiler uniquement la cible `spirula` ; une version amont incompatible interrompt l'installation plutôt que de compiler tous les tests.
- Masques Spirula (v2026.12.15) : convention native `0 ignorer, 128 vide, 255 garder` (`train_masks_ternary/`, `masks.json` encoding `gray_0_128_255`) ; plus de `0004` ni `--mask-encoding`. Correctifs restants : `0003` (OpenMP) et `build-target`. Limite ROI : `write_region_masks` amont binarise, donc vide devient garder dans la ROI et ignorer hors ROI ; correctif optionnel désactivé `0004-roi-keep-mask-classes.patch.disabled`.
- Branche de travail : `review_copilot`. Pousser les changements terminés sur la branche (pas de merge direct).
- Avant de continuer, toujours mettre le projet à jour avec `git pull` sur la branche (`review_copilot`).
- Chemins du projet : `$GIT_ROOT/...` ; données et résultats : `$DATA_ROOT/...`. Ne pas utiliser de chemin absolu dans les réponses.

## Structure du dépôt
- `scripts/` : points d'entrée (`launch_images_to_3dgs.sh`, `launch_videos_to_3dgs.sh`, `launch_panoramax_to_3dgs.sh`), paramètres dans `scripts/helper.sh`, scripts locaux dans `scripts/local/`.
- `tools/` : code métier par domaine (sfm, georef, grid, panoramax, export, viewer, libs). `tools/legacy/` (lidar, con_laz_to_orientations) est du code gelé : ne plus lancer ni écrire de tests dessus ; `tests/legacy/` est toujours ignoré par `tests/run_all.sh`.
- `config/defaults/` : défauts par domaine (`*.default.sh`) ; `config/` : configurations utilisateur. L'intégration LiDAR et la méthode `SFM_METHOD=orientations` ont été retirées des pipelines et de `tools/libs` : aucune référence LiDAR dans `tools/libs` ni dans les tests hors `tests/legacy` ; `tools/legacy/lidar/default.sh` documente les défauts legacy mais n'est plus chargé.
- `tests/` : miroir de `tools/` (voir `tests/README.md`).
- Ajouter une clé de configuration : défaut dans `config/defaults/`, validation dans `tools/libs/common.sh` ou `tools/libs/scripts/pipeline_config.sh`, documentation dans `doc/guide_utilisateur.md`.

## Dépendances Python (venv dédié)
Un venv évite l'erreur PEP 668 (`externally-managed-environment`) et les `No module named ...` :

```bash
bash "$GIT_ROOT/copilot/setup_env.sh"           # crée ~/.venvs/colmap_to_gs et installe tout
source ~/.venvs/colmap_to_gs/bin/activate
```

Environnement de référence de l'agent : `copilot/conda_env.yml` (Python 3.12.3, versions épinglées, exporté depuis `~/.venvs/colmap_to_gs`) :

```bash
conda env create --yes --file "$GIT_ROOT/copilot/conda_env.yml"
conda activate colmap_to_gs_copilot
```

Il ne contient pas `pyogrio` (requis par `tools/vector/requirements.txt` et `tests/vector/test_fetch_vector.py`) : `pip install pyogrio` si ce test est lancé.

Paquets utilisés par les tests et le pipeline :
- Tests images/Spirula : `pillow numpy opencv-python-headless tqdm scipy plyfile`
- Lidar / panoramax : `pyproj laspy lazrs` (`tools/legacy/lidar/requirements.txt`, `tools/panoramax/requirements.txt`)
- Tests `tests/legacy/lidar/*` (hors suite par défaut) : `laspy` et `lazrs` sont requis (absents du venv gsplat) ; sans eux, échec `No module named 'laspy'`, ce n'est pas un bug du code : `pip install laspy lazrs`.
- HLOC / COLMAP : `pycolmap>=4.2` (`tools/legacy/lidar/requirements-colmap.txt`)

Sans `numpy`, `scipy`, `plyfile`, `cv2`, `PIL`, `tqdm`, `pyproj` : les suites et scripts échouent avec `ModuleNotFoundError`, ce ne sont pas des bugs du code. Vérifier d'abord : `python -c "import numpy, scipy, plyfile, tqdm, cv2, PIL"`.

### pyproj (projections CRS)
- Rôle : conversions WGS84 ↔ projection (Lambert-93 EPSG:2154 par défaut, ou CRS GRID/Panoramax). Import `from pyproj import Transformer`, parfois `CRS`, `Geod`, `ProjError`.
- Utilisé par : `tools/georef/georef_gps.py` et `tools/vector/positions_to_geojson.py`, `tools/sfm/spirula/gps_to_metric_positions.py` (ENU), `tools/georef/georef_colmap_from_gpx.py` (import tardif), `tools/grid/grid_tiles.py` (emprises GRID), `tools/export/filter_splat_by_bbox.py` (clip), `tools/panoramax/download.py` et `sfm_filter_matches_gps.py`, `tools/legacy/lidar/*`, `tools/vector/fetch_vector.py`, `tools/prepare/prepare_image_info.py`.
- Version : `pyproj>=3.4,<4` (`tools/panoramax/requirements.txt`) ; `pyproj==3.8.0` dans `copilot/conda_env.yml`.
- Pièges : les modules qui l'importent en tête (ex. `tools/grid/grid_tiles.py`, `tools/sfm/spirula/gps_to_metric_positions.py`) échouent dès l'import si `pyproj` manque, même pour une commande qui n'en a pas besoin à l'exécution. Les imports tardifs (`georef_colmap_from_gpx.py`, `tools/legacy/lidar/pipeline_options.py`) ne l'exigent que pour leur option.
- Ordre des axes : `Transformer.from_crs(..., always_xy=True)` donne (lon, lat) → (x, y). Sans `always_xy`, EPSG:4326 est lu en (lat, lon) et les points tombent au mauvais endroit.
- Vérification : `python -c "import pyproj; print(pyproj.__version__)"` dans `~/.venvs/colmap_to_gs`.

## Mode grille (`--grid`)
- Variables `GRID_*` dans `config/defaults/grid.default.sh` : `GRID_BBOX` (requis, `xmin,ymin,xmax,ymax` dans `GEOREF_CRS`), `GRID_TILE_SIZE`, `GRID_OVERLAP` (0), `GRID_MARGIN` (0, seul le résultat dans la dalle est exporté), `GRID_POSITIONS` (mode images, prioritaire sur les GPS EXIF), `GRID_OUTPUT_DIR` (vide = `$OUTPUT_DIR/grid`). `GEOREF_CRS` (`EPSG:2154`) est commun à la grille et au mode sans grille.
- Le découpage nominal utilise `GRID_TILE_SIZE` ; `GRID_OVERLAP` étend chaque dalle vers chaque voisine, soit le double en zone commune, sans dépasser `GRID_BBOX`. Un ancien découpage incompatible avec des dalles existantes exige un nouveau `GRID_OUTPUT_DIR`.
- Les paramètres `PANORAMAX_*` sont refusés par le pipeline images. Hors grille, `BBOX` sélectionne les images géolocalisées, avec une marge `BBOX_MARGIN` optionnelle. En grille, `BBOX` est interdit dans la configuration utilisateur ; les dalles Panoramax reçoivent leur propre `BBOX`.
- `tiles.geojson` indique explicitement le CRS de ses géométries : EPSG:4326 par défaut (longitude, latitude), distinct de `epsg_native` (`GEOREF_CRS`) ; `--out-crs` permet un autre CRS de sortie via `grid_tiles.py`. `tiles_grid_crs.geojson` contient les mêmes dalles dans `GEOREF_CRS`.
- Grille : `BBOX` est refusé pour les deux pipelines même s'il est vide ; `GRID_BBOX` est requis. Panoramax refuse aussi `GRID_POSITIONS` et calcule `BBOX` par tuile dans `grid_run.sh`.
- Images : `--grid --merge-only` reprend uniquement la fusion, les métadonnées et la découpe des splats existants, sans entraînement (local ou Slurm ; incompatible avec `--redo`). La fusion multi-modèles écrit les métadonnées du parent à partir du premier modèle, après vérification du repère commun.
- Chaque dalle publie `splats/<dalle>.pipeline_report.json` : consolidation des rapports du pipeline et des sous-modèles, avant nettoyage, sans doublons d'exécution. Sur une dalle déjà exportée, récupérer aussi les rapports archivés par nettoyage, sans recalcul.
- `tools/export/summarize_pipeline_reports.py` regroupe les durées en prétraitement, masques, SfM, entraînement et post-traitement, sans additionner les chevauchements parent-enfant. Les anciennes phases combinées restent non ventilées (masques/SfM ou sélection/SfM sans masques) ; les nouvelles les mesurent séparément.
- Arrêt : Ctrl+C tue les sous-jobs locaux (un groupe de processus par worker, `grid_run.sh`). En Slurm, annuler la job array `grid-<source>` et le job `grid-prep` avec `scancel`.

## Géoréférencement GPX
- `GEOREF_GPX_FILE` n'a plus de pipeline propre : `tools/georef/gpx_to_positions.py` (appariement trajectoire caméras/trace par la forme, via `georef_colmap_from_gpx.py`) écrit `georef/gpx_positions.txt` (format `SFM_SP_POSITIONS`), puis `georef_gps.py --mode align` produit `georef/0`, comme le mode EXIF. Les réglages `GEOREF_POSITIONS_*` ne s'appliquent pas au GPX. Doc : `tools/libs/README.md` (« Recalage sur une trajectoire GPS »).
- Tests : `tests/georef/test_georeference.py`. Les tests `tests/libs/test_pipeline.py` avec ROI sparse (`TRAIN_SP_ROI_SPARSE_DILATE`) échouent déjà sans cette modification (blocs factices tronqués). Sur macOS, lancer avec `TMPDIR` en chemin réel (`/private/var/...`) et un `tests/__init__.py` temporaire si un paquet `tests` externe masque le dépôt.

## Viewer (`tools/viewer`)
- Les options d'opacité toits/façades et de masquage des façades proches des splats apparaissent uniquement tant qu'une couche CityJSON est chargée.
- Déposer un dossier de splats charge ses scènes récursivement ; `metadata.json` est hérité du dossier parent le plus proche, avec priorité aux métadonnées propres au splat. La collecte conserve le Blob natif pour l'importeur.
- L'analyse du dossier donne priorité aux formats `.splat`, `.sog` et `.ksplat`, même en présence de modèles COLMAP intermédiaires (grille). Un dossier COLMAP avec seulement des PLY reste importé comme COLMAP.
- Tests Node (pas `unittest`) : `cd tools/viewer && node --test tests/test_*.mjs`.
- Prérequis : `georef.js` importe `proj4` sans `package.json`. Installer `proj4` hors dépôt (`npm i --prefix /tmp/proj4mod proj4`), puis lier `tools/viewer/node_modules` vers `/tmp/proj4mod/node_modules` et supprimer le lien après les tests.
- Syntaxe seule : `node --check html/viewer/colmap.js`.
- Sparse COLMAP géoréférencé (ENU local) : posé dans le repère de la vue par `layerPlacement` + `createEnuFrame` (`app.js`, `colmap.js` `applyRootPlacement`), comme le LAZ. Ne pas le poser en identité : la grille Lambert-93 diverge de l'ENU (convergence ~0,48° à Paris, ~8 mm par mètre de l'origine GPX).
- Caméras COLMAP : le modèle `17` (`EQUIRECTANGULAR`, 2 paramètres `width, height`) est écrit par `tools/sfm/colmap_split_blocks.py` et lu par `html/viewer/colmap.js`. Garder les deux synchronisés.
- Les tests ne vérifient pas le rendu réel. Pour une modif visuelle, lancer le viewer dans un navigateur avant de conclure.

## Densification MVS (`SFM_MVS_DENSIFY`, défaut `false`)
- Clés : `SFM_MVS_DENSIFY`, `SFM_MVS_MAX_IMAGE_SIZE` (2000), `SFM_MVS_GPU_INDEX` (0) dans `config/defaults/sfm.default.sh`.
- Script : `tools/sfm/colmap/mvs_densify.py` (image_undistorter, patch_match_stereo, stereo_fusion). Nécessite un COLMAP compilé avec CUDA : à lancer sur Slurm, pas sur Mac.
- Étape optionnelle `mvs_stage` (`tools/sfm/mvs_stage.sh`), appelée par `scripts/local/images_to_3dgs.sh` après le SfM et avant le géoréférencement. Le modèle dense `sfm/mvs/sparse/0` devient le modèle source du géoréférencement (GPX compris, via `GEOREF_SPARSE_DIR`), du filtrage, du découpage et de l'entraînement.
- Les points denses reprennent le track du point sparse le plus proche (scipy `cKDTree`), pour que le découpage par tracks fonctionne. Approximatif si `SPLIT_NUM_BLOCKS > 1`.
- Format `points3D.bin` : lecteur/écrivain dans `mvs_densify.py` (`read_points3d`, `write_points3d`). Tracks = tableau `(k, 2)` uint32 `(image_id, point2D_idx)`.

## Pièges généraux
- Commits : exclure les `.pyc` (suivis dans le dépôt, modifiés à chaque lancement de tests ; ne restaurer que les fichiers de ses propres tests). Ajouter les fichiers par chemin explicite (`git add <fichiers>`), jamais `git add -A` ni `git add .`.
- `SFM_FILTER_DENSITY` est basé sur les tracks ; combinaison avec MVS non testée.
- Le `density_report.json` contient `bbox_clean.min/max` des points conservés dans leur repère sparse ; le nettoyage de fin archive ce rapport.
- Pour l'export Spirula à un bloc avec filtrage de densité, passer explicitement `sparse_clean/points3D.bin` à la BBOX.
- `colmap_split_blocks.py` ignore ou refuse les points sans track.
- `resume.py` valide le sparse et doit être appelé après chaque modification de `sparse/0`.

## Lancer les tests
Depuis la racine du dépôt, venv activé. Avant de lancer les suites, vérifier les imports :

```bash
python -c "import numpy, scipy, plyfile, tqdm, cv2, PIL, pyproj, laspy" && echo "imports OK"
```

Tous les tests sont dans `tests/`, en miroir de `tools/` : `tests/<domaine>/test_X.py` teste `tools/<domaine>/X.py` (voir `tests/README.md`).

```bash
PYTHON_BIN=python tests/run_all.sh                 # tout, séquentiel
PYTHON_BIN=python tests/run_all.sh --phase masks   # une phase (tests/masks)
PYTHONPATH=. python -m unittest tests.libs.test_pipeline   # ciblé, environ 25 min en entier (ajouter -k <nom> pour filtrer)
python -m unittest discover -s tests/panoramax -p 'test_*.py'   # panoramax
python -m unittest discover -s tests/masks -p 'test_*.py'       # masques
```

## Validation de configuration
- `MASKS_IMAGE` est un masque commun (0 masqué, toute valeur non nulle gardée, sorties 0/255), appliqué au SfM et à l'entraînement même sans segmentation ; dimensions brutes identiques à chaque image, contenu inclus dans les signatures de masques.
- `TRAIN_SP_SPLATS_PER_IMAGE` est appliqué aux images enregistrées de chaque bloc Spirula (images, grille et Panoramax) via `tools/training/splat_budget.py` ; plafond = min(TRAIN_SP_CAP_MAX, effectif × valeur).
- `PIPELINE_CLEANUP_ON_SUCCESS=false` par défaut. Après succès, supprimer seulement les intermédiaires connus, sans suivre les liens, en protégeant entrées et ressources partagées ; archiver les logs. Différer le nettoyage des sous-modèles jusqu'à la fusion parent, et des dalles jusqu'au clip. Les téléchargements Panoramax/LiDAR restent des entrées conservées.
- `validate_sfm_geometry_config` (`tools/libs/scripts/pipeline_config.sh`) et `validate_config` (`tools/libs/common.sh`).
- Les `SFM_SP_*` ont toujours une valeur par défaut (`config/defaults/sfm.default.sh`) : ne jamais les contrôler comme « absentes » pour un autre backend.
- Vérification sans calcul : `bash "$GIT_ROOT/tools/panoramax/validate_config.sh" config.sh slurm`.

## Documentation (README et `doc/`)
- Structure obligatoire, dans cet ordre : d'abord l'objectif de l'outil, du script ou du pipeline (une ou deux phrases, puis le pipeline ou le flux en bref), ensuite les entrées et sorties, la configuration, le fonctionnement interne et les notes. Les détails vont dans des sous-sections (`###`) après l'objectif, jamais avant.
- Ne pas éparpiller une même notion (ex. paramètres de téléchargement) sur plusieurs sections : une section la décrit en entier, les autres renvoient vers elle.
- Ne pas dupliquer : si une information existe déjà dans `doc/`, `examples/` ou le README d'un autre outil, mettre un lien relatif vers l'ancre existante au lieu de la recopier. Exemples : `doc/guide_utilisateur.md`, `examples/pipelines.md`, `doc/lancement_bash_slurm.md`.
- Les commandes exécutables vont dans `examples/*.md`, pas dans les README d'outils.
- Après une modification : vérifier que les liens et ancres existent, et que les blocs de code sont équilibrés.

## Annexe macOS : HLOC et OpenMP
- HLOC s'installe avec `install/colmap/install-hloc.sh` (contraintes : torch/torchvision figés, `numpy<2`, pins dans `environment/macos/conda_env.yml`). Ne pas installer hloc à la main avec pip : il réécrit numpy/torch et casse les imports (`torchvision::nms`, numpy 2.x).
- LiDAR macOS : même env PDAL que Slurm, défini par `environment/ign.slurm/pdal_env.yml`. Créer une fois : `conda env create --yes --name lidar-pdal --file $GIT_ROOT/environment/ign.slurm/pdal_env.yml`, puis `conda activate lidar-pdal` et lancer `python $GIT_ROOT/tools/legacy/lidar/fetch_ign_lidar.py ...`. `tools/legacy/lidar/pdal_runtime.py` crée aussi cet env automatiquement dans `~/.cache/colmap_to_gs/lidar-pdal` pour les sous-processus PDAL.
- macOS : plusieurs `libomp.dylib` (torch, pycolmap, conda) provoquent un SIGSEGV dans `hloc_reconstruct.py`. Correctif : `bash environment/macos/fix-libomp.sh` remplace les `*/.dylibs/libomp*.dylib` pip par des liens vers `$CONDA_PREFIX/lib/libomp.dylib` (appelé par `install-hloc.sh`). `KMP_DUPLICATE_LIB_OK` ne fait que masquer le problème. Un venv ou un conteneur ne règle rien : hloc importe torch et pycolmap dans le même processus.
- HLOC ne sélectionne que `cuda` ou `cpu` (jamais `mps`). Les runs Mac sont donc CPU. Pour le GPU, passer par Slurm (`scripts/launch_videos_to_3dgs.sh CONFIG`, variables `SLURM_*`).
- Vérifier le backend réel : `python -c "import torch; print(torch.cuda.is_available(), torch.backends.mps.is_available())"`.

## Annexe Bash : `set -u` et tableaux vides
Le bash 3.2 de macOS échoue sur `"${arr[@]}"` quand `arr` est vide (`unbound variable`). Utiliser `${arr[@]+"${arr[@]}"}`. Cas présents : `videos_to_3dgs.sh`, `tools/sfm/backends/*.sh`.

## Conventions
- CRS : un seul paramètre `GEOREF_CRS`, normalisé en `EPSG:<code>` (`normalize_crs` dans `tools/libs/scripts/pipeline_config.sh`, `tools/libs/python/crs.py`). Entrée acceptée : `2154`, `epsg:2154`, `EPSG:2154`. Les scripts reçoivent `--crs` (même formats) ; les JSON de sortie gardent `epsg` entier.
- Commits : message en anglais, trailer `Co-authored-by: copilot-swe-agent[bot] <198982749+Copilot@users.noreply.github.com>`.
- Terminologie : écrire CRS (et non SCR) dans le code, la doc et les messages.
- Commentaires de code : seulement si nécessaires. Messages utilisateur et logs en français.
- Avant un commit : lancer les tests du domaine modifié.
- Une correction = tests ciblés qui échouent sans le correctif.
