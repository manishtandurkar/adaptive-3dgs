"""Summarise a benchmark directory written by tools/run_bench.py.

For every mode and phase (calm, pressure, recover) reports the detail level, GPU
memory, render and frame times, frames over 33 ms, and the image quality that detail
level costs (PSNR/SSIM/LPIPS against full detail, looked up from a tier sweep made with
the `tier_sweep` example and tools/tier_quality.py). Writes report.csv and
timeline.png into the benchmark directory.

Usage:
    python tools/bench_report.py logs/bench_2026-10-21_m5_bonsai_memory \
        --tiers logs/2026-10-21_m5_bonsai_tiers_order_opacity/summary.csv
"""

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

LINE = "#2a78d6"
SHADE = "#f0efec"
INK = "#0b0b0b"
INK_2 = "#52514e"


def quality_lookup(tiers: pd.DataFrame, fraction: np.ndarray, column: str, full: float) -> np.ndarray:
    t = tiers.sort_values("tier")
    x = t["tier"].to_numpy()
    y = t[column].to_numpy(dtype=float, copy=True)
    y[x >= 1.0] = full
    return np.interp(fraction, x, y)


def phases(events: pd.DataFrame, mode: str) -> dict[str, tuple[float, float]]:
    e = events[events["mode"] == mode].set_index("phase")["t_s"]
    if "pressure" in e:
        return {"calm": (5.0, e["pressure"]), "pressure": (e["pressure"], e["release"]),
                "recover": (e["release"], e["end"])}
    return {"sustained": (e["sustained"], e["end"])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bench_dir", type=Path)
    parser.add_argument("--tiers", type=Path, required=True, help="summary.csv from tools/tier_quality.py")
    args = parser.parse_args()

    events = pd.read_csv(args.bench_dir / "events.csv")
    tiers = pd.read_csv(args.tiers)
    modes = list(dict.fromkeys(events["mode"]))
    rows = []
    runs = {}
    for mode in modes:
        path = args.bench_dir / f"{mode.replace(':', '_')}.csv"
        if not path.exists():
            continue
        d = pd.read_csv(path)
        d["t_s"] = d["t_ms"] / 1000.0
        total = d["num_splats"].max()
        d["fraction"] = d["num_splats"] / total
        d["psnr"] = quality_lookup(tiers, d["fraction"].fillna(1.0), "psnr_mean", np.inf)
        d["ssim"] = quality_lookup(tiers, d["fraction"].fillna(1.0), "ssim_mean", 1.0)
        d["lpips"] = quality_lookup(tiers, d["fraction"].fillna(1.0), "lpips_mean", 0.0)
        runs[mode] = d
        for name, (a, b) in phases(events, mode).items():
            p = d[(d["t_s"] >= a) & (d["t_s"] < b)]
            ui = p["ui_frame_ms"].dropna()
            rows.append({
                "mode": mode,
                "phase": name,
                "seconds": round(b - a, 1),
                "detail_pct_mean": 100 * p["fraction"].mean(),
                "detail_pct_min": 100 * p["fraction"].min(),
                "gpu_alloc_mb_median": p["gpu_alloc_bytes"].median() / 2**20,
                "sys_free_pct_min": p["sys_mem_free_pct"].min(),
                "sys_pressure_max": p["sys_mem_pressure"].max(),
                "thermal_max": p["thermal_state"].max(),
                "render_ms_p50": p["render_ms"].median(),
                "render_ms_p95": p["render_ms"].quantile(0.95),
                "ui_frame_ms_p95": ui.quantile(0.95),
                "ui_frames_over_33ms_pct": 100 * (ui > 33.3).mean() if len(ui) else np.nan,
                "renders_per_s": p["render_count"].sum() / max(b - a, 1e-6),
                "psnr_mean": p["psnr"].replace(np.inf, np.nan).mean(),
                "ssim_mean": p["ssim"].mean(),
                "lpips_mean": p["lpips"].mean(),
            })

    report = pd.DataFrame(rows)
    report.to_csv(args.bench_dir / "report.csv", index=False, float_format="%.3f")
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(report.round(2).to_string(index=False))

    metrics = [("fraction", "Detail (%)", 100.0), ("gpu_alloc_bytes", "GPU alloc (MB)", 1 / 2**20),
               ("sys_mem_free_pct", "System free (%)", 1.0), ("render_ms", "Render (ms)", 1.0)]
    fig, axes = plt.subplots(len(metrics), len(runs), figsize=(2.6 * len(runs), 1.9 * len(metrics)),
                             sharex=True, sharey="row", squeeze=False)
    for col, (mode, d) in enumerate(runs.items()):
        ph = phases(events, mode)
        for row, (column, label, scale) in enumerate(metrics):
            ax = axes[row][col]
            if "pressure" in ph:
                ax.axvspan(*ph["pressure"], color=SHADE, zorder=0, lw=0)
            ax.plot(d["t_s"], d[column] * scale, color=LINE, lw=1.5)
            ax.grid(axis="y", color=SHADE, lw=0.8)
            for side in ("top", "right"):
                ax.spines[side].set_visible(False)
            for side in ("left", "bottom"):
                ax.spines[side].set_color(INK_2)
            ax.tick_params(colors=INK_2, labelsize=8)
            if col == 0:
                ax.set_ylabel(label, color=INK, fontsize=9)
            if row == 0:
                ax.set_title(mode, color=INK, fontsize=10)
            if row == len(metrics) - 1:
                ax.set_xlabel("time (s)", color=INK_2, fontsize=8)
    fig.suptitle("Shaded: induced memory pressure", color=INK_2, fontsize=9, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(args.bench_dir / "timeline.png", dpi=160)
    print(f"wrote {args.bench_dir / 'report.csv'} and timeline.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
