// Host unit test for K70ChargeRing.h (offline wall-charger session freeze across Mac USB reconnect)
#include <cassert>
#include <cstdio>
#include "K70ChargeRing.h"

int main() {
    K70ChargeRing r{};
    k70_chg_ring_init(&r);

    // Gen 1: Boot on Mac USB (SDP 5V / 500mA; K70 ADSP still reports static power_max_w=33W on SDP!)
    K70ChargeSample s{};
    s.uptime_ms = 10000; s.online = 1; s.soc = 55; s.usb_type = 1; s.real_type = 1; s.power_max_w = 33;
    s.usb_mv = 5100; s.usb_ma = 450; s.batt_mv = 4050; s.batt_ma = -300; s.batt_temp_dc = 310;
    k70_chg_ring_record(&r, &s, K70ChgEvPeriodic);
    s.uptime_ms = 20000;
    k70_chg_ring_record(&r, &s, K70ChgEvPeriodic);
    assert(r.cur_gen == 1 && r.active.count == 2 && r.active.saw_pd_or_wall == 0);

    // Unplug Mac USB -> gen 1 frozen, gen 2 offline
    s.uptime_ms = 30000; s.online = 0; s.usb_type = 0; s.real_type = 0; s.usb_mv = 0; s.usb_ma = 0;
    k70_chg_ring_record(&r, &s, K70ChgEvNotify);
    assert(r.cur_gen == 2 && r.frozen.gen == 1 && r.frozen.count == 3 && r.frozen_wall.count == 0);

    // Plug original 120W wall brick (PD_PPS, 18V / 5.5A = 99W, PD verified!) -> gen 3
    s.uptime_ms = 35000; s.online = 1; s.usb_type = 8; s.real_type = 8; s.power_max_w = 120;
    s.usb_mv = 9000; s.usb_ma = 3000; s.batt_mv = 4150; s.batt_ma = 5000; s.batt_temp_dc = 340;
    k70_chg_ring_record(&r, &s, K70ChgEvNotify);
    s.uptime_ms = 45000; s.usb_mv = 18000; s.usb_ma = 5500; s.batt_ma = 12000; s.batt_temp_dc = 385;
    s.auth_flags = 0x0505; s.auth_verified = 0x05;
    k70_chg_ring_record(&r, &s, K70ChgEvAuth);
    assert(r.cur_gen == 3 && r.active.saw_pd_or_wall == 1 && r.active.peak_usb_mw == 99000 && r.active.auth_passed == 1);

    // Unplug 120W wall brick -> gen 3 frozen into BOTH frozen and frozen_wall
    s.uptime_ms = 90000; s.online = 0; s.usb_type = 0; s.real_type = 0; s.usb_mv = 0; s.usb_ma = 0; s.batt_ma = -200;
    k70_chg_ring_record(&r, &s, K70ChgEvNotify);
    assert(r.cur_gen == 4 && r.frozen_wall.gen == 3 && r.frozen_wall.peak_usb_mw == 99000 && r.frozen_wall.auth_passed == 1);

    // Reconnect Mac USB (SDP with K70 static power_max_w=33W) to run `chglog` -> gen 5, MUST NOT overwrite frozen_wall!
    s.uptime_ms = 95000; s.online = 1; s.usb_type = 1; s.real_type = 1; s.power_max_w = 33;
    s.usb_mv = 5050; s.usb_ma = 480; s.batt_ma = -100; s.auth_flags = 0; s.auth_verified = 0;
    k70_chg_ring_record(&r, &s, K70ChgEvNotify);
    s.uptime_ms = 105000;
    k70_chg_ring_record(&r, &s, K70ChgEvPeriodic);
    assert(r.cur_gen == 5 && r.active.saw_pd_or_wall == 0);
    assert(r.frozen_wall.gen == 3 && r.frozen_wall.count == 3 && r.frozen_wall.peak_usb_mw == 99000);
    assert(r.frozen_wall.peak_power_max_w == 120 && r.frozen_wall.peak_temp_dc == 385);

    printf("PASS test_k70_charge_ring: active_gen=%u frozen_wall_gen=%u peak=%dmW(%uW) samples=%u\n",
           r.active.gen, r.frozen_wall.gen, r.frozen_wall.peak_usb_mw, r.frozen_wall.peak_power_max_w, r.frozen_wall.count);
    return 0;
}
