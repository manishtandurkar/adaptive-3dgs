#define DOCTEST_CONFIG_IMPLEMENT_WITH_MAIN
#include "doctest/doctest.h"

#include "adaptive_policy.h"

#include <cmath>
#include <memory>
#include <vector>

namespace {

struct PolicyDeleter {
    void operator()(ap_policy *p) const {
        ap_destroy(p);
    }
};

using Policy = std::unique_ptr<ap_policy, PolicyDeleter>;

Policy make_policy(const ap_config &config) {
    return Policy(ap_create(&config));
}

Policy make_policy() {
    return make_policy(ap_default_config());
}

ap_reading calm() {
    ap_reading r = ap_unknown_reading();
    r.gpu_headroom_frac = 0.8;
    r.sys_mem_pressure = 1;
    r.sys_mem_free_pct = 50;
    r.thermal_state = 0;
    r.on_battery = 0;
    r.battery_pct = 100;
    r.low_power_mode = 0;
    r.frame_ms = 16.7;
    return r;
}

ap_decision run(ap_policy *p, const ap_reading &r, int steps) {
    ap_decision d{};
    for (int i = 0; i < steps; ++i) {
        d = ap_step(p, &r);
    }
    return d;
}

int count_changes(ap_policy *p, const std::vector<ap_reading> &readings) {
    int changes = 0;
    for (const ap_reading &r : readings) {
        if (ap_step(p, &r).changed) {
            changes += 1;
        }
    }
    return changes;
}

}

TEST_CASE("starts at full detail and stays there when calm") {
    Policy p = make_policy();
    ap_decision d = run(p.get(), calm(), 500);
    CHECK(d.tier == 0);
    CHECK(d.fraction == doctest::Approx(1.0));
    CHECK(d.pressure_reasons == 0u);
    CHECK(d.blocking_reasons == 0u);
}

TEST_CASE("rejects invalid configs") {
    ap_config c = ap_default_config();
    c.num_tiers = 0;
    CHECK(ap_create(&c) == nullptr);
    c.num_tiers = AP_MAX_TIERS + 1;
    CHECK(ap_create(&c) == nullptr);
    CHECK(ap_create(nullptr) == nullptr);
}

TEST_CASE("unknown signals neither downgrade nor block upgrades") {
    Policy p = make_policy();
    ap_reading r = ap_unknown_reading();
    ap_decision d = run(p.get(), r, 200);
    CHECK(d.tier == 0);
    CHECK(d.pressure_reasons == 0u);
    CHECK(d.blocking_reasons == 0u);
}

TEST_CASE("low gpu headroom downgrades one tier after the hold period") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading r = calm();
    r.gpu_headroom_frac = 0.05;
    for (int i = 1; i < c.min_dwell_steps; ++i) {
        CHECK(ap_step(p.get(), &r).tier == 0);
    }
    ap_decision d = ap_step(p.get(), &r);
    CHECK(d.changed == 1);
    CHECK(d.tier == 1);
    CHECK((d.pressure_reasons & AP_REASON_GPU_MEMORY) != 0u);
}

TEST_CASE("sustained pressure walks down to the lowest tier and stops") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading r = calm();
    r.sys_mem_pressure = 2;
    ap_decision d = run(p.get(), r, 1000);
    CHECK(d.tier == c.num_tiers - 1);
    CHECK(d.fraction == doctest::Approx(c.tier_fractions[c.num_tiers - 1]));
}

TEST_CASE("critical pressure drops two tiers at once") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading r = calm();
    r.gpu_headroom_frac = 0.01;
    ap_decision d = run(p.get(), r, c.down_hold_steps);
    CHECK(d.changed == 1);
    CHECK(d.tier == 2);
}

TEST_CASE("critical system memory and critical thermal state are critical") {
    ap_config c = ap_default_config();
    ap_reading mem = calm();
    mem.sys_mem_pressure = 4;
    ap_reading free_low = calm();
    free_low.sys_mem_free_pct = 3;
    ap_reading hot = calm();
    hot.thermal_state = 3;
    for (const ap_reading &r : {mem, free_low, hot}) {
        Policy p = make_policy(c);
        CHECK(run(p.get(), r, c.down_hold_steps).tier == 2);
    }
}

TEST_CASE("upgrade needs a long calm period, downgrade a short one") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading hot = calm();
    hot.thermal_state = 2;
    run(p.get(), hot, c.min_dwell_steps);
    REQUIRE(ap_current_tier(p.get()) == 1);

    ap_reading r = calm();
    for (int i = 1; i < c.up_hold_steps; ++i) {
        CHECK(ap_step(p.get(), &r).tier == 1);
    }
    ap_decision d = ap_step(p.get(), &r);
    CHECK(d.changed == 1);
    CHECK(d.tier == 0);
}

TEST_CASE("readings between the thresholds hold the current tier") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading low = calm();
    low.gpu_headroom_frac = 0.05;
    run(p.get(), low, c.min_dwell_steps);
    REQUIRE(ap_current_tier(p.get()) == 1);

    ap_reading middle = calm();
    middle.gpu_headroom_frac = 0.15;
    ap_decision d = run(p.get(), middle, 1000);
    CHECK(d.tier == 1);
    CHECK(d.pressure_reasons == 0u);
    CHECK((d.blocking_reasons & AP_REASON_GPU_MEMORY) != 0u);
}

