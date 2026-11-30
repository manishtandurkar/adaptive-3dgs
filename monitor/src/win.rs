//! Windows backend: DXGI video memory, system memory, NVIDIA thermal state (NVML), power.
//!
//! GPU memory comes from `IDXGIAdapter3::QueryVideoMemoryInfo` on the local (dedicated)
//! segment: `CurrentUsage` is this process's usage and `Budget` is what the OS lets this
//! process use right now. The budget shrinks when other processes compete for VRAM, so
//! headroom = `Budget - CurrentUsage` already reflects contention.
//!
//! The adapter is not known up front (wgpu picks it inside Brush), so the reader reports
//! the high-performance adapter until this process has allocated at least
//! `LOCK_USAGE_BYTES` on some adapter, then locks onto that adapter for the rest of the run.

use std::ffi::{c_char, c_void};

use windows::Win32::Foundation::{CloseHandle, HANDLE, HMODULE};
use windows::Win32::Graphics::Dxgi::{
    CreateDXGIFactory1, DXGI_ADAPTER_FLAG_SOFTWARE, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE,
    DXGI_MEMORY_SEGMENT_GROUP_LOCAL, IDXGIAdapter1, IDXGIAdapter3, IDXGIFactory1, IDXGIFactory6,
};
use windows::Win32::System::LibraryLoader::{GetProcAddress, LoadLibraryW};
use windows::Win32::System::Memory::{
    CreateMemoryResourceNotification, HighMemoryResourceNotification,
    LowMemoryResourceNotification, QueryMemoryResourceNotification,
};
use windows::Win32::System::Power::{
    ES_CONTINUOUS, ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED, GetSystemPowerStatus,
    SYSTEM_POWER_STATUS, SetThreadExecutionState,
};
use windows::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
use windows::Win32::System::Threading::{
    GetCurrentProcess, PROCESS_POWER_THROTTLING_CURRENT_VERSION,
    PROCESS_POWER_THROTTLING_EXECUTION_SPEED, PROCESS_POWER_THROTTLING_STATE,
    ProcessPowerThrottling, SetProcessInformation,
};
use windows::core::{BOOL, Interface, PCSTR, s, w};

use crate::OsReadings;

/// Usage on one adapter above which we treat it as the adapter Brush renders on.
const LOCK_USAGE_BYTES: u64 = 32 << 20;
const NVIDIA_VENDOR_ID: u32 = 0x10DE;

struct Adapter {
    adapter: IDXGIAdapter3,
    name: String,
    vendor_id: u32,
}

pub struct Reader {
    /// Hardware adapters, high-performance first.
    adapters: Vec<Adapter>,
    locked: Option<usize>,
    low_mem: Option<HANDLE>,
    high_mem: Option<HANDLE>,
    nvml: Option<Nvml>,
    nvml_tried: bool,
}

impl Reader {
    pub fn new() -> Self {
        keep_awake_and_unthrottled();
        let adapters = enumerate_adapters();
        for (i, a) in adapters.iter().enumerate() {
            eprintln!(
                "pressure-monitor: adapter {i}: {} (vendor 0x{:04X})",
                a.name, a.vendor_id
            );
        }
        unsafe {
            Self {
                adapters,
                locked: None,
                low_mem: CreateMemoryResourceNotification(LowMemoryResourceNotification).ok(),
                high_mem: CreateMemoryResourceNotification(HighMemoryResourceNotification).ok(),
                nvml: None,
                nvml_tried: false,
            }
        }
    }

    pub fn read(&mut self) -> OsReadings {
        let (gpu_alloc_bytes, gpu_budget_bytes) = self.video_memory();
        let (thermal_state, gpu_temp_c) = self.thermal();
        let (on_battery, battery_pct, low_power_mode) = power_state();
        OsReadings {
            gpu_alloc_bytes,
            gpu_budget_bytes,
            sys_mem_pressure: self.sys_mem_pressure(),
            sys_mem_free_pct: sys_mem_free_pct(),
            thermal_state,
            gpu_temp_c,
            on_battery,
            battery_pct,
            low_power_mode,
        }
    }

