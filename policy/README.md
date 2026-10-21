# adaptive-policy

The resource-pressure-aware detail policy. Each sampling interval (100 ms) it takes the
monitor's readings and picks a detail tier: tier 0 renders every splat, higher tiers
render the first 75 / 50 / 35 / 25 / 15 / 10 % of an importance-ordered scene. It reacts
to measured device state, not to viewpoint or network bandwidth.

Written in C++ (`include/adaptive_policy.h`, `src/adaptive_policy.cpp`) behind a C API,
with Rust bindings (`rust/lib.rs`) used by Brush.

## Build and test

C++ (doctest, vendored in `third_party/`):

```
cd policy
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build        # or ./build/test_policy
```

Rust bindings (compiles the same C++ file with the `cc` crate):

```
cd policy
cargo test
```

## Signals

| Signal | Downgrade | Critical (drop 2 tiers) | Upgrade allowed when |
|---|---|---|---|
| GPU memory headroom (fraction of budget) | < 10 % | < 3 % | > 20 % |
| System memory pressure level | warning (2) | critical (4) | normal (1) |
| System memory free % | < 15 % | < 5 % | > 25 % |
| Thermal state | serious (2), or fair (1) with slow frames | critical (3) | nominal, or fair with fast frames |
| Frame time (smoothed, supporting only) | > 33 ms on its own | | < 19 ms |
| Power | Low Power Mode, or on battery at ≤ 20 % caps detail at tier 2 immediately | | |

"Slow frames" means the smoothed frame time is above 22 ms. Thermal "fair" alone never
downgrades: in the 2026-10-01 M5 run, rendering slowed while macOS still reported fair,
so fair is only acted on together with frame time. That run predates the App Nap fix in
the monitor and needs repeating. A signal the platform can't provide never causes a
downgrade and never blocks an upgrade.

## Hysteresis

- Downgrade: pressure on 3 consecutive samples, and at least 5 samples (0.5 s) since the
  last change.
- Upgrade: every signal clear for 30 consecutive samples (3 s).
- Anti-flap: a downgrade within 5 s of an upgrade doubles the upgrade hold (up to 8x).
  The backoff halves again after 30 s without a change.
- Readings between the downgrade and upgrade thresholds hold the current tier.

All thresholds are fields of `ap_config` (`ap_default_config()` has the values above).
They are first guesses and still need calibrating against benchmark runs.

## Using it in Brush

Run Brush with `ADAPTIVE_MODE=policy` on a scene reordered by `tools/order_gaussians.py`
(see `monitor/README.md` for the other variables). On a tier change Brush uploads only
the first N splats from a CPU copy and frees the rest from the GPU, so lower tiers save
memory as well as render time.
