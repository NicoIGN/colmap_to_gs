"""Calcule le plafond de splats à partir des images enregistrées du modèle COLMAP."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sfm"))
from representative_models import count_registered_images


def splat_budget(sparse, cap_max, splats_per_image):
    sparse = Path(sparse)
    if cap_max <= 0 or splats_per_image <= 0:
        raise ValueError("Le plafond et TRAIN_SP_SPLATS_PER_IMAGE doivent être strictement positifs.")
    if (sparse / "images.bin").is_file():
        count = count_registered_images(sparse)
    else:
        from colmap_split_blocks import read_images_text

        count = len(read_images_text(sparse / "images.txt"))
    if count <= 0:
        raise ValueError(f"Aucune image enregistrée dans {sparse}.")
    return count, min(cap_max, count * splats_per_image)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sparse", type=Path, required=True)
    parser.add_argument("--cap-max", type=int, required=True)
    parser.add_argument("--splats-per-image", type=int, required=True)
    args = parser.parse_args()
    try:
        count, cap = splat_budget(args.sparse, args.cap_max, args.splats_per_image)
    except (OSError, ValueError, EOFError) as error:
        parser.exit(1, f"[ERREUR] Budget de splats : {error}\n")
    print(f"[budget] {count} images × {args.splats_per_image} : {cap} splats "
          f"(plafond {args.cap_max}).", file=sys.stderr)
    print(cap)


if __name__ == "__main__":
    main()
