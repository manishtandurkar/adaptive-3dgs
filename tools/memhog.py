"""Induce system memory pressure for resource-pressure-aware rendering tests.

Allocates incompressible (random) memory in steps up to a target, holds it, then
frees it and exits. Random data matters on macOS: zero pages are compressed, so a
zero-filled buffer barely moves the kernel's memory pressure.

Prints one line per step with a timestamp so the phases can be lined up with the
monitor CSV.

Usage:
    python tools/memhog.py --gb 8 --ramp 20 --hold 30
"""

import argparse
import sys
import time

import numpy as np

CHUNK_BYTES = 256 * 2**20


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gb", type=float, required=True, help="total memory to allocate")
    parser.add_argument("--ramp", type=float, default=20.0, help="seconds to reach the target")
    parser.add_argument("--hold", type=float, default=30.0, help="seconds to hold the target before freeing")
    args = parser.parse_args()

    rng = np.random.default_rng()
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
