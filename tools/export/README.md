# Traitement des résultats

[Retour à la documentation générale](../../doc/guide_utilisateur.md)

## 1. Objectif

Outils d’export, de nettoyage, de filtrage contextuel et de fusion des résultats Gaussian Splatting.

Exemple d’invocation :

```bash
python3 tools/export/export_ply.py --help
```

## 2. Entrées et sorties

| Outil | Fonction |
|---|---|
| `export_nerfstudio.sh` | Export [Nerfstudio](../../doc/nerfstudio.md) via `ns-export` (dans `backends/`) |
| `clean_ply.sh` et `clean_ply.py` | Nettoyage d'un PLY avec les points COLMAP : distance aux points, et support gaussien (`--support-sigmas` × échelle) hors bbox des points élargie de `--bbox-margin` retiré |
| `export_ply.py` | Nettoyage, retour au repère monde et export `.splat` |
| `export_ply_legacy.py` | Exporteur alternatif : filtre par BBOX et seuil global de taille |
| `filter_splats.py` | Diagnostic/nettoyage contextuel d'un `.splat`, sans seuil de distance absolu |
| `filter_splat_by_bbox.py` | Retire les splats (`.splat` ou `.ply`) dont le support sort d'une boîte projetée `--bbox xmin,ymin,xmax,ymax` et/ou de `--zmin`/`--zmax` ; géoréférencement par `--georef` (`metadata.json` ou `gauge.txt`) ; écrit `<sortie>.metadata.json` |
| `merge_splats.py` | Fusion de résultats déjà alignés par sélection dans les voxels |
| `colmap_to_gpkg.py` | Export de données COLMAP en GeoPackage (GDAL requis) |

Exemples depuis la racine du dépôt :

```bash
python3 tools/export/export_ply.py --help
bash tools/export/clean_ply.sh --help
```

## 3. Configuration et utilisation

- `merge_splats.py` : fusionne des blocs déjà alignés sans modifier leurs coordonnées.
- `--strength` : multiplie la taille médiane des grands demi-axes pour fixer la
  taille des voxels ; `0.5` est prudent, `1` normal, `2` plus agressif.
- Sélection : dans chaque voxel, conserve les splats du bloc au meilleur score moyen.
- Clés de voxels : trois coordonnées int64, soit 24 octets par splat ;
  prévoir leur coût mémoire/disque lors du tri.
- Validation : les géométries non finies et les indices hors plage int64 restent refusés.
- Pour modifier la fusion, la relancer sans réentraîner les blocs.

- `tools/libs/scripts/run.sh` : appelle les lanceurs Nerfstudio.
- `tools/training/backends/train_block_spirula.sh` : utilise `export_ply.py` par défaut ;
  surcharge possible avec `--export-script` / `EXPORT_SCRIPT`.

## 4. Fonctionnement interne

Les scripts de `tools/export/` exportent les modèles, fusionnent les blocs
et proposent des filtres pour retirer certains splats indésirables.

- `export_ply.py` prépare l'export `.splat` ; il retire les valeurs invalides et,
  en mode `apply`/`diagnostic`, les splats dont le support (rayon `--bbox-sigma`,
  3 sigma par défaut) sort de la BBOX des points COLMAP (`--points`, marge `--dist`).
- `filter_splats.py` repère les splats anormalement grands, situés en bordure
  de scène et sans support clair sur une surface voisine.
- Ce filtre est une heuristique, pas une reconnaissance d'objets ni une mesure
  directe de ce qui est visible dans les photos. Il peut manquer des parasites
  ou proposer des rejets incorrects, notamment sur des surfaces courbes ou des
  scènes peu denses.
- `merge_splats.py` rassemble les blocs déjà alignés et choisit les splats à
  conserver dans les zones où ils se chevauchent.

Le mode diagnostic permet d'examiner les candidats avant leur suppression.

Pour un `.splat` fusionné existant, sans réentraîner :

```bash
python3 tools/export/filter_splats.py \
  --input scene.splat --output essai.splat --mode diagnostic
```

