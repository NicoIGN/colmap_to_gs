# Visualisation locale

[Retour à la documentation générale](../../doc/guide_utilisateur.md)

## 1. Objectif

Visualiser dans un navigateur des scènes `.splat`, des données COLMAP ou des tilesets 3D Tiles.

Exemple d’invocation :

```bash
python3 tools/viewer/server.py /chemin/vers/scene.splat
```

## 2. Entrées et sorties

Les fichiers du dossier de données sont accessibles par la route
`/__datasets__/<chemin relatif>`. Sans fichier en argument, utiliser l'interface
pour importer une scène. Voir `--help` pour les options complètes.

## 3. Configuration et utilisation

Depuis la racine du dépôt, avec Python 3.10+ :

```bash
python3 tools/viewer/server.py /chemin/vers/scene.splat
```

Le serveur ouvre le visualiseur dans le navigateur. Les ressources de l'interface
sont dans `html/`, résolues par rapport au script, indépendamment du dossier courant.
Le serveur écoute uniquement sur `127.0.0.1` ; arrêt avec `Ctrl+C`.

Options du serveur :

- `splat` : fichier local à charger ; facultatif.
- `--data-directory PATH` : dossier servi sous `/__datasets__/` ; facultatif.
- `--port PORT` : port HTTP, `8000` par défaut, valeurs de `1` à `65535` (par exemple `8080`).
- `--no-browser` : désactive l'ouverture automatique du navigateur.
- `--flip-up` : active `flipUp` dans l'URL ouverte au lancement.
- `--camera-pos px,py,pz,tx,ty,tz[,ux,uy,uz]` : position et cible caméra, avec vecteur haut optionnel ; 6 ou 9 nombres.

Voir `--help` pour les options complètes.

### 3D Tiles avec fond OpenStreetMap

```bash
bash tools/viewer/3dtiles/view.sh /chemin/vers/tileset.json
```

