"""Side-by-side before/after image of detail tiers for one view.

Takes the renders written by the `tier_sweep` example and the per-view metrics from
tools/tier_quality.py, and writes a strip with full detail first and each requested
tier after it, labelled with its splat share, PSNR and SSIM.

Usage:
    python tools/compare_tiers.py logs/2026-10-21_m5_bonsai_tiers_order_opacity DSCF5565 \
        --tiers 1.00 0.50 0.25 0.10 --out logs/compare_DSCF5565.png
"""

import argparse
import sys
from pathlib import Path

import pandas as pd
from PIL import Image, ImageDraw


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sweep_dir", type=Path)
    parser.add_argument("view")
    parser.add_argument("--tiers", nargs="+", default=["1.00", "0.50", "0.25", "0.10"])
    parser.add_argument("--width", type=int, default=640, help="width of each panel in pixels")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    quality = pd.read_csv(args.sweep_dir / "quality.csv")
    panels = []
    for tier in args.tiers:
        img = Image.open(args.sweep_dir / f"tier_{tier}" / f"{args.view}.png").convert("RGB")
        img = img.resize((args.width, round(img.height * args.width / img.width)))
        row = quality[(quality["view"] == args.view) & (quality["tier"].round(2) == float(tier))]
        if float(tier) >= 1.0 or row.empty:
            label = f"{float(tier):.0%} splats (reference)"
        else:
            label = f"{float(tier):.0%} splats  PSNR {row['psnr'].iloc[0]:.1f} dB  SSIM {row['ssim'].iloc[0]:.3f}"
        draw = ImageDraw.Draw(img)
        box = draw.textbbox((10, 10), label)
        draw.rectangle((box[0] - 6, box[1] - 4, box[2] + 6, box[3] + 4), fill=(0, 0, 0))
        draw.text((10, 10), label, fill=(255, 255, 255))
        panels.append(img)

    strip = Image.new("RGB", (sum(p.width for p in panels) + 8 * (len(panels) - 1), panels[0].height), "white")
    x = 0
    for p in panels:
        strip.paste(p, (x, 0))
        x += p.width + 8
    args.out.parent.mkdir(parents=True, exist_ok=True)
    strip.save(args.out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
