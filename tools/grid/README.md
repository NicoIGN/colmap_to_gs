# Mode grille : planification des dalles

`grid_tiles.py` découpe une zone géoréférencée en dalles et choisit les images
de chacune. C'est un outil de géométrie : il ne lance aucun calcul. L'ordonnancement
(boucle sur les dalles, jobs Slurm en array, dépendances, fusion) est fait par
[`tools/libs/scripts/grid_run.sh`](../libs/scripts/grid_run.sh), qui appelle ce script.

Le mode s'active avec `--grid` sur les pipelines images et Panoramax
(voir [le guide utilisateur](../../doc/guide_utilisateur.md) et
[l'exemple grille](../../examples/grid.md)).

## Configuration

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

## Sorties par dalle

Chaque dalle publie `splats/<dalle>.pipeline_report.json` (rapports consolidés du
pipeline et des sous-modèles). `--grid --merge-only` reprend uniquement la fusion, les
métadonnées et la découpe des splats existants, sans entraînement.

## Arrêt

Ctrl+C tue les sous-jobs locaux (un groupe de processus par worker). En Slurm,
annuler la job array `grid-<source>` et le job `grid-prep` avec `scancel`.

## Tests

`tests/grid/` : `test_grid_tiles.py` (géométrie, sélection) et `test_grid_config.py`
(configuration et pipelines).