    fn chosen(&self) -> Option<&Adapter> {
        self.adapters.get(self.locked.unwrap_or(0))
    }

    fn video_memory(&mut self) -> (Option<u64>, Option<u64>) {
        let infos: Vec<_> = self
            .adapters
            .iter()
            .map(|a| unsafe {
                a.adapter
                    .QueryVideoMemoryInfo(0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL)
                    .ok()
            })
            .collect();
        if self.locked.is_none()
            && let Some(i) = infos
                .iter()
                .position(|m| m.is_some_and(|m| m.CurrentUsage >= LOCK_USAGE_BYTES))
        {
            self.locked = Some(i);
            eprintln!(
                "pressure-monitor: reading GPU memory from adapter {i}: {}",
                self.adapters[i].name
            );
        }
        match infos.get(self.locked.unwrap_or(0)).copied().flatten() {
            Some(m) => (Some(m.CurrentUsage), Some(m.Budget)),
            None => (None, None),
        }
    }

    /// Kernel memory resource notifications, mapped to the macOS levels:
    /// low-memory signalled = 4 (critical), high-memory signalled = 1 (normal),
    /// neither = 2 (warning).
    fn sys_mem_pressure(&self) -> Option<u32> {
        if signalled(self.low_mem?)? {
            return Some(4);
        }
        Some(if signalled(self.high_mem?)? { 1 } else { 2 })
    }

    /// Thermal state of the rendering GPU. Only NVIDIA GPUs are supported (via NVML,
    /// which ships with the driver); other GPUs report nothing.
    fn thermal(&mut self) -> (Option<u32>, Option<u32>) {
        let Some((name, vendor)) = self.chosen().map(|a| (a.name.clone(), a.vendor_id)) else {
            return (None, None);
        };
        if vendor != NVIDIA_VENDOR_ID {
            return (None, None);
        }
        if !self.nvml_tried && self.locked.is_some() {
            self.nvml_tried = true;
            self.nvml = Nvml::load(&name);
            if self.nvml.is_none() {
                eprintln!("pressure-monitor: NVML not available, thermal state will be empty");
            }
        }
        self.nvml.as_ref().map_or((None, None), Nvml::read)
    }
}

impl Drop for Reader {
    fn drop(&mut self) {
        for h in [self.low_mem, self.high_mem].into_iter().flatten() {
            unsafe {
                let _ = CloseHandle(h);
            }
        }
    }
}

/// Windows counterpart of the macOS App Nap opt-out and `caffeinate -d -i`: keeps the
/// display and system awake while the monitor thread runs, and opts the process out of
/// EcoQoS power throttling, which slows background windows on battery.
fn keep_awake_and_unthrottled() {
    unsafe {
        SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED);
        let state = PROCESS_POWER_THROTTLING_STATE {
            Version: PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            ControlMask: PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            StateMask: 0,
        };
        let _ = SetProcessInformation(
            GetCurrentProcess(),
            ProcessPowerThrottling,
            (&raw const state).cast(),
            size_of::<PROCESS_POWER_THROTTLING_STATE>() as u32,
        );
    }
}

fn enumerate_adapters() -> Vec<Adapter> {
    let mut found = Vec::new();
    unsafe {
        if let Ok(f) = CreateDXGIFactory1::<IDXGIFactory6>() {
            let mut i = 0;
            while let Ok(a) = f.EnumAdapterByGpuPreference::<IDXGIAdapter1>(
                i,
                DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE,
            ) {
                found.push(a);
                i += 1;
            }
        } else if let Ok(f) = CreateDXGIFactory1::<IDXGIFactory1>() {
            let mut i = 0;
            while let Ok(a) = f.EnumAdapters1(i) {
                found.push(a);
                i += 1;
            }
        }
    }
    found.into_iter().filter_map(adapter_entry).collect()
}