Ce deuxième visualiseur utilise CesiumJS avec un fond OSM sans jeton Cesium ion.
Options : `tileset` (requis), `--port PORT` (défaut `8000`, valeurs de `0` à
`65535`, `0` choisit un port automatique ; par exemple `8080`) et `--no-open`
(désactive l'ouverture du navigateur). Internet est requis pour CesiumJS et OSM ;
le fond est sans relief. Les contenus référencés par le tileset doivent être
dans son dossier ou ses sous-dossiers.

Le pipeline de conversion reste dans [`../export/export_3dtiles.md`](../export/export_3dtiles.md).

## 4. Fonctionnement interne

Le visualiseur web affiche les scènes `.splat`, les modèles COLMAP et les
trajectoires GPS dans un même espace. Il permet de contrôler les reconstructions,
de masquer ou d'afficher leurs éléments, et de naviguer dans la scène.

- Un modèle COLMAP peut être ajouté par glisser-déposer ; ses points et caméras
  apparaissent comme un groupe que l'on peut masquer ou afficher.
- Les caméras équirectangulaires (modèle COLMAP `EQUIRECTANGULAR`, produit par le
  pipeline 360°) sont acceptées. En mode Images, la photo 360° s'affiche sur une
  sphère vue de l'intérieur ; le cadre de sélection est un cadre nominal de 90°.
  Le panneau « Options » (haut droite) permet de passer à un cube map (six faces
  rééchantillonnées depuis l'équirectangulaire) si la sphère déforme trop l'image.
- Les fichiers `.splat`, `.ply`, `.sog` et `.ksplat` ajoutés par glisser-déposer s'ajoutent à la
  scène déjà ouverte. Le bouton d'ouverture remplace la scène. Déposés avec
  `<nom>.metadata.json` (ou `<nom>.georef.json`), ils sont géoréférencés comme le
  fichier de référence le décrit ; un fichier de métadonnées sans `output_reference` est ignoré.
  Le repère de la vue est fixé par la première donnée géographique importée (splat, gauge, LiDAR,
  CityJSON ou GeoJSON). Il est en grille projetée (EPSG du repère, axes Est/Nord, hauteur ellipsoïdale).
  Chaque couche garde sa propre origine ; sa pose dans la vue est calculée par coordonnées géographiques,
  donc deux couches de même position se superposent quel que soit l'ordre d'import. Un splat dont le repère
  diffère est recalé sur la vue (translation de son origine, rotation = convergence des méridiens). Un
  autre géoréférencement JSON ou gauge.txt déposé seul est alors ignoré : recharge la scène pour changer de repère.
- Un dossier de splats peut être glissé dans la vue : tous ses splats, y compris ceux
  des sous-dossiers, sont ajoutés comme couches. Un `metadata.json` commun fournit leur
  repère ; un `<nom>.metadata.json` ou `<nom>.georef.json` propre à un splat est prioritaire.
  Un sous-dossier peut définir son propre `metadata.json`. Les métadonnées d'un autre
  dossier ne sont pas appliquées à un splat de même nom.
  La présence de `.splat`, `.sog` ou `.ksplat` donne priorité à cet import, même si
  le dossier contient des modèles COLMAP intermédiaires d'un calcul grille.
  Un dossier COLMAP avec seulement des exports PLY reste importé comme COLMAP.
- Un nuage LiDAR `.laz` ou `.las` ajouté par glisser-déposer apparaît comme une
  couche dans la liste des couches. Son origine est le centre du nuage ; s'il est
  le premier géoréférencement, il fixe le repère de la vue, sinon il est recalé sur celle-ci. Sans CRS (EPSG)
  dans le fichier, il est centré à l'origine et un message le signale. Le nuage est sous-échantillonné à 2 millions de points au maximum,
  coloré par RVB si présent, sinon par classe ASPRS. Décodage via laz-perf
  (chargé depuis jsdelivr) ; limite : 1 Gio.
- Un GeoJSON `.geojson` déposé seul est lu comme un GeoPackage (filaire, une
  sous-couche par fichier). Sans membre `crs`, les coordonnées sont supposées en
  WGS84 (EPSG:4326) ; sinon le code EPSG est lu dans `crs` (ex. `EPSG:2154`).
  Un `.json` n'est pas un GeoJSON : s'il contient `"type": "CityJSON"`, il est
  importé comme volumes ombrés (surfaces triangulées, faces extérieures seules ;
  trous ignorés, géométries `GeometryInstance` et multi-points non prises en
  charge). Le CRS vient de `metadata.referenceSystem`, la couleur et l'opacité se
  règlent dans « Options » (curseurs « Opacité toits » et « Opacité façades », 100 % par défaut). Sous la couche, dans le panneau
  d'informations, les cases « Toits » et « Façades » (cochées par défaut) affichent l'un ou l'autre type : un triangle est un toit si sa normale
  pointe vers le haut (Z ≥ 0,5), sinon façade (sols compris). Le LoD0 est ignoré. Limite : 1,5 million de
  triangles. Les autres `.json` servent toujours au géoréférencement.
  Option « Splats masquent les volumes 3D » (activée par défaut) : active `depthWrite` sur le matériau interne des splats PlayCanvas 2.23.1 (accès non public, à revérifier à chaque mise à jour du moteur).
  Option « Masquer façades près des splats » (désactivée par défaut) : retire les triangles de façade dont un côté, projeté en plan, passe à moins d'environ 1 m d'un centre de splat (grille en cellules de 1 m, approximation). La grille est calculée à l'activation et au rendu d'un CityJSON ; elle n'est pas recalculée quand on charge de nouveaux splats après coup (recocher la case).
  Les curseurs d'opacité et l'option de masquage des façades apparaissent uniquement lorsqu'au moins une couche CityJSON est importée.
- Un GeoPackage `.gpkg` déposé seul (par ex. produit par `tools/vector`) apparaît
  en données 3D filaires : chaque table d'entités devient une sous-couche de
  lignes (polylignes et contours de polygones) ; les points (simples ou multiples)
  sont affichés en petites sphères. Il suit le même
  géoréférencement / CRS (EPSG) que le LiDAR. La couleur se règle dans
  « Options » (« Données vecteur »). Décodage SQLite via sql.js
  (chargé depuis jsdelivr) ; limite : 512 Mio, 4 millions de sommets affichés.
  Le bouton ◎ à côté de chaque couche la met en évidence en jaune et plus épaisse.
- Un GeoJSON déposé seul accepte aussi les points (simples ou multiples), rendus
  en sphères comme dans un GeoPackage.
- La taille des sphères se règle avec le curseur « Taille des points » (partagé
  avec les points COLMAP) ; ce curseur affiche des pixels, mais pour les sphères
  il agit comme un facteur de taille relatif.
- Dans une vue vide, le visualiseur cadre automatiquement les données chargées
  (modèle COLMAP, LiDAR, GeoPackage ou GeoJSON).
- Une boussole en haut à droite indique le nord (+Y, projeté à l'horizontale par rapport à
  l'axe principal) : un clic la place en vue de dessus, nord en haut ; un glissement horizontal
  la fait tourner autour de l'axe principal.
- Le clic gauche-glisser orbite autour d'un centre pris au début de la rotation :
  le point le plus éloigné dans l'axe de vue, parmi les points de tous les calques
  visibles dans un disque central (un quart de la plus petite dimension de l'écran) ;
  sans point dans ce disque, la recherche couvre tout l'écran. Le centre reste sur l'axe
  de vue, donc l'orientation ne change pas. Le clic droit-glisser ou
  milieu-glisser déplace la vue sans touche supplémentaire. Ctrl + clic
  droit-glisser pivote le regard sur place ; Ctrl + clic gauche-glisser zoome
  sur une zone ; Maj + clic permet de mesurer.
- L'affichage des points et caméras conserve une taille lisible à l'écran,
  même si l'échelle du modèle COLMAP est inconnue.
- Après avoir orienté le modèle à la souris, **Définir la verticale** prend
  le haut de l'écran (axe Y de la caméra) comme axe principal personnalisé.
  L'option **Verticale définie** est alors activée et sélectionnée automatiquement,
  même si une mesure ou une sélection de pivot suspend momentanément les déplacements.
  Les orbites, le verrouillage et **Redresser la vue** utilisent cette verticale.
  Même sans verrouillage, les rotations horizontales autour de la cible et du
  regard conservent cet axe après une inclinaison ; les mouvements verticaux
  restent libres.
  Le cadrage et les coordonnées des modèles, du COLMAP et du GPX restent inchangés.
  Les axes fixes X/Y/Z restent sélectionnables ; ouvrir une nouvelle scène
  réinitialise la verticale personnalisée.

## 5. Notes et informations complémentaires

La profondeur des frustums vaut 1 % du rayon de l'étendue des centres caméra,
bornée aux quantiles 2/98 % pour limiter l'effet des caméras aberrantes.
Il n'y a pas de taille minimale absolue : l'affichage suit aussi les scènes
SfM sans GPX dont l'échelle est arbitraire. Si les centres sont confondus,
le rayon de la scène sert de référence.
