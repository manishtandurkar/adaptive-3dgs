"""Induce GPU memory pressure from a separate process, without nvidia-smi.

Allocates GPU buffers through wgpu (Vulkan/DX12 on Windows, Metal on macOS) in
256 MB steps up to --gb, holds them, then frees them and exits. Each buffer is cleared
on the GPU once when allocated and again every --touch seconds while holding, so the
driver keeps it resident instead of paging it out as an idle allocation. The periodic
clear adds a small, constant GPU load during the hold; it is the same in every mode.

On a dedicated-VRAM GPU, other processes' allocations shrink the DXGI budget the
pressure monitor reads, and oversubscribed VRAM is paged to system memory, which is the
stutter the fixed-detail baseline should show.

Prints one timestamped line per step so the phases can be lined up with the monitor CSV.

Usage:
    python tools/vramhog.py --gb 3 --ramp 10 --hold 30
    python tools/vramhog.py --list
"""

import argparse
import sys
import time

import wgpu

CHUNK_BYTES = 256 * 2**20


def stamp(msg: str) -> None:
    print(f"{time.time():.3f} {time.strftime('%H:%M:%S')} {msg}", flush=True)


def clear_all(device, buffers) -> None:
    if not buffers:
        return
    encoder = device.create_command_encoder()
    for b in buffers:
        encoder.clear_buffer(b)
    device.queue.submit([encoder.finish()])
    device.queue.read_buffer(buffers[-1], 0, 4)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gb", type=float, help="GPU memory to allocate")
    parser.add_argument("--ramp", type=float, default=10.0, help="seconds to reach --gb")
    parser.add_argument("--hold", type=float, default=30.0, help="seconds to hold before freeing")
    parser.add_argument("--touch", type=float, default=1.0, help="seconds between residency clears while holding")
    parser.add_argument("--power", choices=["high-performance", "low-power"], default="high-performance",
                        help="which GPU to allocate on; match the one Brush renders on")
    parser.add_argument("--list", action="store_true", help="print the adapters wgpu sees and exit")
    args = parser.parse_args()

    if args.list:
        for a in wgpu.gpu.enumerate_adapters_sync():
            print(a.info)
        return 0
    if args.gb is None:
        parser.error("give --gb")

    adapter = wgpu.gpu.request_adapter_sync(power_preference=args.power)
    stamp(f"adapter: {adapter.info}")
    max_buffer = adapter.limits["max-buffer-size"]
    chunk = min(CHUNK_BYTES, max_buffer)
    device = adapter.request_device_sync(required_limits={"max-buffer-size": max_buffer})
    usage = wgpu.BufferUsage.STORAGE | wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.COPY_SRC

    chunks = max(1, int(args.gb * 2**30 // chunk))
    buffers = []
    start = time.time()
    stamp(f"start: {chunks} x {chunk / 2**20:.0f} MB over {args.ramp:.0f} s")
    for i in range(chunks):
        try:
            b = device.create_buffer(size=chunk, usage=usage)
            clear_all(device, [b])
        except Exception as e:
            stamp(f"allocation {i + 1} failed, holding what we have: {e}")
            break
        buffers.append(b)
        target = start + args.ramp * (i + 1) / chunks
        time.sleep(max(0.0, target - time.time()))
        if (i + 1) % 4 == 0 or i + 1 == chunks:
            stamp(f"holding {len(buffers) * chunk / 2**30:.2f} GB")

    stamp(f"reached {len(buffers) * chunk / 2**30:.2f} GB")
    end = time.time() + args.hold
    while time.time() < end:
        clear_all(device, buffers)
        time.sleep(args.touch)
    stamp(f"freeing {len(buffers) * chunk / 2**30:.2f} GB")
    for b in buffers:
        b.destroy()
    buffers.clear()
    stamp("freed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
