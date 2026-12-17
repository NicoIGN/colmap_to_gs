# Recaler et enrichir un modèle COLMAP avec du LiDAR

```bash
python -m pip install -r tools/legacy/lidar/requirements-colmap.txt
```

L'outil lit un modèle sparse COLMAP (dossier contenant cameras/images/points3D,
texte ou binaire), recale points et poses caméra par une similitude et exporte
un **nouveau modèle binaire**. Les intrinsics et tracks existants sont conservés.
Les modèles avec rigs/frames sont transformés par l'API pycolmap.
Le dossier de sortie doit être absent ; les entrées ne sont pas modifiées.

## Script chapeau et LAZ partagé dans le workspace

```bash
python tools/legacy/lidar/colmap_lidar_pipeline.py \
  --workspace reconstruction \
  --model reconstruction/georef/0 \
  --images reconstruction/images --inject --margin 20
```

Ce maître enchaîne **récupération WFS/COPC IGN, recalage COLMAP et enrichissement
optionnel** (`--inject`). Il conserve :

```text
reconstruction/
  lidar/
    lidar.laz
    lidar.laz.json
    lidar.laz.pipeline.json
    colmap_lidar.pipeline.json
  colmap_lidar/
    cameras.bin, images.bin, points3D.bin, ...
    lidar_alignment.json
    georef_stats.json       # si sortie ENU
```

Le LAZ reste en Lambert-93, avec toutes ses classes et attributs. Son manifeste
enregistre l'emprise, le CRS, la taille et le SHA256. **Aucun téléchargement
n'est lancé si ce LAZ existe et couvre l'emprise demandée avec une signature
valide**, même sans PDAL disponible. Un LAZ incomplet, altéré, sans manifeste
ou trop petit provoque une erreur, sans écrasement silencieux.
Les anciens manifestes sans signature doivent être remplacés par une nouvelle
extraction dans un autre workspace, pas acceptés comme vérifiés.

Le modèle existant reste intact. La sortie par défaut est `workspace/colmap_lidar` ;
`--output` permet une autre destination. Chaque sortie doit être nouvelle,
avec un rapport distinct dans `workspace/lidar/`. Les traces de récupération
partielle sont conservées en cas d'erreur PDAL.

L'emprise vient du modèle ENU GPX, de l'ancrage EXIF, ou, sans géoréférencement,
d'une sphère couvrant les points sparse à l'échelle maximale et tous les caps
autour de `--terrain-center`, avec rayon de recherche et marge :

```bash
python tools/legacy/lidar/colmap_lidar_pipeline.py \
  --workspace reconstruction --model reconstruction/sfm/sparse/0 \
  --terrain-center 650050,6860050,120 --origin 650000,6860000,0 \
  --scale-min 0.5 --scale-max 2 --images reconstruction/images --inject
```

Tous les réglages du script de recalage ci-dessous sont disponibles.
La récupération est limitée au CRS IGN métropolitain EPSG:2154, avec limites
de surface/tuiles et dépendance PDAL comme le maître splat.

### Réutiliser pour le splat final

Pour un splat entraîné à partir du modèle COLMAP ENU recalé, conserver sa
référence et lancer :

```bash
python tools/legacy/lidar/lidar_pipeline.py \
  --input reconstruction/scene.splat \
  --output-dir reconstruction/lidar_clean \
  --crs EPSG:2154 \
  --lidar-file reconstruction/lidar/lidar.laz \
  --georef reconstruction/colmap_lidar/georef_stats.json
```

