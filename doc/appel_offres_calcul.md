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
| Ordonnanceur | Slurm | `config/defaults/slurm.default.sh` |
| GPU par tâche | 1 GPU NVIDIA par bloc actif (CUDA requis pour l'entraînement et la densification MVS) | `SLURM_GPU_TYPE`, `NUM_GPUS` ; `doc/lancement_bash_slurm.md` |
| Type de GPU | Au moins 24 Go de VRAM recommandés **[À VALIDER]** ; modèle de référence utilisé : NVIDIA A40 | `doc/technopitch/draft.md` |
| Mémoire système (RAM) par job | 64 Go par défaut ; 128 Go pour les grands blocs **[À VALIDER]** | `SLURM_MEMORY` |
| CPU par job | 8 CPU (exemple de référence) **[À VALIDER]** | `doc/lancement_bash_slurm.md` |
| Limite de temps par job | 48 h par défaut (limite par job, pas durée garantie) | `SLURM_TIME_LIMIT` |
| Concurrence | `NUM_GPUS` blocs simultanés ; chaque bloc réserve son GPU, ses CPU et sa RAM | `doc/lancement_bash_slurm.md` |
| Stockage | Voir section 5 : entrées + intermédiaires + sorties | `PIPELINE_CLEANUP_ON_SUCCESS` (défaut `false`) |
| Système | Linux, Python 3.12, CUDA compatible avec PyTorch et COLMAP | `copilot/conda_env.yml` |

Le dimensionnement final dépend du nombre de jobs simultanés souhaité : `NUM_GPUS` × (CPU + RAM par job) donne la réservation minimale du nœud.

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

- Images : [À RENSEIGNER] images, taille moyenne [À RENSEIGNER] Mo, résolution [À RENSEIGNER].
- Vidéos : [À RENSEIGNER] h, `NUM_FRAMES` trames extraites par vidéo.
- Panoramax : [À RENSEIGNER] images téléchargées.

### 5.2 Sorties

Les splats sont estimés à partir du plafond d'entraînement : `TRAIN_SP_CAP_MAX` = 2 000 000 splats **par bloc** (`config/defaults/train.default.sh`), soit jusqu'à 8 M avant fusion pour 4 blocs.

| Format | Taille par splat | Remarque |
|---|---|---|
| `.splat` | 32 octets | Mesuré par `tools/libs/python/pipeline_report.py` (`size // 32`) |
| `.ply`, `.sog`, `.ksplat` | [À RENSEIGNER] | Dépend du degré SH et de la compression |

Taille indicative d'un export `.splat` : `nombre de splats × 32 octets`. Exemple : 8 M splats ≈ 256 Mo.

### 5.3 Intermédiaires

Par défaut, les intermédiaires sont conservés (`PIPELINE_CLEANUP_ON_SUCCESS=false`). Volume par run : [À RENSEIGNER] Go par tranche de [À RENSEIGNER] images. Activer le nettoyage réduit le stockage final mais supprime les intermédiaires connus après succès.

### 5.4 Volume total estimé

| Poste | Volume |
|---|---|
| Entrées | [À RENSEIGNER] |
| Intermédiaires (SfM, blocs, checkpoints) | [À RENSEIGNER] |
| Sorties | [À RENSEIGNER] |
| **Total** | [À RENSEIGNER] |

## 6. Temps de traitement

Les durées sont enregistrées par phase dans `pipeline_report.json` (`duration_seconds`, `phases`). Un parent peut inclure le temps de ses enfants : ne pas additionner les durées.

| Phase | Ressource | Durée de référence | Source |
|---|---|---|---|
| Extraction vidéo | CPU | [À RENSEIGNER] | `phases` du rapport |
| Masques | GPU | [À RENSEIGNER] | idem |
| SfM | CPU/GPU | [À RENSEIGNER] | idem |
| Entraînement par bloc | GPU | [À RENSEIGNER] | idem |
| Fusion / export | CPU | [À RENSEIGNER] | idem |

Durée totale indicative pour un jeu de référence : [À RENSEIGNER]. Les durées dépendent du nombre d'images, de la résolution, de `TRAIN_SP_QUALITY` (`low` à `ultra`) et du GPU.

## 7. Hypothèses et limites

- Les durées de cette section ne sont valables que pour le matériel de référence utilisé lors des mesures.
- Les limites Slurm par job (48 h par défaut) imposent de découper les entraînements longs en blocs.
- La densification MVS (`COLMAP_USE_MVS`, défaut `false`) nécessite un COLMAP compilé avec CUDA et s'exécute sur Slurm uniquement.
- Les statistiques du rapport sont des compteurs d'artefacts, pas des métriques de qualité.
