# SfM : images vers COLMAP

[Retour à la documentation générale](../../doc/guide_utilisateur.md)

## 1. Objectif

Préparer un modèle COLMAP indépendamment du moteur 3DGS.
La configuration est un fichier Bash de confiance :

```bash
bash tools/sfm/run_standard_images.sh /chemin/config.sh
```

## 2. Entrées et sorties

**Entrées.** Les images de `SFM_IMAGES_DIR` ; le modèle est produit par la méthode `COLMAP_METHOD`.
La conversion de poses caméra et de nuages (orientations JSON, PLY, `.CON`/`.LAZ`)
est un outil [legacy](../legacy/con_laz_to_orientations/README.md), hors pipeline.

**Sorties.** `colmap_dataset.json` indique les chemins relatifs `images` et
`sparse_model`. Le modèle brut est `sfm/sparse/0`, remplacé pour les étapes
suivantes par `georef/0` si GPX, puis `sparse_clean` si filtrage activé.
Les coordonnées EXIF ne sont utilisées automatiquement que par Spirula ;
un GPX configuré est toujours prioritaire. Les autres méthodes ne prétendent
pas fournir un résultat géoréférencé à partir des EXIF.

## 3. Configuration et utilisation

**Méthodes.** `COLMAP_METHOD` choisit la production des caméras et points :

- `spirula` : SfM Spirula existant, masques et géoréférencement EXIF automatiques.
- `colmap` : COLMAP direct avec SIFT, masques par image, matching exhaustif ou
  séquentiel ; `SFM_COLMAP_USE_GPU=false` permet le CPU.
- `nerfstudio` : `ns-process-data images` avec COLMAP/SIFT, sans copie ni renommage
  des images. PyTorch et une carte NVIDIA utilisable via CUDA sont obligatoires.
  Cette interface ne transmet pas les masques SfM : `SFM_MASKS=off` et
  `SFM_CAMERA_MODE=single` sont requis. Le regroupement des caméras et les seuils
  SfM sont ceux de Nerfstudio, pas les réglages Spirula.
- `hloc` : SfM complet via [Hierarchical-Localization](https://github.com/cvg/Hierarchical-Localization)
  (`hloc_reconstruct.py`, extraction, appariement, triangulation pycolmap). Réglages
  `HLOC_*` : `HLOC_FEATURES`, `HLOC_MATCHER`, `HLOC_PAIRS` (retrieval ou exhaustive),
  `HLOC_CAMERA_MODEL`. `HLOC_WORK_DIR` fixe le workspace (cache features) ; par défaut `SFM/hloc`. Si `SFM_MASKS=on`, les points tombant sur un masque SAM
  (0 = masqué) sont retirés avant l'appariement. Le modèle `equirectangular` n'est pas
  supporté. `SFM_CAMERA_SPLIT=false` est requis. HLOC est installé par `conda_env.yml`.

**Réglages.** Copier [`param.default.sh`](param.default.sh). Les masques,
la reprise et le recalage GPX reprennent les réglages du
[pipeline images](../libs/README.md). Les options `SFM_SP_FEATURES`,
`SFM_SP_MATCHER`, `SFM_SP_PAIRS` et de bundle adjustment concernent Spirula.
COLMAP direct applique les seuils d'erreur, d'inliers et d'angle aux étapes
correspondantes, mais ne transpose pas la politique de perte robuste Spirula.
`SFM_COLMAP_*` règle COLMAP direct ; `SFM_NS_PROCESS_DATA_BIN` choisit
`ns-process-data`. `SFM_COLMAP_MATCHING` est pris en charge par COLMAP direct
et transmis aussi à `ns-process-data`. Les variables `TRAIN_SP_*` / `TRAIN_NS_*`
ne concernent pas cette préparation autonome : aucun entraînement 3DGS n'est lancé.

**Positions métriques Spirula (`SFM_SP_POSITIONS`).** Fichier texte remplaçant
le GPS EXIF pour fixer l'échelle et le repère du SfM Spirula. Une ligne par image :
`nom_image X Y Z`, avec X, Y, Z en mètres (4 champs exactement). Le nom doit correspondre
à celui du modèle SfM : nom de fichier, avec ou sans extension, relatif au dossier
d'images. Les lignes vides et le texte après `#` sont ignorés. Un nom ne peut pas
apparaître deux fois. Les images absentes du fichier restent sans position ;
l'option est incompatible avec `SFM_SP_PAIR_MAX_DISTANCE`. Pour le produire depuis un
GPS externe (événements et `.pos`), voir `spirula/gps_to_metric_positions.py`, qui
écrit ce format et peut filtrer par bbox (`--bbox`, `--crs`, `--links-dir`).
Le fichier commence par `# origin_lat`, `# origin_lon`, `# origin_alt` : moyenne des
positions retenues, qui est l'origine GPS du repère. Le fichier porte aussi `# crs` : `# crs local_ENU` (défaut si absent : X Y Z en mètres ENU autour de l'origine) ou `# crs EPSG:4326` (cas courant : X = longitude, Y = latitude, Z = altitude ellipsoïdale ; `epsg:2154` ou `EPSG:2154` pour une projection, Z en hauteur absolue). Les lecteurs convertissent en ENU. `--gauge gauge.txt` écrit alors un
`gauge.txt` au format de Spirula (`writeGauge`), lisible comme des EXIF GPS (`up`/`scale`
= `positions`, origine et `alt_source pos`). `--check-gauge gauge.txt --output positions.txt`
valide un `gauge.txt` existant et vérifie sa cohérence avec l'en-tête du fichier de positions.
Le comportement réel de Spirula Studio sur ce `gauge.txt` n'a pas été vérifié ici (binaire absent).
Les tests `MetricPositionsFormatTest` de `spirula/test_sfm_spirula.py` contrôlent ce format.