Le maître splat ne retélécharge pas le LAZ. Il vérifie signature et couverture,
crée une **copie locale ENU** dans son dossier de sortie pour les calculs, puis
recalage et nettoyage. Le LAZ global partagé reste inchangé. La copie conserve
les classes et attributs (les coordonnées sont réexprimées et le CRS projeté
n'est pas conservé sur cette copie locale).

Pour un splat projeté/local après initialisation manuelle, utiliser plutôt
`--origin` avec la même origine que lors du recalage COLMAP, sans `--georef`.
Les nouvelles gaussiennes peuvent dépasser l'emprise du sparse : prévoir une
marge suffisante dès la récupération. Si le LAZ ne couvre plus l'emprise du
splat, le script refuse sa réutilisation et demande une extraction plus large,
au lieu de nettoyer avec une couverture tronquée.

## Modèle déjà géoréférencé (GPX ou EXIF)

```bash
python tools/legacy/lidar/align_colmap_to_lidar.py \
  --model reconstruction/georef/0 --lidar zone.laz --output colmap_lidar
```

**Aucune coordonnée d'initialisation n'est requise** quand le modèle possède
`georef_stats.json` (GPX) ou `orientation_reference.json` avec une référence
`local_ENU`. Un rapport ailleurs peut être donné avec `--georef rapport.json`.
Le LiDAR projeté est converti dans le repère ENU du modèle via pyproj, et non
simplement translaté. `--lidar-crs EPSG:2154` est le CRS source par défaut.
Le modèle résultant reste dans ce repère ENU ; sa référence est exportée.

Si l'ancrage EXIF n'a pas de rapport ENU, fournir `--images dossier_images` :
l'outil retrouve une similitude entre centres des caméras et GPS EXIF.
Au moins trois caméras GPS avec altitude et une géométrie non colinéaire sont
nécessaires ; des résidus >20 m sont refusés. **GPS présent n'est pas une garantie
de précision**. Si les EXIF sont incomplets, utiliser le rapport de référence
original plutôt que deviner l'origine choisie par le SfM.

Vérifier les altitudes : les hauteurs GPX/EXIF brutes ne sont pas automatiquement
converties du géoïde vers l'ellipsoïde. Une erreur verticale peut empêcher l'ICP.
Les poses déjà géoréférencées servent de départ, puis un ICP Sim(3) affine
rotation, translation et échelle.

Pour un modèle explicitement dans les mêmes coordonnées projetées que le LAZ,
sans rapport ENU, utiliser `--already-projected`. `--origin X,Y,Z` soustrait
cette origine aux coordonnées globales des deux entrées ; la sortie est locale.
Ne pas l'utiliser pour un modèle déjà exprimé en ENU.

## Modèle non géoréférencé

### Option sol proche de la trajectoire vélo

Pour un modèle déjà ancré par GPX/EXIF ou `--already-projected` :

```bash
python tools/legacy/lidar/colmap_lidar_pipeline.py \
  --workspace reconstruction --model reconstruction/georef/0 \
  --alignment-mode trajectory-ground --ground-corridor 10 --max-tilt 5
```

Le mode `all` reste le défaut. `trajectory-ground` utilise uniquement les retours
**classés 2**, indépendamment de `--lidar-classes`, dans un rayon XY de 10 m
des centres caméra. La classe 2 désigne du sol, **pas nécessairement une route**.
Le sparse retenu est sous les caméras d'au moins 0.5 m, dans ce même corridor,
et présente des voisinages plans dont la normale est à moins de 30° de la verticale :
les façades et les points hauts ne doivent pas piloter le résultat.
Une régression point-à-plan locale robuste (Huber) estime uniquement la hauteur
et l'inclinaison autour du centre moyen des caméras. Les voisinages sont refusés
s'ils ne sont pas assez plans, étendus ou proches. `--max-correspondence-distance`
borne la correction verticale et la distance aux voisinages ; `--max-tilt`
borne la norme de la correction d'inclinaison (doit être strictement positif).

**Ce n'est pas un recalage horizontal ni une recherche d'échelle/cap.**
La translation horizontale au pivot est verrouillée, ainsi que l'échelle ;
le vecteur de rotation correctif n'a pas de composante verticale. Les petits
déplacements XY induits par l'inclinaison restent possibles loin du pivot.
Il faut donc un ancrage initial suffisamment correct horizontalement.
`--terrain-center` est refusé : un sol quasi plan ne permet pas de localiser
fiablement un modèle sans cap ni échelle connus.
Une trajectoire étroite/colinéaire, l'absence de sol ou de points sparse
appropriés provoque une erreur explicite, **sans repli sur l'ICP toutes classes**.
Le rapport indique les degrés de liberté verrouillés et les résidus sur le sol,
qui ne valident pas le placement des façades.

Le maître agrandit l'emprise d'extraction du rayon du corridor, conserve le LAZ
partagé toutes classes et peut toujours injecter après correction.
Ce mode n'utilise aucune hypothèse de symétrie entre débords de toits voisins :
ces débords ne sont pas des correspondances fiables avec les façades vues du vélo.

### Recherche générale sans ancrage

```bash
python tools/legacy/lidar/align_colmap_to_lidar.py \
  --model sparse/0 --lidar zone.laz --output colmap_lidar \
  --terrain-center 650050,6860050,120 --origin 650000,6860000,0 \
  --scale-min 0.5 --scale-max 2 \
  --search-radius 5 --translation-step 5 --max-tilt 10
```

`--terrain-center` désigne la coordonnée terrain XYZ approximative du **centre
arithmétique du nuage sparse**, dans le repère projeté du LiDAR. Z du modèle
est supposé approximativement orienté vers le haut.

La recherche teste les caps (36 par défaut), échelles (9 valeurs logarithmiques
entre 0.1 et 10 par défaut) et translations XYZ autour du centre terrain.
Les meilleurs candidats sont affinés par ICP Sim(3), avec une inclinaison
finale limitée à `--max-tilt` (10° par défaut). L'inclinaison est corrigée par
l'ICP, pas explorée exhaustivement au départ. Une échelle inconnue hors des
bornes ou une trop forte inclinaison nécessite de modifier ces paramètres.
La zone LAZ doit couvrir la scène à l'échelle attendue, avec une marge.

`--max-correspondence-distance` vaut 2 m, `--voxel-size` 0.2 m,
`--min-overlap` 0.3. `--max-candidates` limite le coût, `--search-points` limite
le sparse utilisé pour la recherche et `--refine-candidates` vaut 8.
Il s'agit d'une recherche bornée et approximative, pas d'une localisation globale
garantie. Un nuage répétitif ou principalement plan peut donner un faux optimum.
Des solutions distinctes de scores proches sont refusées, sauf
`--accept-ambiguous` après contrôle ; l'absence d'ambiguïté détectée ne prouve pas
l'unicité réelle. Inspecter `lidar_alignment.json` et superposer les nuages.

Les références de recalage utilisent les classes 2,3,4,5,6,67 par défaut,
incluant végétation et bâti incertain (`--lidar-classes` pour modifier).

## Injection optionnelle avec observations et tracks

Ajouter :

```bash
--inject --images dossier_images \
--inject-voxel 0.2 --inject-max-points 50000 \
--min-views 2 --min-view-angle 2 --depth-tolerance 0.1
```

Après recalage, le LiDAR est sous-échantillonné et les points proches du sparse
existant sont exclus (`--inject-min-separation`, 0.1 m par défaut).
Les candidats sont projetés avec les modèles de caméra pycolmap (distorsion comprise).
Un z-buffer constitué de **tout le LiDAR et des points sparse existants**, par
cellules de 4 pixels et voisinage 3×3, élimine les points derrière une surface
plus proche. Les points derrière les caméras ou hors image sont exclus.
La tolérance est exprimée en profondeur caméra, en mètres.

Au moins deux vues et une séparation angulaire de 2° sont exigées. Au plus
une observation synthétique par cellule et image ; les candidats trop proches
des points2D existants sont exclus (`--keypoint-separation`, 2 pixels).
Les nouveaux points2D sont ajoutés en fin de liste sans modifier les indices
existants, avec des tracks réciproques. Leur couleur est la médiane des pixels
observés. Les images doivent avoir les dimensions de la calibration.

**Ce sont des observations synthétiques par projection, pas des correspondances
de texture mesurées.** Leur erreur de reprojection nulle est construite, pas une
preuve de précision ; `database.db`, features et matches ne sont pas modifiés.
Ne pas lancer un bundle adjustment en supposant que ces tracks apportent des
mesures indépendantes. Pour un BA contrôlé, des correspondances image mesurées
ou de vraies contraintes LiDAR seraient nécessaires.

Les trous de couverture LiDAR ne prouvent pas l'absence d'occlusion. Le z-buffer
est conservateur mais approximatif, et n'est pas un test sur maillage.
Les points injectés peuvent servir à l'initialisation 3DGS après vérification.
L'injection échoue explicitement si aucun point ne satisfait les conditions.
Le modèle exporté est relu et sa cohérence vérifiée.

## Recalage des points SfM sur sol et façades (`align_sfm_points_to_lidar.py`)

Script distinct de `align_colmap_to_lidar.py`. Il n'utilise ni la trajectoire ni les axes de rue :
seuls les points 3D SfM sont recalés, par un ICP Sim(3) point-à-plan sur le sol (classe 2)
et les murs verticaux (classe 6, |n_z| ≤ 0,5). Les toits sont donc écartés. Le repère
ENU vient de `georef_stats.json` du modèle (ou `--georef`).

```bash
python tools/legacy/lidar/align_sfm_points_to_lidar.py \
  --model workspace/sparse/0 --lidar aerien.laz --output workspace/sparse_lidar
```

Le script refuse le résultat si une direction n'est pas contrainte (par exemple la
translation le long de la rue sans façade transversale) : `lidar_alignment_sfm.json`
donne les valeurs propres relatives de la contrainte.

## Tests

```bash
cd tools/legacy/lidar
python -m unittest test_colmap_lidar test_colmap_pipeline
```
