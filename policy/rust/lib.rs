//! Rust bindings to the C++ adaptive detail policy (`include/adaptive_policy.h`).
//!
//! The policy maps resource-pressure readings (GPU memory headroom, system memory
//! pressure, thermal state, power state, frame time) to a detail tier, with
//! hysteresis so tiers don't oscillate. Tier 0 is full detail; each tier renders a
//! fraction of the importance-ordered splats.

use std::os::raw::{c_double, c_int, c_uint};
use std::ptr::NonNull;

pub const REASON_GPU_MEMORY: u32 = 1;
pub const REASON_SYSTEM_MEMORY: u32 = 2;
pub const REASON_THERMAL: u32 = 4;
pub const REASON_FRAME_TIME: u32 = 8;
pub const REASON_POWER: u32 = 16;

pub const MAX_TIERS: usize = 8;

#[repr(C)]
#[derive(Clone, Copy, Debug)]
struct RawReading {
    gpu_headroom_frac: c_double,
    sys_mem_pressure: c_int,
    sys_mem_free_pct: c_int,
    thermal_state: c_int,
    on_battery: c_int,
    battery_pct: c_int,
    low_power_mode: c_int,
    frame_ms: c_double,
}

/// Policy thresholds and hysteresis settings. Mirrors `ap_config`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Config {
    pub num_tiers: c_int,
    pub tier_fractions: [c_double; MAX_TIERS],
    pub headroom_critical_frac: c_double,
    pub headroom_low_frac: c_double,
    pub headroom_high_frac: c_double,
    pub free_pct_critical: c_int,
    pub free_pct_low: c_int,
    pub free_pct_high: c_int,
    pub frame_down_ms: c_double,
    pub frame_up_ms: c_double,
    pub frame_severe_factor: c_double,
    pub frame_ema_alpha: c_double,
    /// Frame samples needed before frame time is acted on.
    pub frame_warmup_steps: c_int,
    pub low_battery_pct: c_int,
    pub power_cap_tier: c_int,
    /// Lowest tier non-critical system memory pressure alone can push to.
    pub sysmem_floor_tier: c_int,
    pub down_hold_steps: c_int,
    pub up_hold_steps: c_int,
    pub min_dwell_steps: c_int,
    pub flap_window_steps: c_int,
    pub max_backoff: c_int,
    pub backoff_decay_steps: c_int,
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
struct RawDecision {
    tier: c_int,
    fraction: c_double,
    changed: c_int,
    pressure_reasons: c_uint,
    blocking_reasons: c_uint,
    frame_ms_smoothed: c_double,
    up_hold_steps: c_int,
}

#[repr(C)]
struct RawPolicy {
    _private: [u8; 0],
}

unsafe extern "C" {
    fn ap_default_config() -> Config;
    fn ap_create(config: *const Config) -> *mut RawPolicy;
    fn ap_destroy(policy: *mut RawPolicy);
    fn ap_step(policy: *mut RawPolicy, reading: *const RawReading) -> RawDecision;
}

impl Default for Config {
    fn default() -> Self {
        unsafe { ap_default_config() }
    }
}

impl Config {
    pub fn tiers(&self) -> &[f64] {
        &self.tier_fractions[..self.num_tiers.clamp(0, MAX_TIERS as c_int) as usize]
    }
}

/// One set of readings. `None` means the platform cannot provide the signal; the
/// policy then neither downgrades nor blocks upgrades because of it.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Reading {
    /// GPU memory headroom as a fraction of the budget (negative when over budget).
    pub gpu_headroom_frac: Option<f64>,
    /// 1 normal, 2 warning, 4 critical.
    pub sys_mem_pressure: Option<u32>,
    pub sys_mem_free_pct: Option<u32>,
    /// 0 nominal, 1 fair, 2 serious, 3 critical.
    pub thermal_state: Option<u32>,
    pub on_battery: Option<bool>,
    pub battery_pct: Option<u32>,
    pub low_power_mode: Option<bool>,
    pub frame_ms: Option<f64>,
}

fn int(v: Option<u32>) -> c_int {
    v.map_or(-1, |v| v.min(c_int::MAX as u32) as c_int)
}

fn flag(v: Option<bool>) -> c_int {
    v.map_or(-1, c_int::from)
}