**Mode `prior` (défaut, `SFM_SP_POSITIONS_MODE`).** Le backend Spirula écrit un sidecar XMP
`<image>.xmp` à côté de chaque image lue (`spirula/positions_to_xmp.py`) : `exif:GPSLatitude`,
`GPSLongitude`, `GPSAltitude`, `GPSAltitudeRef`. Spirula utilise alors ces positions comme a priori
GPS pendant l'ajustement (`--metric-gps` = `SFM_SP_POSITIONS_GPS`, `full` par défaut, ou `horizontal`),
sans `--sensor-pairs`. Ce mode demande le binaire patché (`install/spirula/patch/v2026.11.27/0002-read-xmp-sidecar-gps.patch`) :
relancer `install/spirula/install_spirula.sh --clean`. Le géoréférencement final lit toujours le fichier.
`SFM_SP_POSITIONS_MODE=gauge` rétablit `--metric-positions` (repère de sortie seul, sans a priori).

**Géoréférencement après SfM (mode `positions`).** Après la production du sparse, quel que
soit le backend (COLMAP, HLOC, Spirula…), la phase `georef`
([`tools/georef`](../georef/)) recale le sparse sur ce fichier si `GEOREF_GPX_FILE` est vide (avec un GPX, le fichier de positions est produit après le SfM par `georef/gpx_to_positions.py`, sans position par image au départ : voir [`tools/libs/README.md`](../libs/README.md#recalage-sur-une-trajectoire-gps))
et que `SFM_SP_POSITIONS` existe (`georef_gps.py --positions`). Le recalage est une
similitude 3D robuste sur les centres caméra (médiane par image), avec erreur maximale
de 20 m. Sorties : `georef/0` (sparse recalé en ENU local), `gauge.txt` à l'origine de
l'en-tête, et `georef_stats.json` avec `"status": "georeferenced"`. Les noms d'images
sont appariés sans extension, puis par nom de fichier. Toute image posée du sparse doit
avoir une position, sinon erreur (pas de géoréférencement partiel). Au moins 3 images sont requises.
Si l'étalement des positions est inférieur à 5 % sur un axe (trajectoire quasi rectiligne ou plate),
roulis et tangage ne sont pas observables : le recalage suppose alors que l'axe Z du sparse est la
verticale (Z SfM = Z ENU) et n'estime que échelle, lacet et translation (`"alignment": "vertical"`
dans `georef_stats.json`, `"sim3"` sinon). Cette hypothèse n'est valable que si le sparse est
gravité-aligné. Dans le cas `sim3`, le recalage à verticale imposée est aussi calculé : si l'écart entre les deux
dépasse 5 % de l'étalement, une alerte `[GPS][ALERTE]` est affichée et `method_gap_alert` vaut `true`
dans `georef_stats.json` (écart en m, ratio et inclinaison de la verticale SfM sont aussi enregistrés).
Le mode est figé dans `.georef_mode` : changer de mode exige un nouvel `OUTPUT_DIR`.

**Modèles partiels Spirula (sélection par bloc).** Spirula peut écrire plusieurs modèles
(`sparse/0`, `sparse/1`, …) et signaler un résultat « partiel » (code 3). Le wrapper
`spirula/sfm_spirula.sh` accepte alors ce résultat si `sparse/0` contient `images.bin` et
`points3D.bin` non vides. Ensuite `scripts/launch_images_to_3dgs.sh` (`select_models_for_blocks`)
retient les modèles éligibles : au moins `SFM_PARTIAL_MIN_IMAGES` images (10 par défaut)
et une fraction d'au moins `SFM_PARTIAL_MIN_FRACTION` des images sélectionnées (0.05 par défaut,
dans ]0 ; 1]). Le manifeste est `sfm/representative_models.json`.