fn adapter_entry(a: IDXGIAdapter1) -> Option<Adapter> {
    let desc = unsafe { a.GetDesc1() }.ok()?;
    if desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE.0 as u32 != 0 {
        return None;
    }
    let len = desc
        .Description
        .iter()
        .position(|&c| c == 0)
        .unwrap_or(desc.Description.len());
    Some(Adapter {
        adapter: a.cast().ok()?,
        name: String::from_utf16_lossy(&desc.Description[..len]),
        vendor_id: desc.VendorId,
    })
}

fn signalled(handle: HANDLE) -> Option<bool> {
    let mut state = BOOL(0);
    unsafe { QueryMemoryResourceNotification(handle, &mut state) }.ok()?;
    Some(state.as_bool())
}

/// Available physical memory as a percentage of total (`ullAvailPhys / ullTotalPhys`).
/// "Available" includes the standby cache, like macOS `kern.memorystatus_level`.
fn sys_mem_free_pct() -> Option<u32> {
    let mut m = MEMORYSTATUSEX {
        dwLength: size_of::<MEMORYSTATUSEX>() as u32,
        ..Default::default()
    };
    unsafe { GlobalMemoryStatusEx(&mut m) }.ok()?;
    (m.ullTotalPhys > 0).then(|| (m.ullAvailPhys * 100 / m.ullTotalPhys) as u32)
}

/// Returns (on battery, battery percent, battery saver on).
fn power_state() -> (Option<bool>, Option<u32>, Option<bool>) {
    let mut p = SYSTEM_POWER_STATUS::default();
    if unsafe { GetSystemPowerStatus(&mut p) }.is_err() {
        return (None, None, None);
    }
    let on_battery = match p.ACLineStatus {
        0 => Some(true),
        1 => Some(false),
        _ => None,
    };
    let has_battery = p.BatteryFlag & 128 == 0;
    let battery_pct = (has_battery && p.BatteryLifePercent <= 100).then_some(p.BatteryLifePercent as u32);
    (on_battery, battery_pct, Some(p.SystemStatusFlag == 1))
}

type NvmlDevice = *mut c_void;
type InitFn = unsafe extern "C" fn() -> u32;
type CountFn = unsafe extern "C" fn(*mut u32) -> u32;
type HandleFn = unsafe extern "C" fn(u32, *mut NvmlDevice) -> u32;
type NameFn = unsafe extern "C" fn(NvmlDevice, *mut c_char, u32) -> u32;
type TempFn = unsafe extern "C" fn(NvmlDevice, u32, *mut u32) -> u32;
type ThresholdFn = unsafe extern "C" fn(NvmlDevice, u32, *mut u32) -> u32;
type ReasonsFn = unsafe extern "C" fn(NvmlDevice, *mut u64) -> u32;

const NVML_SUCCESS: u32 = 0;
const NVML_TEMPERATURE_GPU: u32 = 0;
const NVML_TEMPERATURE_THRESHOLD_SLOWDOWN: u32 = 1;
const REASON_SW_THERMAL_SLOWDOWN: u64 = 0x20;
const REASON_HW_THERMAL_SLOWDOWN: u64 = 0x40;
/// Degrees below the driver's slowdown threshold at which we report "fair".
const FAIR_MARGIN_C: u32 = 10;

/// NVIDIA Management Library, loaded at runtime from the driver's `nvml.dll`.
struct Nvml {
    device: NvmlDevice,
    temperature: TempFn,
    reasons: ReasonsFn,
    slowdown_c: Option<u32>,
}

