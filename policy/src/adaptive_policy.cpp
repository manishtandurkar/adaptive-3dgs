#include "adaptive_policy.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <new>

struct ap_policy {
    ap_config config;
    int tier;
    int down_count;
    int up_count;
    int dwell;
    int since_upgrade;
    int backoff;
    int stable_steps;
    double frame_ema;
    int frame_samples;
};

namespace {

const double kUnknown = std::numeric_limits<double>::quiet_NaN();

bool known(double v) {
    return !std::isnan(v);
}

bool known(int v) {
    return v >= 0;
}

struct Assessment {
    bool critical;
    unsigned int pressure;
    unsigned int blocking;
    bool power_capped;
};

void assess_gpu(const ap_config &c, double headroom, Assessment &a) {
    if (!known(headroom)) {
        return;
    }
    if (headroom < c.headroom_critical_frac) {
        a.critical = true;
        a.pressure |= AP_REASON_GPU_MEMORY;
    } else if (headroom < c.headroom_low_frac) {
        a.pressure |= AP_REASON_GPU_MEMORY;
    }
    if (!(headroom > c.headroom_high_frac)) {
        a.blocking |= AP_REASON_GPU_MEMORY;
    }
}

void assess_system_memory(const ap_config &c, int pressure, int free_pct, Assessment &a) {
    if (known(pressure)) {
        if (pressure >= 4) {
            a.critical = true;
            a.pressure |= AP_REASON_SYSTEM_MEMORY;
        } else if (pressure >= 2) {
            a.pressure |= AP_REASON_SYSTEM_MEMORY;
        }
        if (pressure >= 2) {
            a.blocking |= AP_REASON_SYSTEM_MEMORY;
        }
    }
    if (known(free_pct)) {
        if (free_pct < c.free_pct_critical) {
            a.critical = true;
            a.pressure |= AP_REASON_SYSTEM_MEMORY;
        } else if (free_pct < c.free_pct_low) {
            a.pressure |= AP_REASON_SYSTEM_MEMORY;
        }
        if (free_pct <= c.free_pct_high) {
            a.blocking |= AP_REASON_SYSTEM_MEMORY;
        }
    }
}

void assess_thermal_and_frame(const ap_config &c, int thermal, double frame, Assessment &a) {
    bool frame_known = known(frame);
    bool frame_slow = frame_known && frame > c.frame_down_ms;
    bool frame_fast = frame_known && frame < c.frame_up_ms;

    if (known(thermal)) {
        if (thermal >= 3) {
            a.critical = true;
            a.pressure |= AP_REASON_THERMAL;
        } else if (thermal >= 2) {
            a.pressure |= AP_REASON_THERMAL;
        } else if (thermal == 1 && frame_slow) {
            a.pressure |= AP_REASON_THERMAL | AP_REASON_FRAME_TIME;
        }
        if (thermal >= 2 || (thermal == 1 && !frame_fast)) {
            a.blocking |= AP_REASON_THERMAL;
        }
    }
    if (frame_known && frame > c.frame_down_ms * c.frame_severe_factor) {
        a.pressure |= AP_REASON_FRAME_TIME;
    }
    if (frame_known && !frame_fast) {
        a.blocking |= AP_REASON_FRAME_TIME;
    }
}

void assess_power(const ap_config &c, const ap_reading &r, Assessment &a) {
    bool low_power = r.low_power_mode == 1;
    bool low_battery = r.on_battery == 1 && known(r.battery_pct) && r.battery_pct <= c.low_battery_pct;
    a.power_capped = low_power || low_battery;
}

Assessment assess(const ap_config &c, const ap_reading &r, double frame) {
    Assessment a{false, 0u, 0u, false};
    assess_gpu(c, r.gpu_headroom_frac, a);
    assess_system_memory(c, r.sys_mem_pressure, r.sys_mem_free_pct, a);
    assess_thermal_and_frame(c, r.thermal_state, frame, a);
    assess_power(c, r, a);
    return a;
}

bool at_sysmem_floor(const ap_config &c, const Assessment &a, int tier) {
    bool only_system_memory = (a.pressure & ~AP_REASON_SYSTEM_MEMORY) == 0u;
    return only_system_memory && tier >= c.sysmem_floor_tier;
}

int clamp_tier(const ap_config &c, int tier, int min_tier) {
    return std::clamp(tier, min_tier, c.num_tiers - 1);
}

}