Le fichier `essai.splat` conserve tous les enregistrements à l'identique.
`essai.rejected.splat` contient les candidats au rejet (vide si aucun candidat),
et `essai.filter.json` contient les compteurs et paramètres. Visualiser ces
candidats séparément avant d'utiliser `--mode apply` :

```bash
python3 tools/export/filter_splats.py \
  --input scene.splat --output essai-nettoye.splat --mode apply
```

- L'entrée n'est jamais écrasée.
- `--size-factor` : rapport de taille local ; défaut `10`.
- `--neighbors`, `--reference-limit`, `--seed`, `--batch-size` : pilotent le
  voisinage et le coût mémoire.
- `--mode off` : copie simplement l'entrée.
- Plus de 20 % de rejets en mode `apply` : le filtre est ignoré (entrée copiée
  telle quelle, `skipped` dans le JSON) et un avertissement est affiché ; le
  diagnostic `.rejected.splat` et `.filter.json` reste écrit.
- Un rejet de tous les splats est toujours refusé ; le filtre ne désactive pas
  silencieusement une règle trop destructive.

- `--sparse-points sparse/0/points3D.bin` : ajoute un recadrage sur la bbox des
  points COLMAP, dans le même repère monde que le `.splat`.
- Bbox sparse : orientée sur les axes principaux, bornée par
  `--sparse-bbox-quantile` (défaut `0.005` de chaque côté), puis élargie de
  `--sparse-bbox-margin` (défaut `0.05`) × son plus grand côté ; test invariant
  par rotation, translation et échelle.
- Test bbox : seul le centre du splat est testé.
- `--sparse-bbox-mode` : valeurs `apply` (défaut), `diagnostic` ou `off` ;
  indépendant de `--mode`.
- Rejets bbox : les splats hors bbox sont exclus du filtre contextuel et
  comptés dans `sparse_bbox.outside_sparse_bbox` du JSON.
- Si aucun centre n'est dans la boîte, le filtre échoue (repère probablement différent).

- `--sparse-support-mode` : filtre expérimental des amas flottants ; valeurs
  `off` (défaut), `diagnostic` ou `apply`.
- Positions testées : centre du splat seulement, tous opacités par défaut.
- `--sparse-support-distance-factor` : distance maximale en multiples de
  l'espacement sparse local (distance au huitième voisin divisée par `sqrt(8)`) ;
  facteur `3`.
- `--sparse-support-isolation-factor` : avant le filtre, les points sparse dont le
  8e voisin est à plus de ce multiple de la médiane sont retirés (facteur `3`).
  Cela évite qu'un point sparse isolé gonfle l'espacement local.
- Règle : un splat est rejeté s'il est loin de tout point sparse ET de tout
  autre splat (huitième voisin) à cette même échelle. Les zones denses en splats
  sont conservées.
- `--sparse-support-min-opacity` : les splats moins opaques ne sont pas testés ;
  défaut `0`.
- Invariance : les rapports restent invariants à l'échelle, rotation et translation.
- Examiner `.filter.json` en mode diagnostic avant `--sparse-support-mode apply`.
- Ce mode est indépendant du filtre contextuel et de la bbox ; tous les rejets
  appliqués partagent la limite de sécurité de 20 %.
- Le JSON contient un compteur distinct `sparse_support.unsupported`.

- [Pipeline Panoramax](../panoramax/README.md) : **les blocs sont exportés sans filtre géométrique** ;
  le filtre contextuel est évalué après fusion, sur l'ensemble de la scène, afin
  que les frontières internes des blocs ne soient pas traitées comme des bords de chantier.
- `POSTPROCESS_FILTER_MODE="apply"` : défaut ; valeurs alternatives
  `"apply"` ou `"off"`.
- `POSTPROCESS_FILTER_SIZE_FACTOR="10"` : règle le rapport de taille locale ;
  valeur de configuration `10`.
- Sorties : fusion avant filtre dans `NOM.unfiltered.splat`, candidats dans
  `NOM.rejected.splat`, résumé dans `NOM.filter.json`.
- En mode diagnostic, `NOM.splat` est identique à la fusion non filtrée.
- La fusion conserve ses propres règles de déduplication.