impl Nvml {
    fn load(adapter_name: &str) -> Option<Self> {
        unsafe {
            let lib = LoadLibraryW(w!("nvml.dll"))
                .or_else(|_| {
                    LoadLibraryW(w!("C:\\Program Files\\NVIDIA Corporation\\NVSMI\\nvml.dll"))
                })
                .ok()?;
            let init: InitFn = std::mem::transmute(sym(lib, s!("nvmlInit_v2"))?);
            let count: CountFn = std::mem::transmute(sym(lib, s!("nvmlDeviceGetCount_v2"))?);
            let handle: HandleFn =
                std::mem::transmute(sym(lib, s!("nvmlDeviceGetHandleByIndex_v2"))?);
            let name: NameFn = std::mem::transmute(sym(lib, s!("nvmlDeviceGetName"))?);
            let temperature: TempFn = std::mem::transmute(sym(lib, s!("nvmlDeviceGetTemperature"))?);
            let threshold: ThresholdFn =
                std::mem::transmute(sym(lib, s!("nvmlDeviceGetTemperatureThreshold"))?);
            let reasons: ReasonsFn =
                std::mem::transmute(sym(lib, s!("nvmlDeviceGetCurrentClocksThrottleReasons"))?);

            if init() != NVML_SUCCESS {
                return None;
            }
            let mut n = 0;
            if count(&mut n) != NVML_SUCCESS || n == 0 {
                return None;
            }
            let mut devices = Vec::new();
            for i in 0..n {
                let mut d = std::ptr::null_mut();
                if handle(i, &mut d) != NVML_SUCCESS {
                    continue;
                }
                let mut buf = [0 as c_char; 96];
                let dev_name = if name(d, buf.as_mut_ptr(), buf.len() as u32) == NVML_SUCCESS {
                    std::ffi::CStr::from_ptr(buf.as_ptr()).to_string_lossy().into_owned()
                } else {
                    String::new()
                };
                devices.push((d, dev_name));
            }
            let (device, dev_name) = if devices.len() == 1 {
                devices.into_iter().next()?
            } else {
                devices
                    .into_iter()
                    .find(|(_, n)| n.trim() == adapter_name.trim())?
            };
            let mut slowdown = 0;
            let slowdown_c = (threshold(device, NVML_TEMPERATURE_THRESHOLD_SLOWDOWN, &mut slowdown)
                == NVML_SUCCESS)
                .then_some(slowdown);
            eprintln!(
                "pressure-monitor: NVML thermal from {dev_name}, slowdown threshold {slowdown_c:?} C"
            );
            Some(Self {
                device,
                temperature,
                reasons,
                slowdown_c,
            })
        }
    }

    /// Returns (thermal state, GPU temperature in C). Thermal state, on the macOS scale:
    /// 3 critical = hardware thermal slowdown active; 2 serious = software thermal
    /// slowdown active or temperature at the slowdown threshold; 1 fair = within
    /// `FAIR_MARGIN_C` of the threshold; 0 nominal otherwise.
    fn read(&self) -> (Option<u32>, Option<u32>) {
        let mut t = 0;
        let temp = (unsafe { (self.temperature)(self.device, NVML_TEMPERATURE_GPU, &mut t) }
            == NVML_SUCCESS)
            .then_some(t);
        let mut r = 0;
        let reasons =
            (unsafe { (self.reasons)(self.device, &mut r) } == NVML_SUCCESS).then_some(r);
        let near = temp.zip(self.slowdown_c);
        if reasons.is_none() && near.is_none() {
            return (None, temp);
        }
        let r = reasons.unwrap_or(0);
        let within = |margin: u32| near.is_some_and(|(t, s)| t + margin >= s);
        let state = if r & REASON_HW_THERMAL_SLOWDOWN != 0 {
            3
        } else if r & REASON_SW_THERMAL_SLOWDOWN != 0 || within(0) {
            2
        } else if within(FAIR_MARGIN_C) {
            1
        } else {
            0
        };
        (Some(state), temp)
    }
}

unsafe fn sym(lib: HMODULE, name: PCSTR) -> Option<unsafe extern "system" fn() -> isize> {
    unsafe { GetProcAddress(lib, name) }
}
