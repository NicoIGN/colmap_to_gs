# Mode GRID : dalles géoréférencées

`grid_tiles.py` découpe une zone géoréférencée en dalles et choisit les images
de chacune. C'est un outil de géométrie : il ne lance aucun calcul. L'ordonnancement
(boucle sur les dalles, jobs Slurm en array, dépendances, fusion) est fait par
[`tools/libs/scripts/grid_run.sh`](../libs/scripts/grid_run.sh), qui appelle ce script.

Le mode s'active avec `--grid` sur les pipelines images et Panoramax. Ce fichier est
la référence du mode ; les autres documents s'y réfèrent.

Le mode GRID découpe une emprise géoréférencée en dalles. Chaque dalle est un calcul
indépendant (Panoramax ou images avec GPS EXIF), calculé avec une marge, puis clippé à
l'emprise de la dalle. Chaque dalle produit son splat dans `GRID_OUTPUT_DIR/splats/`.
Il n'y a pas d'export fusionné.

## Contraintes vérifiées avant calcul


- `SPLIT_NUM_BLOCKS=1` : un bloc par modèle COLMAP de chaque dalle ; une dalle peut contenir plusieurs modèles représentatifs.
- `NUM_CPUS x NUM_GPUS <= 128`.
- `BBOX` est interdit, même vide : utiliser `GRID_BBOX` avec `GEOREF_CRS`.
- Images : les paramètres `PANORAMAX_*` sont interdits. La sélection utilise `GRID_POSITIONS`
  (WGS84, lignes `nom_image lat lon [alt]`) s'il est fourni, sinon `SFM_SP_POSITIONS`
  s'il est fourni, sinon les GPS EXIF. Avec `GRID_POSITIONS` ou les EXIF, une image sans
  position déclenche une erreur ; avec les positions métriques, elle est ignorée.
- Panoramax : les positions viennent toujours de l'EXIF. `GRID_POSITIONS` et un
  `SFM_SP_POSITIONS` global sont refusés en mode panoramax, car la liste d'images d'une
  dalle n'est connue qu'au moment du téléchargement.

## Configuration et lancement

Variables : voir [Variables `GRID_*`](#variables-grid_) ci-dessous. Exemple de configuration (uniquement les surcharges) :

```bash
cat > "$DATA_ROOT/config-grid.sh" <<'EOF'
#!/usr/bin/env bash
GRID_BBOX="651000,6861000,653000,6863000"
GEOREF_CRS="EPSG:2154"
GRID_TILE_SIZE="500"
GRID_OVERLAP="20"
GRID_MARGIN="30"
OUTPUT_DIR="/chemin/sortie"
NUM_CPUS="4"
NUM_GPUS="2"
EOF
```

La source est choisie par le lanceur, pas par la configuration :

- Panoramax : `launch_panoramax_to_3dgs.sh CONFIG --grid`
- Images : `launch_images_to_3dgs.sh CONFIG --grid`, avec `SFM_IMAGES_DIR="/chemin/photos"` dans
  la configuration. Les positions peuvent venir d'un fichier externe :
  `GRID_POSITIONS="/chemin/positions.txt"` (lignes `nom_image lat lon [alt]`, WGS84)
  ou `SFM_SP_POSITIONS="/chemin/positions_metriques.txt"` (ENU).

Vérifier le découpage sans calcul :

```bash
bash "$GIT_ROOT/scripts/launch_panoramax_to_3dgs.sh" "$DATA_ROOT/config-grid.sh" --grid --plan-only
```

Lancer les calculs :

```bash
bash "$GIT_ROOT/scripts/launch_panoramax_to_3dgs.sh" "$DATA_ROOT/config-grid.sh" --grid          # local, bloquant
bash "$GIT_ROOT/scripts/launch_panoramax_to_3dgs.sh" "$DATA_ROOT/config-grid.sh" --grid --slurm  # job Slurm
```

`--slurm` soumet un job tableau Slurm : une tâche par dalle (`gpu:1`, `NUM_CPUS` CPU), au plus
`NUM_GPUS` tâches simultanées. Les listes d'images par dalle sont calculées à la soumission ; chaque
tâche relance le lanceur avec `--tile <identifiant>` (ex. `tile_009_008`). `--tile` est répétable pour ne calculer que certaines dalles (une tâche par dalle demandée). Il exige `SLURM_PARTITION`, `SLURM_MEMORY` et `SLURM_TIME_LIMIT` renseignés.
Progression : `GRID_OUTPUT_DIR/logs/grid.log` ; logs par dalle : `GRID_OUTPUT_DIR/work/<dalle>/tile.log`.

Une configuration qui contient des `GRID_*` est refusée par les lanceurs sans `--grid` et par
les scripts `local/images_to_3dgs.sh` / `local/panoramax_to_3dgs.sh`. Le contrôle lit le fichier de
configuration : des `GRID_*` définis dans un fichier sourcé ne sont pas détectés.

## Sorties

Dans `GRID_OUTPUT_DIR` (défaut `OUTPUT_DIR/grid`) :

- `manifest.json` : emprises de chaque dalle (`core` exporté, `compute` calculé).
- `tiles.geojson` : emprises `core` des dalles, dans le CRS `--out-crs` de `grid_tiles.py plan` (défaut EPSG:4326 ; ex. `--out-crs 2154` pour Lambert 93) (propriétés `id`, `row`, `col`, `epsg_native`, `core_native`, et `image_count` si `plan` reçoit `--global-metric` ou `--images`), à charger dans un SIG.
- `positions.geojson` : (si `plan` reçoit `--positions` ou `--global-metric`) points des images, dans le même `--out-crs` que `tiles.geojson` ; propriétés `name` et `tiles` (ids des dalles de `compute` qui contiennent le point).
- `splats/<dalle>.splat` : résultat clippé à l'emprise `core`.
- `colmap/<base>_<dalle>/` : sparse d'initialisation de chaque dalle (`cameras.bin`, `images.bin`, `points3D.bin`, noms COLMAP d'origine, et `gauge.txt`), celui des blocs réellement entraînés.
- `splats/<dalle>.pipeline_report.json` : durées du pipeline et des sous-modèles, métriques de convergence par bloc entraîné ([détail](../libs/python/PIPELINE_REPORT.md)).
- `logs/<dalle>.log` et `logs/failed.txt` en cas d'échec.
- `work/<dalle>/` : calcul intermédiaire, avec `tile.conf` et les liens d'images en mode images.
  En mode images, `work/<dalle>/images/` contient des liens symboliques vers les photos d'origine
  (aucune copie).
