# Dimensionnement du calcul — reconstruction 3D Gaussian Splatting

Ce document décrit les besoins de calcul de la chaîne `colmap_to_gs` (images, vidéos ou Panoramax → 3DGS) pour un appel d'offres. Les champs marqués **[À RENSEIGNER]** doivent être complétés à partir de runs de référence (`pipeline_report.json`, voir `tools/libs/python/PIPELINE_REPORT.md`).

## 1. Objet

Fournir un serveur de calcul capable d'exécuter la chaîne en lots, sur des jeux de données allant de quelques centaines d'images à plusieurs dizaines de milliers, avec ordonnancement par Slurm.

## 2. Chaîne de traitement

- **Entrées** : photos, vidéos (extraction de trames), ou images Panoramax téléchargées.
- **Étapes** : masques optionnels (segmentation), SfM (HLOC, Spirula, COLMAP ou Nerfstudio), géoréférencement GPS/GPX, découpage en blocs, entraînement 3DGS par bloc, fusion, export (`.splat`, `.ply`, `.sog`, `.ksplat`).
- **Mode grille** (`--grid`) : le jeu est découpé en dalles selon `GRID_BBOX` et `GRID_TILE_SIZE` ; chaque dalle est traitée comme un pipeline complet.

## 3. Serveur de calcul attendu

