# adaptive-3dgs

Resource-pressure-aware adaptive rendering for 3D Gaussian Splatting (3DGS).

A 3DGS renderer that adjusts its Gaussian budget live based on the device's own measured
state (GPU memory headroom, thermal/throttle state, power state, with frame time as a
supporting signal) rather than camera distance, network bandwidth, or a fixed budget. Final-year research project; the goal is a working system
plus a paper with benchmarked results.

## Status

Week 4. Adaptive policy running live on macOS. Windows work deferred.

- [x] Brush builds and renders the bonsai scene on macOS (Apple M5, Metal)
- [ ] Brush verified on the Windows test laptop (deferred)
- [x] Literature re-check: gap holds for 3DGS, claim narrowed (see `research.md`)
- [x] Resource monitor, macOS backend (`monitor/`, see `monitor/README.md`)
- [ ] Resource monitor, Windows backend (DXGI, NVML thermal): written, not yet tested on Windows
- [x] Importance-ordered scenes and runtime detail tiers with GPU eviction
- [x] Per-tier render time, memory and PSNR/SSIM/LPIPS on the M5
- [x] Adaptive policy in C++ with hysteresis and doctest tests (`policy/`), live in Brush
- [x] Baselines as `ADAPTIVE_MODE`s, benchmark harness, on-screen overlay
- [ ] Sustained thermal benchmark runs and Windows runs (need the hardware and an attended machine)

## System overview

| Component | Description | Language |
|---|---|---|
| Base renderer | [Brush](https://github.com/ArthurBrussee/brush) (forked, in `external/brush`) | Rust |
| Resource monitor | Samples GPU memory (DXGI on Windows, Metal on macOS), frame time, thermal/power | Rust |
| Adaptive policy | Maps monitor readings to a detail tier, with hysteresis (`policy/`) | C++ (Rust FFI) |
| Benchmark harness | Fixed-detail baseline vs. adaptive, same machine per pair; PSNR/SSIM/LPIPS | Python |
| Live demo | Fly-through with on-screen detail level, memory pressure, frame time | Rust |

## Repository layout

```
external/brush/        Brush renderer (git submodule, our fork)
monitor/               Resource-pressure monitor (Rust crate, linked into Brush)
policy/                Adaptive detail policy (C++ + Rust bindings, doctest tests)
tools/                 Scene ordering, tier quality metrics, memory and VRAM pressure generators
scripts/get_scenes.sh  Downloads pretrained scenes into scenes/
scenes/                Scene files (not committed)
CLAUDE.md              Project brief and conventions
```

## Setup

Windows teammates: follow the step-by-step guide in `instructions.md`.

### 1. Clone

```
git clone --recursive https://github.com/manishtandurkar/adaptive-3dgs
cd adaptive-3dgs
```

If you already cloned without `--recursive`: `git submodule update --init`

### 2. Install prerequisites

macOS:

- Xcode Command Line Tools, Homebrew, Git, CMake, Python 3.13
- Rust 1.88+: `brew install rustup && rustup default stable`

Windows:

- Latest GPU driver
- Git for Windows
- Visual Studio 2022 Build Tools with "Desktop development with C++" (install before Rust)
- Rust 1.88+ via [rustup](https://rustup.rs)
- CMake, Python 3.13 (add both to PATH)

No CUDA toolkit, conda, or WSL needed.

### 3. Python environment

```
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install numpy pandas matplotlib scipy pillow imageio opencv-python plyfile torch torchvision torchmetrics lpips scikit-image psutil tqdm wgpu
```

### 4. Download scenes

```
bash scripts/get_scenes.sh         # Windows: run from Git Bash
```

Downloads the Mip-NeRF 360 bonsai scene (pretrained 3DGS, 30k iterations, ~309 MB,
1.24M Gaussians) into `scenes/bonsai/`.

### 5. Build and run Brush

```
cd external/brush
cargo build --release              # first build takes ~10-15 min
```

```
./target/release/brush ../../scenes/bonsai/point_cloud.ply --with-viewer
```

On Windows the binary is `target\release\brush.exe`.

### 6. Adaptive rendering

Reorder the scene so the most important Gaussians come first (a lower tier then renders
the first N), and run Brush with the policy on:

```
.venv/bin/python tools/order_gaussians.py scenes/bonsai/point_cloud.ply scenes/bonsai/point_cloud_ordered.ply
cd external/brush
ADAPTIVE_MODE=policy ADAPTIVE_CONTINUOUS=1 ADAPTIVE_LOG=../../logs/run.csv RUST_LOG=info \
  ./target/release/brush --with-viewer ../../scenes/bonsai/point_cloud_ordered.ply
```

An overlay in the viewport shows the mode, detail level, GPU and system memory, thermal
state and render time. Other modes (the comparison baselines) are listed in
`monitor/README.md`. To induce memory pressure by hand, run
`.venv/bin/python tools/memhog.py --target-free-pct 25` in another terminal.

Benchmark every mode through the same scenario on this machine, then summarise:

```
.venv/bin/python tools/run_bench.py --scenario memory          # ~10 min, leave the window visible
.venv/bin/python tools/run_bench.py --scenario sustained --duration 900 --modes off thermal-step policy
.venv/bin/python tools/bench_report.py logs/bench_<date>_m5_bonsai_memory \
  --tiers logs/<tier sweep>/summary.csv
```

`bench_report.py` writes `report.csv` (per mode and phase: detail, GPU memory, render
and frame times, and the PSNR/SSIM/LPIPS that detail level costs) and `timeline.png`.

Per-tier measurements and a before/after image:

```
cargo run --release -p brush-app --example tier_sweep -- \
  --ply ../../scenes/bonsai/point_cloud_ordered.ply --cameras ../../scenes/bonsai/cameras.json \
  --out ../../logs/tiers_bonsai
cd ../.. && SSL_CERT_FILE=/etc/ssl/cert.pem .venv/bin/python tools/tier_quality.py logs/tiers_bonsai
.venv/bin/python tools/compare_tiers.py logs/tiers_bonsai DSCF5565 --out logs/compare.png
```

`SSL_CERT_FILE` is only needed the first time on a python.org Python, so LPIPS can download
its AlexNet weights.

The scene looks best when viewed from around the central table; views far from the
original capture cameras show floaters and smearing, which is expected for 3DGS.

## Rigor rules

- Every paper claim traces to a logged benchmark run.
- Baseline and adaptive runs are always paired on the same machine.
- Quality loss is reported with PSNR, SSIM, and LPIPS, evaluated from the original
  capture camera poses.

## Acknowledgements

Built on [Brush](https://github.com/ArthurBrussee/brush) by Arthur Brussee. Bonsai scene
from Mip-NeRF 360 (Barron et al.), trained with the original 3DGS (Kerbl et al.), via
[dylanebert/3dgs](https://huggingface.co/datasets/dylanebert/3dgs).