impl Reading {
    fn raw(&self) -> RawReading {
        RawReading {
            gpu_headroom_frac: self.gpu_headroom_frac.unwrap_or(f64::NAN),
            sys_mem_pressure: int(self.sys_mem_pressure),
            sys_mem_free_pct: int(self.sys_mem_free_pct),
            thermal_state: int(self.thermal_state),
            on_battery: flag(self.on_battery),
            battery_pct: int(self.battery_pct),
            low_power_mode: flag(self.low_power_mode),
            frame_ms: self.frame_ms.unwrap_or(f64::NAN),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Decision {
    pub tier: usize,
    /// Fraction of the scene's splats to render at this tier.
    pub fraction: f64,
    pub changed: bool,
    /// `REASON_*` bits for signals currently under pressure.
    pub pressure_reasons: u32,
    /// `REASON_*` bits for signals currently preventing an upgrade.
    pub blocking_reasons: u32,
    pub frame_ms_smoothed: Option<f64>,
    pub up_hold_steps: u32,
}

/// Short label for a set of `REASON_*` bits, e.g. `"gpu+thermal"`, or `"-"` if empty.
pub fn reason_label(bits: u32) -> String {
    let names = [
        (REASON_GPU_MEMORY, "gpu"),
        (REASON_SYSTEM_MEMORY, "sysmem"),
        (REASON_THERMAL, "thermal"),
        (REASON_FRAME_TIME, "frame"),
        (REASON_POWER, "power"),
    ];
    let parts: Vec<&str> = names
        .iter()
        .filter(|(bit, _)| bits & bit != 0)
        .map(|(_, name)| *name)
        .collect();
    if parts.is_empty() {
        "-".into()
    } else {
        parts.join("+")
    }
}

pub struct Policy {
    raw: NonNull<RawPolicy>,
    config: Config,
}

// The C++ policy holds no thread-local state; exclusive access goes through `&mut self`.
unsafe impl Send for Policy {}

impl Policy {
    /// Returns `None` if the config is invalid (no tiers, or more than `MAX_TIERS`).
    pub fn new(config: Config) -> Option<Self> {
        let raw = NonNull::new(unsafe { ap_create(&config) })?;
        Some(Self { raw, config })
    }

    pub fn config(&self) -> &Config {
        &self.config
    }

    /// Feed one set of readings (one sampling interval) and get the tier to render.
    pub fn step(&mut self, reading: &Reading) -> Decision {
        let raw = reading.raw();
        let d = unsafe { ap_step(self.raw.as_ptr(), &raw) };
        Decision {
            tier: d.tier.max(0) as usize,
            fraction: d.fraction,
            changed: d.changed != 0,
            pressure_reasons: d.pressure_reasons,
            blocking_reasons: d.blocking_reasons,
            frame_ms_smoothed: (!d.frame_ms_smoothed.is_nan()).then_some(d.frame_ms_smoothed),
            up_hold_steps: d.up_hold_steps.max(0) as u32,
        }
    }
}

impl Drop for Policy {
    fn drop(&mut self) {
        unsafe { ap_destroy(self.raw.as_ptr()) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn calm() -> Reading {
        Reading {
            gpu_headroom_frac: Some(0.8),
            sys_mem_pressure: Some(1),
            sys_mem_free_pct: Some(50),
            thermal_state: Some(0),
            on_battery: Some(false),
            battery_pct: Some(100),
            low_power_mode: Some(false),
            frame_ms: Some(8.0),
        }
    }

    #[test]
    fn default_config_crosses_ffi_intact() {
        let c = Config::default();
        assert_eq!(c.tiers(), &[1.0, 0.75, 0.5, 0.35, 0.25, 0.15, 0.1]);
        assert_eq!(c.up_hold_steps, 30);
        assert_eq!(c.sysmem_floor_tier, 3);
        assert_eq!(c.backoff_decay_steps, 300);
    }

    #[test]
    fn invalid_config_is_rejected() {
        let c = Config {
            num_tiers: 0,
            ..Config::default()
        };
        assert!(Policy::new(c).is_none());
    }

    #[test]
    fn readings_cross_ffi_and_drive_tiers() {
        let mut p = Policy::new(Config::default()).unwrap();
        assert_eq!(p.step(&calm()).tier, 0);
        let pressured = Reading {
            gpu_headroom_frac: Some(0.05),
            ..calm()
        };
        let d = (0..10).map(|_| p.step(&pressured)).find(|d| d.changed).unwrap();
        assert_eq!(d.tier, 1);
        assert_eq!(d.fraction, 0.75);
        assert_eq!(d.pressure_reasons, REASON_GPU_MEMORY);
        assert_eq!(reason_label(d.pressure_reasons), "gpu");
    }

    #[test]
    fn missing_signals_map_to_unknown() {
        let mut p = Policy::new(Config::default()).unwrap();
        let d = (0..100).map(|_| p.step(&Reading::default())).last().unwrap();
        assert_eq!(d.tier, 0);
        assert_eq!(d.frame_ms_smoothed, None);
        assert_eq!(reason_label(d.blocking_reasons), "-");
    }

    #[test]
    fn low_power_caps_tier() {
        let mut p = Policy::new(Config::default()).unwrap();
        let d = p.step(&Reading {
            low_power_mode: Some(true),
            ..calm()
        });
        assert_eq!(d.tier, 2);
        assert_eq!(reason_label(d.pressure_reasons), "power");
    }
}
