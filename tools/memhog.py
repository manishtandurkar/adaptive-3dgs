"""Induce system memory pressure for resource-pressure-aware rendering tests.

Allocates incompressible (random) memory in steps up to a target, holds it, then
frees it and exits. Random data matters on macOS: zero pages are compressed, so a
zero-filled buffer barely moves the kernel's memory pressure.

Prints one line per step with a timestamp so the phases can be lined up with the
monitor CSV.

With --target-free-pct it instead allocates until the kernel's free-memory figure
(macOS kern.memorystatus_level; Windows available / total physical memory, the same
figure the pressure monitor logs) drops to the target, and keeps topping up while holding,
so separate runs see the same pressure regardless of what else the system is doing.

Usage:
    python tools/memhog.py --gb 8 --ramp 20 --hold 30
    python tools/memhog.py --target-free-pct 25 --max-gb 12 --hold 30
"""

import argparse
import subprocess
import sys
import time

import numpy as np

CHUNK_BYTES = 256 * 2**20


def free_pct() -> int:
    if sys.platform == "win32":
        import psutil
        vm = psutil.virtual_memory()
        return int(vm.available * 100 // vm.total)
    out = subprocess.run(["sysctl", "-n", "kern.memorystatus_level"], capture_output=True, text=True, check=True)
    return int(out.stdout.strip())


def stamp(msg: str) -> None:
    print(f"{time.time():.3f} {time.strftime('%H:%M:%S')} {msg}", flush=True)


def hold_at_target(rng: np.random.Generator, target: int, max_gb: float, hold: float) -> None:
    held = []
    max_chunks = int(max_gb * 2**30 // CHUNK_BYTES)
    stamp(f"start: target {target}% free, now {free_pct()}%")
    while free_pct() > target and len(held) < max_chunks:
        held.append(rng.random(CHUNK_BYTES // 8))
        time.sleep(0.2)
    stamp(f"reached {free_pct()}% free with {len(held) * CHUNK_BYTES / 2**30:.2f} GB")
    end = time.time() + hold
    while time.time() < end:
        if free_pct() > target + 3 and len(held) < max_chunks:
            held.append(rng.random(CHUNK_BYTES // 8))
        time.sleep(0.5)
    stamp(f"freeing {len(held) * CHUNK_BYTES / 2**30:.2f} GB at {free_pct()}% free")
    held.clear()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gb", type=float, help="total memory to allocate")
    parser.add_argument("--target-free-pct", type=int, help="allocate until free memory reaches this %%")
    parser.add_argument("--max-gb", type=float, default=12.0, help="safety cap for --target-free-pct")
    parser.add_argument("--ramp", type=float, default=20.0, help="seconds to reach the target")
    parser.add_argument("--hold", type=float, default=30.0, help="seconds to hold the target before freeing")
    args = parser.parse_args()

    rng = np.random.default_rng()
    if args.target_free_pct is not None:
        hold_at_target(rng, args.target_free_pct, args.max_gb, args.hold)
        stamp("freed")
        return 0
    if args.gb is None:
        parser.error("give --gb or --target-free-pct")
    chunks = max(1, int(args.gb * 2**30 // CHUNK_BYTES))
    held = []
    start = time.time()
    print(f"{time.strftime('%H:%M:%S')} start: {chunks} x 256 MB over {args.ramp:.0f} s", flush=True)
    for i in range(chunks):
        held.append(rng.random(CHUNK_BYTES // 8))
        target = start + args.ramp * (i + 1) / chunks
        time.sleep(max(0.0, target - time.time()))
        if (i + 1) % 4 == 0 or i + 1 == chunks:
            print(f"{time.strftime('%H:%M:%S')} holding {(i + 1) * CHUNK_BYTES / 2**30:.1f} GB", flush=True)
    time.sleep(args.hold)
    held.clear()
    print(f"{time.strftime('%H:%M:%S')} freed", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