extern "C" {

ap_reading ap_unknown_reading(void) {
    ap_reading r;
    r.gpu_headroom_frac = kUnknown;
    r.sys_mem_pressure = -1;
    r.sys_mem_free_pct = -1;
    r.thermal_state = -1;
    r.on_battery = -1;
    r.battery_pct = -1;
    r.low_power_mode = -1;
    r.frame_ms = kUnknown;
    return r;
}

ap_config ap_default_config(void) {
    ap_config c{};
    const double tiers[] = {1.0, 0.75, 0.5, 0.35, 0.25, 0.15, 0.1};
    c.num_tiers = 7;
    for (int i = 0; i < c.num_tiers; ++i) {
        c.tier_fractions[i] = tiers[i];
    }
    c.headroom_critical_frac = 0.03;
    c.headroom_low_frac = 0.10;
    c.headroom_high_frac = 0.20;
    c.free_pct_critical = 5;
    c.free_pct_low = 15;
    c.free_pct_high = 25;
    c.frame_down_ms = 16.7;
    c.frame_up_ms = 12.0;
    c.frame_severe_factor = 1.5;
    c.frame_ema_alpha = 0.1;
    c.frame_warmup_steps = 10;
    c.low_battery_pct = 20;
    c.power_cap_tier = 2;
    c.sysmem_floor_tier = 3;
    c.down_hold_steps = 3;
    c.up_hold_steps = 30;
    c.min_dwell_steps = 5;
    c.flap_window_steps = 50;
    c.max_backoff = 8;
    c.backoff_decay_steps = 300;
    return c;
}

ap_policy *ap_create(const ap_config *config) {
    if (config == nullptr || config->num_tiers < 1 || config->num_tiers > AP_MAX_TIERS) {
        return nullptr;
    }
    ap_policy *p = new (std::nothrow) ap_policy;
    if (p == nullptr) {
        return nullptr;
    }
    p->config = *config;
    p->tier = 0;
    p->down_count = 0;
    p->up_count = 0;
    p->dwell = 0;
    p->since_upgrade = config->flap_window_steps + 1;
    p->backoff = 1;
    p->stable_steps = 0;
    p->frame_ema = kUnknown;
    p->frame_samples = 0;
    return p;
}

void ap_destroy(ap_policy *policy) {
    delete policy;
}

int ap_current_tier(const ap_policy *policy) {
    return policy->tier;
}

ap_decision ap_step(ap_policy *policy, const ap_reading *reading) {
    ap_policy &p = *policy;
    const ap_config &c = p.config;

    if (known(reading->frame_ms) && ++p.frame_samples > c.frame_warmup_steps) {
        if (known(p.frame_ema)) {
            p.frame_ema += c.frame_ema_alpha * (reading->frame_ms - p.frame_ema);
        } else {
            p.frame_ema = reading->frame_ms;
        }
    }

    Assessment a = assess(c, *reading, p.frame_ema);
    p.dwell += 1;
    p.since_upgrade += 1;

    int min_tier = a.power_capped ? std::min(c.power_cap_tier, c.num_tiers - 1) : 0;
    int up_hold = c.up_hold_steps * p.backoff;
    int next = p.tier;

    if (a.critical) {
        p.up_count = 0;
        p.down_count += 1;
        if (p.dwell >= c.down_hold_steps) {
            next = p.tier + 2;
        }
    } else if (a.pressure != 0u && !at_sysmem_floor(c, a, p.tier)) {
        p.up_count = 0;
        p.down_count += 1;
        if (p.down_count >= c.down_hold_steps && p.dwell >= c.min_dwell_steps) {
            next = p.tier + 1;
        }
    } else if (a.pressure != 0u) {
        p.down_count = 0;
        p.up_count = 0;
    } else if (a.blocking == 0u) {
        p.down_count = 0;
        p.up_count += 1;
        if (p.up_count >= up_hold && p.dwell >= c.min_dwell_steps) {
            next = p.tier - 1;
        }
    } else {
        p.down_count = 0;
        p.up_count = 0;
    }

    next = clamp_tier(c, next, min_tier);

    if (next > p.tier && p.since_upgrade <= c.flap_window_steps) {
        p.backoff = std::min(p.backoff * 2, c.max_backoff);
    }
    if (next < p.tier) {
        p.since_upgrade = 0;
    }

    ap_decision d{};
    d.changed = next != p.tier;
    if (d.changed) {
        p.tier = next;
        p.dwell = 0;
        p.down_count = 0;
        p.up_count = 0;
        p.stable_steps = 0;
    } else {
        p.stable_steps += 1;
        if (p.backoff > 1 && p.stable_steps >= c.backoff_decay_steps) {
            p.backoff /= 2;
            p.stable_steps = 0;
        }
    }

    d.tier = p.tier;
    d.fraction = c.tier_fractions[p.tier];
    d.pressure_reasons = a.pressure | (a.power_capped ? AP_REASON_POWER : 0u);
    d.blocking_reasons = a.blocking;
    d.frame_ms_smoothed = p.frame_ema;
    d.up_hold_steps = c.up_hold_steps * p.backoff;
    return d;
}

}