- `export_ply.py` autonome : utilise le mode diagnostic par défaut
  (`--filter-mode diagnostic|apply|off`) sur la scène fournie ; produit les
  mêmes diagnostics et conserve le PLY d'entrée.
- Filtre de forme/isolement (aiguilles flottantes) : `--max-aspect-ratio R` et
  `--isolation-factor F` (à fournir ensemble, désactivé par défaut). Un splat est
  rejeté s'il est plus allongé que R (rapport max/min des axes) ET isolé (distance
  moyenne à ses 8 voisins > F × médiane de la scène). Via `train_block_spirula.sh` :
  `--shape-max-aspect-ratio` / `--shape-isolation-factor`, ou
  `POSTPROCESS_SHAPE_MAX_ASPECT_RATIO` / `POSTPROCESS_SHAPE_ISOLATION_FACTOR`.
  Sans effet si le mode d'export est `off`. Le pipeline blocs Spirula (`images_to_3dgs.sh`, aussi utilisé par Panoramax)
  transmet `POSTPROCESS_FILTER_MODE` (défaut `off`) et ces deux variables à chaque bloc.
- `--points` fournit les points COLMAP de référence pour la BBOX ; `--max-points`
  limite leur lecture et `--outlier-percent` sélectionne ceux utilisés pour ses bornes.
  `--dist` ajoute une marge dans le repère d'entraînement et `--bbox-sigma`
  règle le support des gaussiennes comparé à la boîte (défaut : 3).
- L'ancien argument sans effet `--radius-factor` a été supprimé de `export_ply.py`
  et des commandes générées. Le retirer des anciennes commandes d'export enregistrées.
  Il reste disponible dans `export_ply_legacy.py`, où il est encore utilisé.
- `--max-world-scale` : refusé avec le filtre contextuel, car il impose un seuil absolu.
- `--no-large-filter` : désactive le rejet des grands splats périphériques, sans
  désactiver la BBOX ni le filtre de forme optionnel.
- `--no-bbox-filter` : désactive la BBOX ; utile en mode diagnostic pour examiner
  les grands splats rejetés sans les mélanger aux rejets de la BBOX.
- `--no-surface-protection` : conserve le critère de grande taille en périphérie,
  mais supprime l'exception protégeant les surfaces cohérentes (`supported_large`).
  Cette option augmente les rejets ; elle est sans effet avec `--no-large-filter`.
- `--max-removal-fraction` (défaut `0.2`) limite les rejets cumulés des attributs
  invalides, de l'opacité et des filtres de forme et de grands splats appliqués,
  rapportés au nombre initial de splats. Un splat rejeté par les deux filtres
  ne compte qu'une fois ; les rejets BBOX ne comptent pas. L'export reste refusé
  si aucun splat ne subsiste. En mode diagnostic, les filtres géométriques ne
  sont pas appliqués ; les attributs invalides et le seuil d'opacité restent
  actifs et soumis au garde-fou.

## 5. Notes et informations complémentaires

`export_ply_legacy.py` applique un filtre par BBOX et un seuil global de taille,
avec ses garde-fous (avertissement au-delà de 10 %, filtre ignoré au-delà de 20 %).
Pour le réutiliser explicitement :

```bash
EXPORT_SCRIPT="$PWD/tools/export/export_ply_legacy.py" \
  bash tools/training/backends/train_block_spirula.sh --sparse-dir ... --images-dir ... --output-dir ...
```

Cet exporteur accepte `MAX_WORLD_SCALE` via le lanceur. Cette surcharge peut
retirer de grands splats de route : elle ne convient pas pour évaluer le filtre
contextuel sur des blocs.

Pour réexporter un entraînement existant, relancer la même commande
`train_block_spirula.sh` **sans `--clean`** : le checkpoint final est réutilisé,
sans nouvel entraînement, et le `.splat` est remplacé.
Pour récupérer les splats supprimés par un export précédent, il faut
réexporter depuis le checkpoint PLY : filtrer un `.splat` existant ne peut pas
recréer les splats manquants.

```bash
python3 -m unittest discover -s tests/export -p 'test_*.py'
```

La conversion `.splat` vers 3D Tiles est documentée dans
[`export_3dtiles.md`](export_3dtiles.md).
