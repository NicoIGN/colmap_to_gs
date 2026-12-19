# Le Gaussian Splatting (3DGS)

## 1. Définition

Le **3D Gaussian Splatting (3DGS)** est une technique de représentation et de rendu de scènes 3D à partir d'un ensemble d'images prises depuis différents points de vue.

Cette méthode, présentée en 2023 par des chercheurs de l'[INRIA](https://www.inria.fr/) (Institut national de recherche en sciences et technologies du numérique), permet de reconstruire l'apparence d'une scène réelle et de générer de nouvelles vues en temps réel sur un matériel adapté.

Contrairement aux maillages 3D classiques, qui représentent les objets par des surfaces constituées de triangles, le Gaussian Splatting représente la scène par un ensemble de gaussiennes tridimensionnelles.

![Exemple de gaussienne](technopitch/images/splat.png)

## 2. Principe des gaussiennes

Chaque gaussienne est caractérisée par plusieurs paramètres :

- **Position** : coordonnées dans l'espace 3D.
- **Échelle** : dimensions de la gaussienne selon ses trois axes.
- **Orientation** : rotation dans l'espace.
- **Opacité** : contribution de la gaussienne au rendu.
- **Couleur** : apparence pouvant varier selon la direction d'observation, notamment grâce aux harmoniques sphériques.

Les gaussiennes peuvent ainsi prendre des formes ellipsoïdales et s'adapter à la géométrie et à l'apparence des éléments de la scène.

Lors du rendu, elles sont projetées dans le plan de l'image puis combinées en tenant compte de leur opacité et de leur ordre de visibilité.

## 3. Reconstruction d'une scène

La production d'un modèle 3DGS repose généralement sur les étapes suivantes :

1. Acquisition de photographies ou extraction d'images d'une vidéo.
2. Estimation des positions et orientations des caméras par photogrammétrie (SfM).
3. Initialisation des gaussiennes à partir du nuage de points 3D.
4. Optimisation des paramètres des gaussiennes par comparaison entre les images de référence et les images synthétisées.
5. Export du modèle et visualisation depuis de nouveaux points de vue.

![Reconstruction SfM](technopitch/images/sfm.jpg)

## 4. Comparaison avec les autres représentations 3D

| Représentation | Principe |
|---|---|
| Nuage de points | Ensemble de points 3D, éventuellement colorés |
| Maillage 3D | Surfaces constituées de polygones |
| NeRF | Représentation du champ de radiance par un réseau de neurones |
| Gaussian Splatting | Ensemble de gaussiennes 3D optimisées pour le rendu |

Le Gaussian Splatting privilégie la restitution de l'apparence visuelle de la scène. Il ne constitue pas nécessairement une représentation géométrique exacte des surfaces physiques.

## 5. Avantages et limitations

### Avantages

- Rendu photoréaliste et interactif.
- Restitution de détails complexes, comme la végétation et les textures.
- Possibilité de produire de nouvelles vues à partir des images acquises.
- Visualisation en temps réel sur un matériel adapté.

### Limitations

- Entraînement nécessitant des ressources de calcul importantes.
- Modèles pouvant contenir plusieurs millions de gaussiennes.
- Consommation mémoire importante pour les grandes scènes.
- Présence possible d'artefacts dans les zones insuffisamment observées.
- Géométrie ne permettant pas directement de garantir des mesures métriques précises.

## 6. Application à la cartographie 3D

Dans le cadre de ce projet, le Gaussian Splatting est utilisé pour reconstruire et visualiser des environnements urbains à partir de photographies géolocalisées.

Le géoréférencement permet de positionner les modèles dans un système de coordonnées géographiques ou projetées et de les superposer à d'autres données :

- Nuages de points LiDAR.
- Bâtiments 3D.
- Données vectorielles géographiques.
- Trajectoires d'acquisition.

## 7. Références

### Publications scientifiques

- Kerbl, B., Kopanas, G., Leimkühler, T. et Drettakis, G. (2023). **3D Gaussian Splatting for Real-Time Radiance Field Rendering**. ACM Transactions on Graphics, SIGGRAPH 2023.
  - [Site officiel du projet](https://repo-sam.inria.fr/fungraph/3d-gaussian-splatting/)
  - [Publication scientifique sur arXiv](https://arxiv.org/abs/2308.04079)
  - [Article complet (PDF)](https://repo-sam.inria.fr/fungraph/3d-gaussian-splatting/3d_gaussian_splatting_low.pdf)

### Logiciels et implémentations

- **[GraphDeco / Inria](https://github.com/graphdeco-inria/gaussian-splatting)** : implémentation de référence du Gaussian Splatting présentée dans la publication de 2023.

- **[Spirula Studio](https://github.com/harry7557558/spirula-studio)** : logiciel de reconstruction et d'entraînement 3DGS utilisant Vulkan ou CUDA, compatible avec les GPU NVIDIA, AMD, Intel et Apple.
  - [Dépôt GitHub](https://github.com/harry7557558/spirula-studio)

- **[Nerfstudio](https://github.com/nerfstudio-project/nerfstudio)** : framework de reconstruction et de rendu de scènes 3D intégrant notamment la méthode Gaussian Splatting Splatfacto.
  - [Documentation officielle](https://docs.nerf.studio/)
  - [Documentation de Splatfacto](https://docs.nerf.studio/nerfology/methods/splat.html)

### Documentation et ressources

- [Wikipédia — Gaussian Splatting](https://fr.wikipedia.org/wiki/Gaussian_splatting)
- [Wikipedia — Gaussian splatting (anglais)](https://en.wikipedia.org/wiki/Gaussian_splatting)