- Géoréférencement disponible (mode `positions`, `gpx` ou `exif`) : un sous-workspace
  `models/N/` par modèle éligible, traité indépendamment jusqu'à `--phase all`.
  Chaque `models/N/config.sh` reprend la configuration parent avec `OUTPUT_DIR` redéfini ;
  `sfm/sparse/0` y pointe vers le modèle N (lien symbolique) et les images, masques et
  `inputs.json` sont partagés.
- Pas de géoréférencement : seul le modèle le plus fourni parmi les éligibles est gardé
  (`--largest-only`).
- Après un fan-out, le workspace parent est marqué `.models_done`. Les phases `train-block` et
  `merge` du parent sortent sans effet (les blocs sont dans `models/N/`) ; les jobs Slurm du
  lanceur restent donc sans erreur. Lancer `--phase all` sur chaque `models/N/` pour l'entraînement.
- Splat final : une fois tous les modèles traités, `$OUTPUT_DIR/$EXPORT_SPLAT_NAME` concatène
  les splats `models/N/$EXPORT_SPLAT_NAME` (`merge_splats.py`). La fusion n'a lieu que si tous les
  modèles ont le même `georef/0/gauge.txt` (même repère) ; sinon elle s'arrête et les splats restent
  séparés dans `models/N/`.
- Si `sparse/1` n'existe pas, le comportement reste celui d'un modèle unique.

Outils : `representative_models.py` (sélection, `--largest-only`) et `model_workspaces.py`
(création des sous-workspaces). Les launchers Slurm par bloc ne gèrent pas encore plusieurs
modèles au niveau du parent.

## 4. Fonctionnement interne

**Organisation.** Tout le code SfM est regroupé ici, avec une interface commune
(`run_standard_images.sh` puis `sfm_run.sh`, qui appelle `backends/$COLMAP_METHOD.sh`) :

| Emplacement | Contenu |
|---|---|
| `run_standard_images.sh`, `sfm_run.sh`, `param.default.sh` | Entrée commune, cœur SfM (reprise, split, vérification), défauts |
| `backends/` | Un script par méthode : `spirula.sh`, `colmap.sh`, `nerfstudio.sh`, `hloc.sh`. Étapes via `SFM_BACKEND_STEP` : `recover`, `reconstruct`, `refine` (les méthodes sans objet sortent à `recover`/`refine`) |
| `prepare_panoramax.py`, `sparse_density.sh`, `sparse_ground.sh`, `filter_sparse_density.py`, `sfm_geometry_policy.py` | Étapes partagées (préparation, filtre de densité, enrichissement sol expérimental, politique géométrique) |
| `colmap_split_blocks.py`, `diagnose_colmap_models.py` | Découpage en blocs, diagnostic |
| `spirula/` | Scripts qui appellent Spirula (`sfm_spirula.sh`, `camera_split.py`, `spirula_progress.py`) |
| `colmap/` | Outils COLMAP seul, sans Spirula (`reconstruct.py`, `hloc_reconstruct.py`, `mvs_densify.py`) |

Les scripts d'appel direct à Spirula ne sont appelés que depuis `spirula/` ;
les outils n'utilisant que COLMAP (dont HLOC) sont dans `colmap/`.
Le découpage équirectangulaire des images 360 (utilisé par HLOC) reste dans
[`tools/prepare`](../prepare/README.md). Le recalage GPX et GPS est dans
[`tools/georef`](../georef/).

**Réutilisation.** `inputs.json` protège les images, la méthode et la méthode. Une méthode différente exige un nouveau workspace.
Le pipeline `scripts/launch_images_to_3dgs.sh` appelle ce même outil avant de découper
et entraîner ; il réutilise donc une préparation compatible déjà effectuée.
Une sortie COLMAP direct ou Nerfstudio partielle doit être sauvegardée/déplacée ;
elle n'est pas reprise implicitement.

## 5. Notes et informations complémentaires

**Pseudo-trajectoire GPX.** `colmap/colmap_pseudo_gpx.py --model DOSSIER` lit les
centres caméra d'un modèle COLMAP et son `DOSSIER/gauge.txt` (ENU centré sur
`origin_lat/origin_lon/origin_alt`). Il ordonne les
sommets par plus court chemin ouvert (plus proche voisin depuis plusieurs extrémités,
puis 2-opt) et écrit `DOSSIER/pseudo_trajectory.gpx`. `--order frame` suit l'indice
`_fXXXXX` des noms d'images à la place. L'ordre géométrique ne traite pas les passages
multiples au même endroit : il suppose une trajectoire simple.
`--tolerance X` (mètres) régularise la courbe : Douglas-Peucker ne garde que les sommets
nécessaires pour rester à moins de X m de la polyligne reliant tous les sommets.

