
#!/usr/bin/env python3
"""
Détection incrémentale des parties fixes d'un véhicule.

- Lecture progressive des images
- Une seule image chargée à la fois
- Variance temporelle calculée avec Welford
- Arrêt automatique à convergence du masque

Sorties :
  vehicle_mask.png
  stability_map.png
  overlay.png
"""

import argparse
from pathlib import Path

import cv2
import numpy as np


EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}


def normalize_exposure(gray, ref_low, ref_high):
    low, high = np.percentile(gray, [10, 90])

    if high - low < 1:
        return gray.astype(np.float32)

    result = (
        (gray.astype(np.float32) - low)
        * (ref_high - ref_low)
        / max(high - low, 1)
        + ref_low
    )

    return np.clip(result, 0, 255)


def clean_mask(mask, kernel_size):
    k = max(1, kernel_size)
    if k % 2 == 0:
        k += 1

    kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (k, k)
    )

    mask = cv2.morphologyEx(
        mask, cv2.MORPH_CLOSE, kernel
    )
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_OPEN, kernel
    )

    return mask


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("input", help="Dossier des panoramiques")
    parser.add_argument("--output", default="vehicle_masks")

    parser.add_argument("--scale", type=float, default=0.25)
    parser.add_argument("--threshold", type=float, default=12)

    parser.add_argument("--min-images", type=int, default=50)
    parser.add_argument("--check-every", type=int, default=10)
    parser.add_argument("--patience", type=int, default=3)

    parser.add_argument(
        "--convergence",
        type=float,
        default=0.005,
        help="Fraction maximale de pixels modifiés (0.005 = 0.5%%)"
    )

    parser.add_argument("--max-images", type=int, default=0)
    parser.add_argument("--kernel", type=int, default=5)

    args = parser.parse_args()

    input_dir = Path(args.input)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    files = sorted(
        p for p in input_dir.iterdir()
        if p.suffix.lower() in EXTENSIONS
    )

    if not files:
        raise RuntimeError("Aucune image trouvée.")

    if args.max_images > 0:
        files = files[:args.max_images]

    print(f"[INFO] Images disponibles : {len(files)}")

    mean = None
    M2 = None
    previous_mask = None

    convergence_count = 0
    processed = 0
    reference_image = None
    original_size = None

    for index, path in enumerate(files):

        image = cv2.imread(str(path))

        if image is None:
            print(f"[WARN] Image illisible : {path.name}")
            continue

        h, w = image.shape[:2]

        if original_size is None:
            original_size = (w, h)
            reference_image = image.copy()

        elif original_size != (w, h):
            raise RuntimeError(
                f"Dimensions différentes : {path.name}"
            )

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

        small = cv2.resize(
            gray,
            None,
            fx=args.scale,
            fy=args.scale,
            interpolation=cv2.INTER_AREA
        )

        # Référence d'exposition initiale
        if mean is None:
            ref_low, ref_high = np.percentile(
                small, [10, 90]
            )

            mean = np.zeros(small.shape, dtype=np.float32)
            M2 = np.zeros(small.shape, dtype=np.float32)

        # Normalisation de l'exposition
        frame = normalize_exposure(
            small, ref_low, ref_high
        )

        # Mise à jour incrémentale de Welford
        processed += 1

        delta = frame - mean
        mean += delta / processed
        delta2 = frame - mean
        M2 += delta * delta2

        # Contrôle périodique
        if (
            processed < args.min_images
            or processed % args.check_every != 0
        ):
            continue

        variance = M2 / max(processed - 1, 1)
        std = np.sqrt(np.maximum(variance, 0))

        # Faible variance = zone potentiellement fixe
        mask = (std <= args.threshold).astype(np.uint8) * 255

        mask = clean_mask(mask, args.kernel)

        # Comparaison avec le masque précédent
        if previous_mask is not None:

            changed = np.count_nonzero(
                mask != previous_mask
            )

            total = mask.size
            change_ratio = changed / total

            print(
                f"[INFO] {processed} images | "
                f"pixels modifiés : {change_ratio * 100:.3f}%"
            )

            if change_ratio <= args.convergence:
                convergence_count += 1
            else:
                convergence_count = 0

            if convergence_count >= args.patience:
                print(
                    f"[OK] Convergence atteinte après "
                    f"{processed} images."
                )
                break

        else:
            print(
                f"[INFO] Premier contrôle après "
                f"{processed} images."
            )

        previous_mask = mask.copy()

    if processed < 2:
        raise RuntimeError("Pas assez d'images valides.")

    # Calcul final
    variance = M2 / max(processed - 1, 1)
    std = np.sqrt(np.maximum(variance, 0))

    mask = (std <= args.threshold).astype(np.uint8) * 255
    mask = clean_mask(mask, args.kernel)

    # Retour à la résolution originale
    width, height = original_size

    mask_full = cv2.resize(
        mask, (width, height),
        interpolation=cv2.INTER_NEAREST
    )

    stability = np.clip(
        std * 3, 0, 255
    ).astype(np.uint8)

    stability_full = cv2.resize(
        stability, (width, height),
        interpolation=cv2.INTER_LINEAR
    )

    # Superposition rouge
    overlay = reference_image.copy()
    selected = mask_full > 0

    overlay[selected] = (
        0.5 * overlay[selected].astype(np.float32)
        + 0.5 * np.array([0, 0, 255])
    ).astype(np.uint8)

    cv2.imwrite(
        str(output_dir / "vehicle_mask.png"),
        mask_full
    )

    cv2.imwrite(
        str(output_dir / "stability_map.png"),
        stability_full
    )

    cv2.imwrite(
        str(output_dir / "overlay.png"),
        overlay
    )

    print()
    print("[OK] Analyse terminée")
    print(f"[OK] Images traitées : {processed}")
    print(f"[OK] Images restantes non lues : {len(files) - processed}")
    print(f"[OK] Résultats : {output_dir}")


if __name__ == "__main__":
    main()
