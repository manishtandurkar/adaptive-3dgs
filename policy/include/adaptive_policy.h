#ifndef ADAPTIVE_POLICY_H
#define ADAPTIVE_POLICY_H

#ifdef __cplusplus
extern "C" {
#endif

#define AP_MAX_TIERS 8

#define AP_REASON_GPU_MEMORY 1u
#define AP_REASON_SYSTEM_MEMORY 2u
#define AP_REASON_THERMAL 4u
#define AP_REASON_FRAME_TIME 8u
#define AP_REASON_POWER 16u

typedef struct ap_reading {
    double gpu_headroom_frac;
    int sys_mem_pressure;
    int sys_mem_free_pct;
    int thermal_state;
    int on_battery;
    int battery_pct;
    int low_power_mode;
    double frame_ms;
} ap_reading;

typedef struct ap_config {
    int num_tiers;
    double tier_fractions[AP_MAX_TIERS];

    double headroom_critical_frac;
    double headroom_low_frac;
    double headroom_high_frac;
    int free_pct_critical;
    int free_pct_low;
    int free_pct_high;
    double frame_down_ms;
    double frame_up_ms;
    double frame_severe_factor;
    double frame_ema_alpha;
    int frame_warmup_steps;
    int low_battery_pct;
    int power_cap_tier;
    int sysmem_floor_tier;

    int down_hold_steps;
    int up_hold_steps;
    int min_dwell_steps;
    int flap_window_steps;
    int max_backoff;
    int backoff_decay_steps;
} ap_config;

typedef struct ap_decision {
    int tier;
    double fraction;
    int changed;
    unsigned int pressure_reasons;
    unsigned int blocking_reasons;
    double frame_ms_smoothed;
    int up_hold_steps;
} ap_decision;

typedef struct ap_policy ap_policy;

ap_reading ap_unknown_reading(void);
ap_config ap_default_config(void);
ap_policy *ap_create(const ap_config *config);
void ap_destroy(ap_policy *policy);
ap_decision ap_step(ap_policy *policy, const ap_reading *reading);
int ap_current_tier(const ap_policy *policy);

#ifdef __cplusplus
}
#endif

#endif
