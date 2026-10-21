"""Reorder a 3DGS .ply so the most important Gaussians come first.

After reordering, a lower detail tier is simply "render the first N rows", which is
what the runtime splat cap in Brush does. Every property is copied unchanged; only
the row order changes.

Importance is a view-independent score in the spirit of LightGaussian's global
significance, without the per-view hit counts:

    score = sigmoid(opacity) * clip(V / V_p90, 0, 1) ** beta,  V = prod(exp(scale_i))

Usage:
    python tools/order_gaussians.py scenes/bonsai/point_cloud.ply scenes/bonsai/point_cloud_ordered.ply
"""

import argparse
import sys
from pathlib import Path

import numpy as np
from plyfile import PlyData, PlyElement


def importance(vertex: np.ndarray, beta: float) -> np.ndarray:
    opacity = 1.0 / (1.0 + np.exp(-vertex["opacity"].astype(np.float64)))
    log_volume = sum(vertex[f"scale_{i}"].astype(np.float64) for i in range(3))
    volume = np.exp(log_volume - np.quantile(log_volume, 0.9))
    return opacity * np.clip(volume, 0.0, 1.0) ** beta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--beta", type=float, default=0.0, help="volume exponent; 0 = opacity only (best on bonsai), LightGaussian uses 0.1")
    args = parser.parse_args()

    ply = PlyData.read(str(args.input))
    vertex = ply["vertex"].data
    required = {"opacity", "scale_0", "scale_1", "scale_2"}
    missing = required - set(vertex.dtype.names)
    if missing:
        print(f"{args.input}: missing properties {sorted(missing)}", file=sys.stderr)
        return 1

    score = importance(vertex, args.beta)
    order = np.argsort(-score, kind="stable")
    ordered = vertex[order]

    others = [el for el in ply.elements if el.name != "vertex"]
    out = PlyData(
        [PlyElement.describe(ordered, "vertex")] + others,
        text=False,
        byte_order="<",
        comments=list(ply.comments) + [f"importance-ordered: opacity * volume^{args.beta}"],
    )
    out.write(str(args.output))

    s = score[order]
    n = len(s)
    print(f"{n} gaussians written to {args.output}")
    for frac in (1.0, 0.5, 0.25, 0.1):
        k = max(1, int(n * frac))
        print(f"  top {frac:>4.0%}: {k:>8d} rows, score >= {s[k - 1]:.4f}, {s[:k].sum() / s.sum():.1%} of total score")
    return 0


if __name__ == "__main__":
    sys.exit(main())
