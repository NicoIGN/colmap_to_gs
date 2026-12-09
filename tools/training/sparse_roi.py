"""Écrit une région ROI Spirula (boîte) couvrant les points 3D du sparse, dilatée depuis son centre."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sfm"))
from colmap_split_blocks import read_points3d_binary, read_points3d_text


def sparse_points(sparse):
    sparse = Path(sparse)
    if (sparse / "points3D.bin").is_file():
        points = read_points3d_binary(sparse / "points3D.bin")
    elif (sparse / "points3D.txt").is_file():
        points = read_points3d_text(sparse / "points3D.txt")
    else:
        raise ValueError(f"points3D absent dans {sparse}.")
    if not points:
        raise ValueError(f"Aucun point 3D dans {sparse}.")
    return np.array([point.xyz for point in points.values()], dtype=np.float64)


def sparse_roi(sparse, dilate):
    if not dilate >= 0:
        raise ValueError("La dilatation doit être positive ou nulle.")
    xyz = sparse_points(sparse)
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    center = (low + high) / 2
    half = (high - low) / 2 * (1 + dilate)
    return {
        "type": "box",
        "center": center.tolist(),
        "half": half.tolist(),
        "rotation": [1, 0, 0, 0, 1, 0, 0, 0, 1],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sparse", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dilate", type=float, required=True)
    args = parser.parse_args()
    try:
        region = sparse_roi(args.sparse, args.dilate)
    except (OSError, ValueError, EOFError) as error:
        parser.exit(1, f"[ERREUR] Région ROI du sparse : {error}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(region, indent=2) + "\n")
    print(f"[roi] boîte du sparse dilatée de {args.dilate:g} : {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