| Ressource | Besoin | Source dans le dépôt |
|---|---|---|
| Ordonnanceur | Slurm 26.05.2 ; partitions `jz`, `jz-nvme`, `recherche` | `config/defaults/slurm.default.sh` ; guide HPC jz |
| GPU par tâche | 1 GPU NVIDIA par bloc actif (CUDA requis pour l'entraînement et la densification MVS) | `SLURM_GPU_TYPE`, `NUM_GPUS` ; `doc/lancement_bash_slurm.md` |
| Type de GPU | NVIDIA A40, 46 Go de VRAM, driver 580.x, CUDA 13.0 | Guide HPC jz |
| Mémoire système (RAM) par job | 64 Go par défaut (`SLURM_MEMORY`) ; nœud : 503 Go | Guide HPC jz |
| CPU par job | 12 cœurs par GPU (un domaine NUMA par GPU, BIOS NPS2) ; 44 CPU max par nœud (`max_cpus_per_node`) | Guide HPC jz |
| Limite de temps par job | 48 h par défaut (limite par job, pas durée garantie) | `SLURM_TIME_LIMIT` |
| Concurrence | `NUM_GPUS` blocs simultanés ; chaque bloc réserve son GPU, ses CPU et sa RAM | `doc/lancement_bash_slurm.md` |
| Stockage | NVMe `$STORE_FAST`, HDD `$STORE_SLOW` (jz uniquement), Lustre `/shared` ~43 To ; voir section 5 | Guide HPC jz |
| Système | Linux, Python 3.12, CUDA compatible avec PyTorch et COLMAP | `copilot/conda_env.yml` |

### 3.1 Parc de calcul jz

| Partition | Nœuds | GPU A40 | CPU / nœud | RAM / nœud | Stockage local | Accès |
|---|---|---|---|---|---|---|
| `jz-nvme` (défaut) | DEL2404S0[02-04] (3) | 3 × 3 = 9 | 2× EPYC 74F3, 48 cœurs | 503 Go | 4× 3,5 To NVMe (≈14 To LVM) `$STORE_FAST` | tous |
| `jz` | DEL2212S017, DEL2212S0[25-26] (3) | 3 × 3 = 9 | 2× EPYC 7413, 48 cœurs | 503 Go | 1× 10,9 To HDD `$STORE_SLOW` + ≈4,4 To NVMe `$STORE_FAST` | tous |
| `recherche` | DEL2304S003 (1) | 3 | EPYC 7413, 48 cœurs | 512 Go | ≈4,4 To NVMe `$STORE_FAST` | membres de la recherche ; autres en `--qos=preemptible` |
| `jz-cpu` | DEL2212S049 (1) | — | — | — | — | `slurm_admin`, `slurm_user` |

Mesures sur la partition `jz` (grille RueMartyrs, `SLURM_PARTITION="jz"`, 158 runs, 38 983 images, voir section 6) : 197 h cumulées sur les runs racines, soit 18,2 s par image. Le temps d'entraînement représente 12,4 s par image, les masques 5,6 s et la production COLMAP 5,4 s.

Total GPU accessibles hors `recherche` : 18 A40. Réseau : 2× 10G bond0 LACP, TCP. Lustre TCP uniquement.

Extension prévue : 6 nœuds supplémentaires (DEL2212S0[18-23]), sans date de mise en service, ajouteront des GPU et environ 66 To de capacité Lustre. Ils ne sont pas comptés ici.

Les nœuds sont en BIOS NPS2 : 4 domaines NUMA × 12 cœurs, un GPU par domaine. Le dimensionnement de référence est donc 12 cœurs et 1 GPU par bloc, sans dépasser 44 CPU par nœud. Chaque compte Slurm (`simv`, `recherche`, `others`) fixe ses QOS ; un job sans association valide est refusé à la soumission.

## 4. Nombre de tâches

Pour un run donné, les tâches Slurm sont :

- **Images / vidéos** : une tâche de préparation (masques, SfM, découpage), puis une tâche GPU par bloc d'entraînement (`SPLIT_NUM_BLOCKS` blocs), puis une tâche de fusion/export.
- **Masques** : une tâche GPU par politique de masque active (deux au maximum).
- **Grille** : une tâche `grid-prep` puis un tableau de tâches (job array `grid-<source>`), une par dalle.
- **Panoramax** : téléchargement, puis une tâche par dalle ou bloc.

Formule indicative pour l'entraînement :

```
nombre de tâches GPU ≈ nombre de dalles × SPLIT_NUM_BLOCKS
```

| Scénario | Entrée | Dalles | Blocs / dalle | Tâches GPU | Statut |
|---|---|---|---|---|---|
| Petit jeu | [À RENSEIGNER] images | 1 | [À RENSEIGNER] | [À RENSEIGNER] | [À RENSEIGNER] |
| Jeu moyen | [À RENSEIGNER] | [À RENSEIGNER] | [À RENSEIGNER] | [À RENSEIGNER] | [À RENSEIGNER] |
| Grand jeu | [À RENSEIGNER] | [À RENSEIGNER] | [À RENSEIGNER] | [À RENSEIGNER] | [À RENSEIGNER] |

## 5. Volume de données

### 5.1 Entrées

- Images : 29 019 images dans `panoramas/` (uniquement des images), soit 118,27 Gio au total (mesuré avec `--image-dir`) ; poids moyen ≈ 4,2 Mio (≈ 4,1 Mo). Résolution [À RENSEIGNER]. Par km linéaire de trajectoire (14,54 km) : 1 996 images et environ 8,1 Gio.
- Trajectoire GPS (`positions_l93.geojson`, Lambert-93) : 29 018 points, soit 29 017 segments. Seuil de rejet à 2,00 m : 27 049 segments retenus, 1 968 rejetés. Longueur cumulée des segments retenus : **14,54 km linéaires** (médiane 0,19 m, moyenne 0,54 m, minimum 0,00 m, maximum 2,00 m, écart-type 0,63 m). Le nombre de points (29 018) est inférieur d'une unité au nombre d'images (29 019).
- Vidéos : [À RENSEIGNER] h, `NUM_FRAMES` trames extraites par vidéo.
- Panoramax : [À RENSEIGNER] images téléchargées.

### 5.2 Sorties

Les splats sont estimés à partir du plafond d'entraînement : `TRAIN_SP_CAP_MAX` = 2 000 000 splats **par bloc** (`config/defaults/train.default.sh`), soit jusqu'à 8 M avant fusion pour 4 blocs.

| Format | Taille par splat | Remarque |
|---|---|---|
| `.splat` | 32 octets | Mesuré par `tools/libs/python/pipeline_report.py` (`size // 32`) |
| `.ply`, `.sog`, `.ksplat` | [À RENSEIGNER] | Dépend du degré SH et de la compression |

Taille indicative d'un export `.splat` : `nombre de splats × 32 octets`. Exemple : 8 M splats ≈ 256 Mo. Volume mesuré sur la grille (50 fichiers `.splat`, `--splat-dir`) : 4,41 Gio, soit environ 0,30 Gio par km linéaire (14,54 km), et 3,7 % du volume d'entrée.

### 5.3 Intermédiaires

Par défaut, les intermédiaires sont conservés (`PIPELINE_CLEANUP_ON_SUCCESS=false`). Activer le nettoyage réduit le stockage final mais supprime les intermédiaires connus après succès.

Mesure de référence (RueMartyrs, 430 images 360°) :

| Dossier | Volume | % des artefacts | Contenu |
|---|---|---|---|
| `sfm/` | 1,5 Go | 35 % | `features.*` (1,3 Go) : points caractéristiques par image ; `matches.bin` (140 Mo) : correspondances entre paires d'images ; `sparse/` (80 Mo) : modèle épars reconstruit ; `sfm_mask_policy.json` : politique de masquage appliquée au SfM. |
| `geom/` | 1,4 Go | 32 % | Second espace de travail SfM (`geom/sfm/`, 1,4 Go) utilisé par la chaîne géométrique ; masques d'entraînement (`train_masks/`, 28 Mo) et de features (75 Ko) ; `inputs.json` (111 Ko), journaux et `pipeline_report.json`. |
| `gs/` | 1,0 Go | 23 % | Entraînement 3DGS : un sous-dossier par bloc (`block_<id>`) contenant le splat entraîné, puis les splats fusionnés et exportés. |
| Autres artefacts | ≈ 0,4 Go | 10 % | `georef/` (positions GPS, statistiques, trajectoires), `sparse_clean/` et `sparse_rejected/` (points filtrés/rejetés), `blocks/` (manifest des blocs), `feature_masks/` (masques), `logs/`. |

Total des intermédiaires et sorties hors images : 4,1 Go, soit ≈ 9,5 Mo par image. Les pourcentages sont calculés sur la somme des postes (≈ 4,3 Go), les arrondis des dossiers faisant écart avec le total mesuré.

### 5.4 Volume total estimé

| Poste | Volume |
|---|---|
| Entrées | 118,27 Gio (29 019 images) |
| Intermédiaires (SfM, blocs, checkpoints) | [À RENSEIGNER] |
| Sorties | 4,41 Gio (50 fichiers `.splat`) |
| **Total** | [À RENSEIGNER] (intermédiaires non mesurés sur la grille) |

## 6. Temps de traitement

Les durées sont enregistrées par phase dans `pipeline_report.json` (`duration_seconds`, `phases`). Un parent peut inclure le temps de ses enfants : ne pas additionner les durées.

Mesures sur la partition `jz` (grille RueMartyrs, 158 runs, 38 983 images ; `tools/export/summarize_pipeline_reports.py`) :

| Phase | Ressource | Durée de référence (jz) | Source |
|---|---|---|---|
| Extraction vidéo | CPU | non mesurée (aucune vidéo dans le jeu) | `phases` du rapport |
| Masques | GPU | 5,55 s par image (60 h cumulées) | idem |
| SfM (production COLMAP) | CPU/GPU | 5,42 s par image (59 h cumulées) ; filtrage de densité 0,16 s par image | idem |
| Entraînement par bloc | GPU | 12,43 s par image (135 h cumulées) | idem |
| Fusion / export | CPU | 0,02 s par image (fusion des splats et référence géographique) | idem |

Durée cumulée indicative : 18,2 s par image, soit environ 147 h de temps de runs pour 29 019 images (estimation linéaire). Ces valeurs cumulent les durées des runs : elles ne donnent pas le temps mural, qui dépend du nombre de tâches exécutées en parallèle. Les durées dépendent aussi du nombre d'images, de la résolution, de `TRAIN_SP_QUALITY` (`low` à `ultra`) et du GPU.

Ramenées au km linéaire de trajectoire (14,54 km) : 1 996 images par km, environ 13,6 h de temps de runs par km (48 900 s). Ce ratio utilise les 38 983 images et les 711 340 s des runs de la grille, rapportés aux 14,54 km des 29 019 images : il surestime donc légèrement le coût par km (les dalles se recouvrent et une même image peut être traitée dans plusieurs dalles).

Les 158 runs incluent 13 runs en cours et 5 échecs au moment de la mesure : les totaux sont donc partiels.

## 7. Hypothèses et limites

- Les durées de cette section ne sont valables que pour le matériel de référence utilisé lors des mesures.
- Les limites Slurm par job (48 h par défaut) imposent de découper les entraînements longs en blocs.
- La densification MVS (`COLMAP_USE_MVS`, défaut `false`) nécessite un COLMAP compilé avec CUDA et s'exécute sur Slurm uniquement.
- Les statistiques du rapport sont des compteurs d'artefacts, pas des métriques de qualité.