- `work/<dalle>/metric_positions.txt` (mode images avec positions) : fichier `SFM_SP_POSITIONS`
  propre à la dalle, passé au backend Spirula via `tile.conf`. Seules les images de la dalle y figurent.
  Avec `GRID_POSITIONS`, son origine est le centre de la dalle ; avec un fichier métrique global,
  l'origine de celui-ci est conservée.

Les dalles déjà présentes dans `splats/` sont ignorées. `--redo` les recalcule : il
est transmis à la phase `all` de chaque dalle, qui supprime SfM, blocs et
entraînement (masques conservés) avant de tout refaire. Avec `--tile <id>`, seule
cette dalle est refaite. Mode images uniquement : le pipeline Panoramax refuse `--redo`
avec la phase `all`.

## Règles de découpage


- La grille nominale utilise `GRID_TILE_SIZE` ; les dernières dalles peuvent être plus petites.
- Chaque dalle est étendue de `GRID_OVERLAP` vers chaque voisine, sans dépasser `GRID_BBOX`. Deux dalles voisines partagent donc `2 × GRID_OVERLAP`.
- La marge `GRID_MARGIN` élargit le calcul ; seul le splat à l'intérieur de la dalle est gardé.
- Le clip utilise `filter_splat_by_bbox.py` : un splat est gardé si son support est dans la dalle.
  Un recouvrement supérieur à quelques tailles de splat évite les trous aux bords.
- Une dalle sans image (mode images) est ignorée avec un avertissement.
- Si un découpage existant avec des dalles calculées ou en cours ne correspond plus, le pipeline refuse de le remplacer : utiliser un nouveau `GRID_OUTPUT_DIR`.

## Parallélisme

 `NUM_GPUS` workers. Le worker `w` utilise `CUDA_VISIBLE_DEVICES=w` et traite les dalles
d'indice `i` avec `i % NUM_GPUS = w`. Chaque dalle tourne sur un GPU et `NUM_CPUS` CPU.

## Raccorder les dalles (post-traitement)

Hors pipeline : après le GRID, `adjust_tile_seams.py` compare les poses des images communes à deux dalles
(marge de calcul) et corrige chaque dalle par moindres carrés robustes (Huber), avec un rappel faible vers sa
position géoréférencée d'origine :

```bash
python "$GIT_ROOT/tools/georef/adjust_tile_seams.py" \
  --splats "$GRID_OUTPUT_DIR/splats" --colmap "$GRID_OUTPUT_DIR/colmap" \
  --output "$GRID_OUTPUT_DIR/splats_raccordes" --crs EPSG:2154
```

