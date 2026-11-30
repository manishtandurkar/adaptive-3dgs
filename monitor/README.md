# pressure-monitor

Samples device resource pressure for resource-pressure-aware 3DGS rendering. The adaptive policy uses these readings. It is not network-adaptive or visibility-adaptive.

A background thread reads OS signals at a fixed interval (100 ms by default). The renderer reports per-frame values through a `MonitorHandle`. Each sample can be appended to a CSV file.

## Usage

Standalone check without Brush:

```
cd monitor
cargo run --example probe          # one line per second, Ctrl-C to stop
cargo run --example probe 10       # stop after 10 s
cargo test
```

Inside Brush, `brush-app` starts the monitor at launch. Environment variables:

| Variable | Effect |
|---|---|
| `ADAPTIVE_LOG=logs/run.csv` | Write every sample to this CSV (the directory is created if needed). Without it, nothing is written. |
| `ADAPTIVE_INTERVAL_MS=100` | Sampling interval. |
| `ADAPTIVE_CONTINUOUS=1` | Re-render splats every UI frame. By default Brush only re-renders when the camera moves, so a still camera would log no render times. |
| `ADAPTIVE_MODE=policy` | Let the adaptive policy choose the detail tier from the monitor's readings (`policy/`). Baselines: `off` (default, Brush unchanged), `fixed:0.5`, `device-tier` (one tier from the GPU budget at load, FLoD-style), `distance` (camera-distance LOD, Octree-GS/LODGE-style), `budget:150` (fixed splat memory budget in MB, MoQSplat-style), `thermal-step` (step down on a thermal warning, Unity Adaptive Performance-style). Needs an importance-ordered scene (`tools/order_gaussians.py`). An overlay shows the live state. |

```
cd external/brush
ADAPTIVE_LOG=../../logs/run.csv ADAPTIVE_CONTINUOUS=1 \
  cargo run --release -- --with-viewer ../../scenes/bonsai/point_cloud.ply
```

## CSV columns

An empty cell means the platform cannot provide that value. The monitor never fills in a guess.

