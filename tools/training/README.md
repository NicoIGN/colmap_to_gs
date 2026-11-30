# Entraînement d'un bloc

[Retour à la documentation générale](../../doc/guide_utilisateur.md)

**Objectif.** Entraîner les gaussiennes d'un bloc, indépendamment de la méthode SfM.

**Organisation.** `train_block.sh` choisit le backend selon `TRAIN_BACKEND`
(`spirula` par défaut, ou `nerfstudio`) et lance `backends/` :

| Backend | Script | Rôle |
|---|---|---|
| `spirula` | `backends/train_block_spirula.sh` | Entraînement Spirula, export `export_ply.py` |
| `nerfstudio` | `backends/train_block_nerfstudio.py` | Entraînement Nerfstudio sur le bloc |

Hors dispatch par bloc, `backends/train_scene_nerfstudio.sh` entraîne une scène
unique avec Splatfacto ; il est appelé par `tools/libs/scripts/run.sh`.

Les utilitaires partagés restent dans `tools/libs/` (`scripts/` pour le shell,
`python/` pour `pipeline_lock.py`, `nerfstudio_runtime.py`).

### Budgets par image

`TRAIN_SP_SPLATS_PER_IMAGE` limite le budget Spirula aux images enregistrées du modèle
d'entraînement. La formule et le paramètre de nettoyage après réussite sont décrits dans
[le guide utilisateur](../../doc/guide_utilisateur.md#3-préparer-les-données-et-lancer-un-calcul).