`--model translation` (défaut) applique une translation par dalle ; `similarity` ajoute un lacet et une échelle
autour du centre de la dalle ; `rigid` ajoute une rotation 3D complète (tangage et roulis compris, sans échelle) pour une
dalle basculée. Pour `rigid`, il faut des images communes non alignées : sur une rue droite, la rotation autour de la
rue n'est pas observable et reste rappelée vers 0 (poids `--anchor-weight`). Sortie : splats corrigés avec leur `.metadata.json` (bloc `seam_adjustment`) et
`seam_report.json` (écarts XY/Z avant et après, par paire de dalles).

## Terminer l'export sans relancer l'entraînement (images)

Après un échec de fusion ou de découpe, conserver la configuration et les workspaces,
puis lancer :

```bash
bash "$GIT_ROOT/scripts/launch_images_to_3dgs.sh" "$DATA_ROOT/config-grid.sh" --grid --merge-only
```

`--merge-only` ne lance ni préparation SfM, ni masques, ni entraînement. Il fusionne les
splats existants, génère les métadonnées du résultat et découpe les dalles. Les dalles déjà
exportées sont ignorées ; si un splat nécessaire manque, la dalle échoue sans réentraîner.
Cette option peut se combiner avec `--slurm`, mais pas avec `--redo`, et ne concerne que les images.

## Variables `GRID_*`

Variables `GRID_*` de [`config/defaults/grid.default.sh`](../../config/defaults/grid.default.sh) :

| Variable | Rôle |
|---|---|
| `GRID_BBOX` | Obligatoire : `xmin,ymin,xmax,ymax` dans `GEOREF_CRS` (mètres, défaut `EPSG:2154`). |
| `GRID_TILE_SIZE` | Côté nominal d'une dalle. |
| `GRID_OVERLAP` | Défaut `0`. Étend chaque dalle vers chaque voisine ; deux dalles voisines partagent donc 2 × `GRID_OVERLAP`. Jamais au-delà de `GRID_BBOX`. |
| `GRID_MARGIN` | Défaut `0`. Marge de calcul autour de la dalle ; seul le splat clippé sur la dalle est exporté. |
| `GRID_POSITIONS` | Images uniquement : fichier de positions, prioritaire sur les GPS EXIF. |
| `GRID_OUTPUT_DIR` | Vide = `$OUTPUT_DIR/grid`. |

`BBOX` est interdit en mode grille, même vide. Panoramax refuse `GRID_POSITIONS`
et calcule la `BBOX` de chaque dalle.

## Emprises

- `core` : dalle nominale étendue de `GRID_OVERLAP`, bornée par `GRID_BBOX`. C'est l'emprise exportée.
- `compute` : `core` + `GRID_MARGIN`. Elle sert à sélectionner les images.

Un découpage incompatible avec des dalles déjà présentes est refusé
(`--protect-existing`) : choisir un nouveau `GRID_OUTPUT_DIR`.

## Sous-commandes

```bash
python3 tools/grid/grid_tiles.py plan --bbox XMIN,YMIN,XMAX,YMAX --crs EPSG:2154 \
  --tile-size 500 --overlap 20 --margin 10 --output grid/manifest.json
python3 tools/grid/grid_tiles.py tiles --manifest grid/manifest.json
python3 tools/grid/grid_tiles.py select-images --manifest grid/manifest.json \
  --images images/ --output-dir grid/tiles [--positions positions.txt]
```

- `plan` écrit `manifest.json` (dalles, emprises `core` et `compute`),
  `tiles.geojson` (emprises `core`, en EPSG:4326 par défaut ; `--out-crs` pour un
  autre CRS) et `tiles_grid_crs.geojson` (mêmes dalles dans `GEOREF_CRS`).
  Avec `--images` (ou `--global-metric`), il ajoute `image_count` à chaque dalle.
- `tiles` liste les dalles en TSV pour le pilote shell (une ligne par tâche d'array Slurm).
- `select-images` crée, pour chaque dalle, des liens symboliques vers les images dont
  la position (`--positions`, sinon GPS EXIF) est dans l'emprise `compute`, et écrit
  les positions métriques de la dalle.

## Arrêt

Ctrl+C tue les sous-jobs locaux (un groupe de processus par worker). En Slurm,
annuler la job array `grid-<source>` et le job `grid-prep` avec `scancel`.

## Tests

`tests/grid/` : `test_grid_tiles.py` (géométrie, sélection) et `test_grid_config.py`
(configuration et pipelines).