| Column | Meaning | macOS source | Windows source |
|---|---|---|---|
| `t_ms` | Milliseconds since the monitor started | |  |
| `gpu_alloc_bytes` | Bytes this process has allocated on the GPU | `MTLDevice.currentAllocatedSize` | DXGI `QueryVideoMemoryInfo` (local segment) `CurrentUsage` |
| `gpu_budget_bytes` | GPU working-set budget | `MTLDevice.recommendedMaxWorkingSetSize` | DXGI `QueryVideoMemoryInfo` (local segment) `Budget` |
| `gpu_headroom_bytes` | `budget - alloc` (see the definition below) | |  |
| `sys_mem_pressure` | Kernel pressure level: 1 normal, 2 warning, 4 critical | `sysctl kern.memorystatus_vm_pressure_level` | Memory resource notifications: low signalled = 4, high signalled = 1, neither = 2 |
| `sys_mem_free_pct` | System memory the kernel considers available, in % | `sysctl kern.memorystatus_level` | `GlobalMemoryStatusEx` `ullAvailPhys / ullTotalPhys` |
| `thermal_state` | 0 nominal, 1 fair, 2 serious, 3 critical | `NSProcessInfo.thermalState` | NVML, NVIDIA GPUs only (see below) |
| `on_battery` | 1 when running on battery | IOKit `IOPSGetProvidingPowerSourceType` | `GetSystemPowerStatus` `ACLineStatus` |
| `battery_pct` | Battery charge in % | IOKit power source description | `GetSystemPowerStatus` `BatteryLifePercent` |
| `low_power_mode` | 1 when Low Power Mode is on | `NSProcessInfo.isLowPowerModeEnabled` | `GetSystemPowerStatus` `SystemStatusFlag` (battery saver) |
| `render_ms` | Mean splat render time (render plus GPU→CPU readback) since the previous sample | Brush `splat_backbuffer.rs` | same as macOS |
| `render_count` | Number of splat renders since the previous sample | Brush | same as macOS |
| `ui_frame_ms` | Mean UI frame time since the previous sample | Brush `scene.rs` | same as macOS |
| `num_splats` | Gaussians in the last rendered frame | Brush | same as macOS |
| `burn_bytes_in_use`, `burn_bytes_reserved` | Burn allocator pool usage (the renderer's own tensors) | `Device::memory_pool_usage` | same as macOS |
| `tier` | Detail tier chosen by the adaptive policy, 0 = full detail (empty unless `ADAPTIVE_MODE=policy`) | `policy/` | same as macOS |
| `pressure_reasons` | Bits behind the tier: 1 GPU memory, 2 system memory, 4 thermal, 8 frame time, 16 power | `policy/` | same as macOS |
| `gpu_temp_c` | GPU temperature in °C (empty on macOS) | | NVML `nvmlDeviceGetTemperature` |

## GPU memory headroom on Apple Silicon

Apple Silicon has unified memory, so the GPU has no dedicated VRAM. We define:

GPU memory headroom = `recommendedMaxWorkingSetSize - currentAllocatedSize`

This is how much more this process can allocate on the GPU before Metal warns that performance will degrade. It counts only this process's GPU allocations. Other apps using shared memory don't change it, so the system-wide signals `sys_mem_free_pct` and `sys_mem_pressure` are logged next to it.

`MTLCreateSystemDefaultDevice()` returns the same `MTLDevice` that wgpu/Burn render with, so its `currentAllocatedSize` includes Brush's allocations. Checked on 2026-09-30 on an M5 with 16 GB: loading bonsai (1.24M Gaussians) raised `gpu_alloc_bytes` from 1 MB to 588 MB, of which Burn reserved 457 MB. Later growth in Burn's pool showed up in both columns.

## Measured on the M5 (2026-09-30)

- `gpu_budget_bytes` = 12.71 GB on the 16 GB machine.
- bonsai at about 1450x1200: `render_ms` about 3.4 ms, UI frame 16.7 ms (vsync).
- With `ADAPTIVE_CONTINUOUS=1` Brush completes only about 35-40 renders/s against 60 UI frames/s. The render request and readback are pipelined through an `AsyncMap`, so renders cap below the display rate. Keep this in mind before using `render_count` as an FPS number.
- A 6 GB allocation of `np.ones` lowered `sys_mem_free_pct` by only about 5-7% and did not change `sys_mem_pressure`. macOS compresses memory, so a memory-pressure generator has to write random (incompressible) data.

## GPU memory headroom on Windows

GPU memory headroom = DXGI `Budget - CurrentUsage` on the adapter's local (dedicated) memory segment.

`CurrentUsage` is this process's usage. `Budget` is the amount the OS currently lets this process use. Windows lowers it when other processes compete for VRAM, so unlike the Apple Silicon figure, this headroom does reflect other apps. Past the budget, the OS pages allocations to system memory, which shows up as stutter.

wgpu picks the adapter inside Brush, so the monitor does not know it up front. It reports the high-performance adapter until this process has 32 MB on some adapter, then locks onto that adapter and prints its name to stderr (`pressure-monitor: reading GPU memory from adapter ...`). On an integrated GPU, the local segment is the small carve-out the driver reserves, not the shared system memory.

## Thermal state on Windows

Windows has no system-wide thermal state like `NSProcessInfo.thermalState`. For NVIDIA GPUs, the monitor loads NVML (`nvml.dll`, installed with the driver) at runtime and maps it onto the same 0-3 scale. This mapping is our own definition and must be stated in the paper:

| Level | Condition |
|---|---|
| 3 critical | NVML reports hardware thermal slowdown |
| 2 serious | NVML reports software thermal slowdown, or temperature at or above the driver's slowdown threshold |
| 1 fair | temperature within 10 °C of the slowdown threshold |
| 0 nominal | otherwise |

`gpu_temp_c` logs the raw temperature, so the levels can be re-derived offline with other thresholds. On AMD or Intel GPUs, `thermal_state` and `gpu_temp_c` stay empty.

On Windows the monitor also keeps the display and system awake (`SetThreadExecutionState`) and opts Brush out of EcoQoS power throttling, the Windows counterpart of the macOS App Nap opt-out.

## Platforms

- macOS: implemented (`src/macos.rs`).
- Windows: implemented (`src/win.rs`), not yet validated on hardware.
- Others: `src/fallback.rs` returns empty values for every OS signal; the Brush-reported columns still work.