TEST_CASE("fair thermal state alone does not downgrade") {
    Policy p = make_policy();
    ap_reading r = calm();
    r.thermal_state = 1;
    ap_decision d = run(p.get(), r, 500);
    CHECK(d.tier == 0);
    CHECK(d.pressure_reasons == 0u);
}

TEST_CASE("fair thermal state with slow frames downgrades") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading r = calm();
    r.thermal_state = 1;
    r.frame_ms = 26.0;
    ap_decision d = run(p.get(), r, 100);
    CHECK(d.tier > 0);
    CHECK((d.pressure_reasons & AP_REASON_THERMAL) != 0u);
    CHECK((d.pressure_reasons & AP_REASON_FRAME_TIME) != 0u);
}

TEST_CASE("moderately slow frames alone hold, severely slow frames downgrade") {
    ap_config c = ap_default_config();
    Policy moderate = make_policy(c);
    ap_reading r = calm();
    r.frame_ms = 26.0;
    CHECK(run(moderate.get(), r, 300).tier == 0);

    Policy severe = make_policy(c);
    r.frame_ms = c.frame_down_ms * c.frame_severe_factor + 5.0;
    CHECK(run(severe.get(), r, 300).tier > 0);
}

TEST_CASE("a single slow frame is smoothed away") {
    Policy p = make_policy();
    ap_reading r = calm();
    run(p.get(), r, 50);
    ap_reading spike = calm();
    spike.frame_ms = 100.0;
    ap_decision d = ap_step(p.get(), &spike);
    CHECK(d.frame_ms_smoothed < 30.0);
    d = run(p.get(), r, 100);
    CHECK(d.tier == 0);
}

TEST_CASE("low power mode caps detail immediately and lifts when it ends") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading r = calm();
    r.low_power_mode = 1;
    ap_decision d = ap_step(p.get(), &r);
    CHECK(d.tier == c.power_cap_tier);
    CHECK((d.pressure_reasons & AP_REASON_POWER) != 0u);

    d = run(p.get(), r, 1000);
    CHECK(d.tier == c.power_cap_tier);

    d = run(p.get(), calm(), 1000);
    CHECK(d.tier == 0);
}

TEST_CASE("low battery caps detail only when on battery") {
    ap_config c = ap_default_config();
    ap_reading plugged = calm();
    plugged.battery_pct = 10;
    Policy a = make_policy(c);
    CHECK(run(a.get(), plugged, 10).tier == 0);

    ap_reading unplugged = plugged;
    unplugged.on_battery = 1;
    Policy b = make_policy(c);
    CHECK(run(b.get(), unplugged, 10).tier == c.power_cap_tier);
}

TEST_CASE("pressure toggling faster than the hold periods does not oscillate") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading low = calm();
    low.gpu_headroom_frac = 0.05;
    std::vector<ap_reading> readings;
    for (int i = 0; i < 400; ++i) {
        readings.push_back(i % 4 < 2 ? low : calm());
    }
    CHECK(count_changes(p.get(), readings) == 0);
}

TEST_CASE("repeated flapping increases the upgrade hold") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading low = calm();
    low.gpu_headroom_frac = 0.05;

    run(p.get(), low, c.min_dwell_steps);
    REQUIRE(ap_current_tier(p.get()) == 1);
    run(p.get(), calm(), c.up_hold_steps);
    REQUIRE(ap_current_tier(p.get()) == 0);
    ap_decision d = run(p.get(), low, c.min_dwell_steps);
    REQUIRE(d.tier == 1);
    CHECK(d.up_hold_steps == 2 * c.up_hold_steps);

    d = run(p.get(), calm(), c.up_hold_steps);
    CHECK(d.tier == 1);
    d = run(p.get(), calm(), c.up_hold_steps);
    CHECK(d.tier == 0);
}

TEST_CASE("backoff decays after a long stable period") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading low = calm();
    low.gpu_headroom_frac = 0.05;
    run(p.get(), low, c.min_dwell_steps);
    run(p.get(), calm(), c.up_hold_steps);
    ap_decision d = run(p.get(), low, c.min_dwell_steps);
    REQUIRE(d.up_hold_steps == 2 * c.up_hold_steps);

    ap_reading middle = calm();
    middle.gpu_headroom_frac = 0.15;
    d = run(p.get(), middle, c.backoff_decay_steps);
    CHECK(d.up_hold_steps == c.up_hold_steps);
}

TEST_CASE("fraction always matches the configured tier") {
    ap_config c = ap_default_config();
    Policy p = make_policy(c);
    ap_reading r = calm();
    r.sys_mem_pressure = 2;
    for (int i = 0; i < 200; ++i) {
        ap_decision d = ap_step(p.get(), &r);
        CHECK(d.fraction == doctest::Approx(c.tier_fractions[d.tier]));
    }
}
