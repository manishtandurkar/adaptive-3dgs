"""Image quality of each detail tier against the full-detail render.

Reads the PNGs and CSV written by Brush's `tier_sweep` example, computes PSNR, SSIM
and LPIPS (AlexNet) of every tier against tier 1.00 for the same view, and writes
`quality.csv` (per view) and `summary.csv` (per tier, joined with render time and
memory) into the sweep directory.

Usage:
    python tools/tier_quality.py logs/2026-10-21_m5_bonsai_tiers [--mode slice]
"""

import argparse
import sys
from pathlib import Path

import lpips
import numpy as np
import pandas as pd
import torch
from PIL import Image
from skimage.metrics import peak_signal_noise_ratio, structural_similarity


def load(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0


def to_lpips(img: np.ndarray, device: torch.device) -> torch.Tensor:
    return torch.from_numpy(img).permute(2, 0, 1)[None].to(device) * 2.0 - 1.0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sweep_dir", type=Path)
    parser.add_argument("--mode", default="slice")
    args = parser.parse_args()

    ref_dir = args.sweep_dir / "tier_1.00"
    tier_dirs = sorted((d for d in args.sweep_dir.glob("tier_*") if d.is_dir()), reverse=True)
    if not ref_dir.is_dir():
        print(f"missing reference renders in {ref_dir}", file=sys.stderr)
        return 1

    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
    net = lpips.LPIPS(net="alex", verbose=False).to(device).eval()

    rows = []
    for ref_path in sorted(ref_dir.glob("*.png")):
        ref = load(ref_path)
        ref_t = to_lpips(ref, device)
        for tier_dir in tier_dirs:
            img = load(tier_dir / ref_path.name)
            with torch.no_grad():
                lp = float(net(ref_t, to_lpips(img, device)).item())
            rows.append({
                "tier": float(tier_dir.name.removeprefix("tier_")),
                "view": ref_path.stem,
                "psnr": peak_signal_noise_ratio(ref, img, data_range=1.0),
                "ssim": structural_similarity(ref, img, channel_axis=2, data_range=1.0),
                "lpips": lp,
            })

    quality = pd.DataFrame(rows)
    quality.to_csv(args.sweep_dir / "quality.csv", index=False)

    timing = pd.read_csv(args.sweep_dir / f"tiers_{args.mode}.csv")
    perf = timing.groupby("tier").agg(
        num_splats=("num_splats", "first"),
        render_ms=("render_ms_median", "median"),
        num_intersections=("num_intersections", "median"),
        burn_reserved_mb=("burn_bytes_reserved", lambda s: s.max() / 2**20),
        metal_alloc_mb=("metal_alloc_bytes", lambda s: s.max() / 2**20),
    )
    finite = quality.replace([np.inf], np.nan)
    qual = finite.groupby("tier").agg(
        psnr_mean=("psnr", "mean"),
        psnr_min=("psnr", "min"),
        ssim_mean=("ssim", "mean"),
        lpips_mean=("lpips", "mean"),
    )
    summary = perf.join(qual).sort_index(ascending=False)
    summary.to_csv(args.sweep_dir / "summary.csv", float_format="%.4f")
    with pd.option_context("display.width", 200, "display.max_columns", 20):
        print(summary.round(3).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
