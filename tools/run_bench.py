"""Run Brush in every detail mode through the same resource-pressure scenario.

Each run launches Brush on the importance-ordered scene with continuous rendering and
the monitor logging to CSV, applies the scenario, then closes Brush. All modes run
back to back on this machine, so baseline and adaptive runs are paired on the same
hardware. Brush stops rendering when its window is hidden, so leave the window visible
and don't use the machine during a run. On macOS `caffeinate` keeps the display awake;
on Windows the pressure monitor inside Brush does that itself.

Scenarios:
  memory     warm up, hold system free memory at --target-free-pct (tools/memhog.py),
             release, recover.
  vram       warm up, hold --vram-gb of GPU memory from another process (tools/vramhog.py),
             release, recover. For GPUs with dedicated VRAM (the Windows laptop).
  sustained  render for --duration seconds with no induced pressure (thermal runs).

Writes logs/bench_<date>_<device>_<scene>_<scenario>/<mode>.csv plus events.csv with
each phase's start time in seconds since Brush launched.

Usage:
    python tools/run_bench.py --scenario memory
    python tools/run_bench.py --scenario sustained --duration 900 --modes off policy thermal-step
    python tools/run_bench.py --scenario vram --vram-gb 3 --device win-<gpu>
"""

import argparse
import csv
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRUSH_DIR = ROOT / "external" / "brush"
IS_WINDOWS = sys.platform == "win32"
BRUSH = BRUSH_DIR / "target" / "release" / ("brush.exe" if IS_WINDOWS else "brush")
DEFAULT_MODES = ["off", "device-tier", "distance", "budget:150", "thermal-step", "policy"]


def run_mode(mode: str, args: argparse.Namespace, out: Path, events: list[dict]) -> None:
    tag = mode.replace(":", "_")
    env = dict(os.environ, ADAPTIVE_MODE=mode, ADAPTIVE_CONTINUOUS="1", RUST_LOG="info",
               ADAPTIVE_LOG=str(out / f"{tag}.csv"))
    stdout = open(out / f"{tag}.stdout.txt", "w")
    start = time.time()
    cmd = [str(BRUSH), "--with-viewer", str(args.scene)]
    if not IS_WINDOWS:
        cmd = ["caffeinate", "-d", "-i", *cmd]
    proc = subprocess.Popen(cmd, cwd=BRUSH_DIR, env=env, stdout=stdout, stderr=subprocess.STDOUT)

    def phase(name: str) -> None:
        events.append({"mode": mode, "phase": name, "t_s": round(time.time() - start, 2)})
        print(f"  {mode:14s} {name:10s} t={time.time() - start:6.1f}s", flush=True)

    try:
        phase("launch")
        time.sleep(args.warmup)
        if args.scenario == "memory":
            phase("pressure")
            subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "memhog.py"),
                            "--target-free-pct", str(args.target_free_pct),
                            "--max-gb", str(args.max_gb), "--hold", str(args.hold)],
                           stdout=open(out / f"{tag}.memhog.txt", "w"), check=True)
            phase("release")
            time.sleep(args.recover)
        elif args.scenario == "vram":
            phase("pressure")
            subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "vramhog.py"),
                            "--gb", str(args.vram_gb), "--ramp", str(args.vram_ramp),
                            "--hold", str(args.hold)],
                           stdout=open(out / f"{tag}.vramhog.txt", "w"), check=True)
            phase("release")
            time.sleep(args.recover)
        else:
            phase("sustained")
            time.sleep(args.duration)
        phase("end")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        if not IS_WINDOWS:
            subprocess.run(["pkill", "-f", f"{BRUSH} --with-viewer"], check=False)
        stdout.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", choices=["memory", "vram", "sustained"], default="memory")
    parser.add_argument("--modes", nargs="+", default=DEFAULT_MODES)
    parser.add_argument("--scene", type=Path, default=ROOT / "scenes" / "bonsai" / "point_cloud_ordered.ply")
    parser.add_argument("--device", default="win" if IS_WINDOWS else "m5")
    parser.add_argument("--warmup", type=float, default=15.0)
    parser.add_argument("--target-free-pct", type=int, default=25)
    parser.add_argument("--max-gb", type=float, default=12.0)
    parser.add_argument("--vram-gb", type=float, default=2.0)
    parser.add_argument("--vram-ramp", type=float, default=10.0)
    parser.add_argument("--hold", type=float, default=30.0)
    parser.add_argument("--recover", type=float, default=30.0)
    parser.add_argument("--duration", type=float, default=900.0)
    parser.add_argument("--settle", type=float, default=20.0, help="pause between runs")
    args = parser.parse_args()

    if not BRUSH.exists():
        print(f"build Brush first: {BRUSH} not found", file=sys.stderr)
        return 1
    out = ROOT / "logs" / f"bench_{time.strftime('%Y-%m-%d')}_{args.device}_{args.scene.parent.name}_{args.scenario}"
    out.mkdir(parents=True, exist_ok=True)
    events: list[dict] = []
    print(f"writing {out}")
    for i, mode in enumerate(args.modes):
        if i:
            time.sleep(args.settle)
        run_mode(mode, args, out, events)
        with open(out / "events.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["mode", "phase", "t_s"])
            w.writeheader()
            w.writerows(events)
    return 0


if __name__ == "__main__":
    sys.exit(main())
