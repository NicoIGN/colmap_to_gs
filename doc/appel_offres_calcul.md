# Dimensionnement du calcul — images 360° vers 3D Gaussian Splatting

## 1. Objet

Reconstruire une scène 3D Gaussian Splatting (`.splat`) à partir d'images panoramiques 360°, sur le cluster HPC jz.

## 2. Données d'entrée

- Caméra : Ladybug, images équirectangulaires de **8192 × 4096 px**.
- Jeu mesuré : 29 019 images, 118,3 Gio au total (≈ 4,4 Mo par image).

## 3. Serveur de calcul : jz

| Élément | Valeur |
|---|---|
| Ordonnanceur | Slurm |
| GPU | NVIDIA A40, 46 Go de VRAM, 1 GPU par tâche |
| CPU | 2× AMD EPYC, 48 cœurs par nœud (12 cœurs par GPU) |
| RAM | 503 Go par nœud ; 64 Go demandés par tâche (défaut) |
| Stockage | NVMe local, système de fichiers partagé Lustre `/shared` |
| Limite de temps par tâche | 48 h (défaut) |

## 4. Pipeline

Images → SfM (COLMAP, masques optionnels) → entraînement 3DGS → export `.splat`.

Le jeu est traité en **mode grille** : il est découpé en dalles, et chaque dalle est une tâche Slurm indépendante sur 1 GPU.

## 5. Nombre de tâches

| Élément | Valeur mesurée |
|---|---|
| Dalles prévues | 110 |
| Dalles calculées (splat exporté) | 51 |
| Dalles vides, ignorées | 57 |
| Dalles en échec | 2 |

Le calcul était partiel au moment de la mesure. Chaque dalle exportée produit un `.splat` d'environ 88 Mio en moyenne.

## 6. Temps de traitement

Mesure sur les 66 exécutions racines terminées, soit 221 h de temps cumulé.

| Étape | Temps cumulé | Part |
|---|---|---|
| Entraînement 3DGS | 148 h | 51 % |
| Masques SfM et entraînement | 69 h | 24 % |
| Production COLMAP | 68 h | 23 % |
| Autres étapes | < 5 h | < 2 % |

Soit **≈ 17 s par image traitée** (46 866 images, une même image pouvant appartenir à plusieurs dalles par les marges).

### 6.1 Dalle la plus dense (`Paris_tile_002_004`)

| Élément | Valeur mesurée |
|---|---|
| Images sélectionnées | 4 527 |
| Points SfM (sparse) | 1 222 574 |
| Durée du run réussi | 6 h 30 min (23 404 s), soit ≈ 5,2 s par image |
| Entraînement 3DGS (bloc unique) | 6 h 20 min (22 805 s) |
| Splats exportés | 1 981 555 (63,4 Mo) |


## 7. Volumes de sortie

| Élément | Valeur mesurée |
|---|---|
| Fichiers `.splat` | 52 |
| Volume total | 4,51 Gio |
| Taille moyenne par `.splat` | ≈ 89 Mio |

## 7.1 Paramètres d'entraînement : grille test 200 m × 200 m

Grille de 4 dalles de 100 m (4 ha), 6 214 images. Les coûts sont exprimés en heures par hectare.

**Coût fixe (Masques, SfM, prétraitement) : ≈ 0,09 h/ha**, indépendant des paramètres.

**Coût de l'entraînement 3DGS (h/ha) selon le nombre d'itérations et le nombre de splats maximum :**

| Itérations \ Splats max | 2 000 000 | 4 000 000 |
|---|---|---|
| 10 000 | — | 2,2 |
| 20 000 | 1,9 (1 dalle sur 4) | 4,3 |
| 30 000 | 4,4 (3 dalles sur 4) | 6,2 |

Coûts = durée de l'étape « Entraînement 3DGS » ÷ 4 ha. Cases « — » : test non réalisé.
Pour `cap2000000_iter30000` et `cap2000000_iter20000`, une seule ou trois dalles sur quatre sont exportées : valeurs calculées sur les hectares réellement calculés (entraînement seul ; « Non ventilé » exclu).
Pour `cap4000000_iter10000` et `cap4000000_iter20000`, les 4 runs sont terminés mais aucun `.splat` n'est exporté : valeurs à confirmer.

## 8. Limites

- Les chiffres ci-dessus portent sur un calcul partiel : ils seront à réactualiser à la fin du calcul complet.
- Les temps dépendent du nombre de dalles vides et des échecs.
