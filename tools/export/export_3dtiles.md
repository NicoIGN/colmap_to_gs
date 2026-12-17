# `.splat` vers 3D Tiles

[Retour à la documentation générale](../../doc/guide_utilisateur.md)

## 1. Objectif

Convertir un `.splat` local géoréférencé, ou un dossier de dalles `.splat` (avec leur `metadata.json`), en tileset 3D Tiles 1.1 contenant des Gaussian Splats.

Exemple d’invocation :

```bash
python3 tools/export/export_3dtiles.py \
  --input /chemin/vers/scene.splat \
  --georef-summary /chemin/vers/georef_summary.json \
  --output-dir /chemin/vers/scene_tiles \
  --no-open-inspector
```

Le convertisseur externe [`3dgs-ply-3dtiles-converter`](https://github.com/razor-ai/3dgs-ply-3dtiles-converter) construit les LOD et compresse le contenu des tuiles en SPZ.

## 2. Entrées et sorties

Cette première version vise les `.splat` produits par [`tools/export/export_ply.py`](../export/README.md) après le géoréférencement de [`tools/georef/georef_gps.py`](../georef/). Les positions doivent être en repère **local ENU (Est, Nord, Haut), en mètres**, et l'origine WGS84 `[latitude, longitude, hauteur]` doit provenir du `<nom-du-splat>.georef.json` (ou `georef_stats.json`) du même traitement.

Le `georef_summary.json` de ce dépôt contient un tableau `models` et pointe vers un `georef_stats.json` par modèle. Le convertisseur lit l'origine ENU dans ce fichier de statistiques. Pour un résumé avec un seul modèle, celui-ci est sélectionné automatiquement ; s'il y en a plusieurs, indique le modèle avec `--model`.

Le script valide ces métadonnées et les passe au convertisseur 3D Tiles. Il refuse les fichiers sans rapport géographique compatible au lieu de deviner le placement. Les données altimétriques du dépôt sont les altitudes GPX brutes, sans correction de géoïde ; le placement vertical dans Cesium hérite de cette limite.

### Dossier de dalles

`--input` peut désigner un dossier contenant des `.splat` et, pour chacun, un `<nom>.metadata.json` au même endroit (ex. `grid/splats/` en mode grille). Dans ce cas :

- chaque `metadata.json` fournit son repère (`output_reference`) : `--georef-summary` et `--model` sont refusés ;
- toutes les dalles doivent partager la même origine géographique, sinon la conversion est refusée ;
- les dalles se recouvrent (`GRID_OVERLAP`) : chaque splat n'est gardé que par une dalle, celle dont le centre projeté tombe dans sa part de la zone. Les frontières sont placées à mi-chemin de chaque recouvrement, à partir de `filter.bbox` de chaque `metadata.json`. Sans `filter.bbox` (aucune dalle découpée), aucun découpage n'est fait.

Toutes les dalles sont fusionnées dans un seul PLY, converti en un seul tileset.

## 3. Configuration et utilisation

- Python 3.10+ avec NumPy, pyproj, SciPy et plyfile (requis par `tools/export/filter_splat_by_bbox.py`, importé pour la projection des dalles).
- Node.js 18+ et npm.
- Le convertisseur [3dgs-ply-3dtiles-converter](https://github.com/razor-ai/3dgs-ply-3dtiles-converter), installé à côté du dépôt :

```bash
bash install/3dtiles/install_3dtiles.sh
```

Le dossier par défaut est `<colmap_to_gs>/../3dtiles`. Une autre installation se désigne avec `PLY_3DTILES_CONVERTER_ROOT` (le dossier contient `bin/3dgs-ply-3dtiles-converter.js`).

Le premier lancement du convertisseur peut ouvrir son inspecteur ; la commande ci-dessous le désactive pour un traitement batch.

Options de `export_3dtiles.py` :

- `--input PATH` : fichier `.splat`, ou dossier de dalles `.splat` + `metadata.json` (voir section 2).
- `--georef-summary PATH` : `<nom-du-splat>.georef.json`, `georef_stats.json` ou un ancien `georef_summary.json` (fichier seulement). Facultatif : sans lui, le convertisseur cherche `georef/georef_summary.json`, puis `georef_summary.json` dans le dossier du `.splat`.
- `--model NAME` : modèle du résumé géographique (fichier seulement) ; facultatif avec un seul modèle, requis s'il y en a plusieurs.
- `--converter COMMAND` : commande du convertisseur installé dans le `PATH` ; sans elle, l'exporteur utilise `PLY_3DTILES_CONVERTER_ROOT` (défaut `<colmap_to_gs>/../3dtiles`).
- `--sampling-rate-per-level FLOAT` : taux de simplification des splats entre les niveaux de détail (LOD). Valeur par défaut : `0.5`.
- `--leaf-limit INT` : nombre cible de splats par tuile terminale. Valeur par défaut : `1000000`.
- `--max-depth INT` : profondeur maximale de l'arbre 3D Tiles. Valeur par défaut : `3`.
- `--tile-refinement INT` : nombre cible de tuiles au premier niveau. Valeur par défaut : `4`.
- `--overwrite` : autorise le remplacement du dossier de sortie.
- `--no-open-inspector` : désactive l'ouverture de l'inspecteur après conversion.


### Utilisation


```bash
python3 tools/export/export_3dtiles.py \
  --input /chemin/vers/scene.splat \
  --georef-summary /chemin/vers/georef_summary.json \
  --output-dir /chemin/vers/scene_tiles \
  --no-open-inspector
```

Pour un résumé contenant plusieurs modèles :

```bash
python3 tools/export/export_3dtiles.py \
  --input /chemin/vers/scene.splat \
  --georef-summary /chemin/vers/georef_summary.json \
  --model "." \
  --output-dir /chemin/vers/scene_tiles \
  --no-open-inspector
```

Pour un dossier de dalles grille (chaque `.splat` avec son `metadata.json`) :

```bash
python3 tools/export/export_3dtiles.py \
  --input /chemin/vers/grid/splats \
  --output-dir /chemin/vers/scene_tiles \
  --no-open-inspector
```

Exemple avec des paramètres de subdivision personnalisés :

```bash
python3 tools/export/export_3dtiles.py \
  --input /chemin/vers/grid/splats \
  --output-dir /chemin/vers/scene_tiles \
  --leaf-limit 1000000 \
  --max-depth 5 \
  --tile-refinement 8 \
  --sampling-rate-per-level 0.5 \
  --overwrite
```

Dans cet exemple, la conversion utilise une profondeur maximale de 5 niveaux, un objectif de 8 tuiles au premier niveau et une limite cible de 1 000 000 de splats par tuile terminale.

Le résultat est `scene_tiles/tileset.json` et les contenus référencés sous `scene_tiles/tiles/`. Le répertoire de sortie doit ne pas exister ; `--overwrite` autorise explicitement le convertisseur à le remplacer.

## 4. Fonctionnement interne

Le convertisseur `tools/export/export_3dtiles.py` prépare le `.splat` dans
un format que le convertisseur 3D Tiles peut lire. Celui-ci découpe ensuite
la scène en tuiles de plusieurs niveaux de détail pour qu'elle puisse être
affichée progressivement dans un visualiseur.

Les positions et orientations des splats sont conservées. Le placement
géographique utilise l'origine et le système de coordonnées fournis avec le
résumé de géoréférencement ; ils ne sont pas ajoutés une seconde fois aux
positions locales.

## 5. Notes et informations complémentaires

Un lanceur local est fourni, sans dépendance Python externe ni jeton Cesium ion :

```bash
bash tools/viewer/3dtiles/view.sh /chemin/vers/scene_tiles/tileset.json
```

Il ouvre une page CesiumJS centrée sur le tileset (glisser-déposer de fichiers .geojson pour les superposer ; WGS84 ou CRS EPSG du membre "crs", reprojeté en WGS84), avec un fond OpenStreetMap
et un bouton pour revenir à la scène. `--port 8080` permet de changer de port ;
`--no-open` désactive l'ouverture automatique du navigateur. Le serveur écoute
uniquement sur `127.0.0.1` et s'arrête avec `Ctrl+C`.

Une connexion Internet est nécessaire pour CesiumJS (version 1.147.0, chargée depuis
jsDelivr) et le fond OSM. Aucun fichier du tileset n'est envoyé à un service externe.
Le serveur expose les fichiers situés dans le dossier contenant le `tileset.json`,
mais pas ceux situés en dehors : les contenus référencés doivent donc se trouver
sous ce dossier. Le fond est sans relief (ellipsoïde WGS84), pas un modèle de terrain.

Après conversion, ouvrir le tileset dans CesiumJS ou l'inspecteur 3D Tiles et vérifier le placement contre des repères connus. Vérifier également l'altitude : un alignement horizontal correct ne garantit pas la cohérence du référentiel vertical.

Cette version ne prend pas en charge les `.splat` en coordonnées projetées (par exemple Lambert-93) ou ECEF, ni d'autres conventions d'axes. Ces entrées nécessitent une transformation cartographique explicite et ne doivent pas être passées en mode ENU.
