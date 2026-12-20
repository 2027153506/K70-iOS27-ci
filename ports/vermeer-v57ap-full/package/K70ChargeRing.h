// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline bounded RAM charging telemetry ring for Redmi K70 (vermeer).
// Groups samples by plug/unplug generation and freezes the last wall/charger session
// so reconnecting Mac USB (for `chglog` export) never overwrites offline wall-brick data.
#ifndef K70_CHARGE_RING_H
#define K70_CHARGE_RING_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

#define K70_CHG_SESSION_CAP 512u

enum {
    K70ChgEvPeriodic = 0,
    K70ChgEvNotify = 1,
    K70ChgEvPlug = 2,
    K70ChgEvUnplug = 3,
    K70ChgEvAuth = 4,
    K70ChgEvTypeChange = 5,
    K70ChgEvLimit = 6
};

typedef struct {
    uint32_t uptime_ms;
    uint32_t gen;
    uint32_t seq;
    uint32_t valid_mask;
    uint32_t interval_ms,cycle,observed_ms;
    uint8_t event;
    uint8_t soc;
    uint8_t online;
    uint8_t usb_type;
    uint8_t adapter_type;
    uint8_t real_type;
    uint8_t charge_type;
    uint8_t batt_status;
    int16_t batt_temp_dc;    /* 0.1 C (e.g. 345 = 34.5C) */
    int16_t thermal_level;
    int16_t batt_mv;
    int16_t batt_ma;         /* positive = charging into battery */
    int16_t usb_mv;
    int16_t usb_ma;
    int16_t input_limit_ma;
    int16_t usb_max_ma;
    int16_t chg_cur_ma;
    uint16_t power_max_w;
    uint16_t auth_flags;     /* native_charger_stats[13] */
    uint8_t auth_state;
    uint8_t auth_verified;   /* bit0=gauge0, bit1=gauge1, bit2=adapter */
    int16_t auth_result;
    int16_t ucsi_state;
    uint32_t ucsi_status;
} K70ChargeSample;

typedef struct {
    uint32_t gen;
    uint32_t start_ms;
    uint32_t end_ms;
    uint32_t total_samples;
    uint32_t write_idx;
    uint32_t count;
    int32_t peak_usb_mw;
    int32_t peak_batt_mw;
    int16_t peak_usb_mv;
    int16_t peak_usb_ma;
    int16_t peak_batt_ma;
    int16_t peak_temp_dc;
    uint16_t peak_power_max_w;
    uint8_t max_usb_type;
    uint8_t max_real_type;
    uint8_t saw_pd_or_wall;  /* 1 if non-SDP or >10W or PD seen in this session */
    uint8_t auth_passed;
    K70ChargeSample samples[K70_CHG_SESSION_CAP];
} K70ChargeSession;

typedef struct {
    uint32_t seq;
    uint32_t cur_gen;
    uint8_t last_online;
    uint8_t last_online_valid;
    uint32_t last_sample_ms;
    uint32_t freeze_count;
    K70ChargeSession active;
    K70ChargeSession frozen;       /* last completed session (wall/PD prioritized over trivial glitches) */
    K70ChargeSession frozen_wall;  /* dedicated preserved copy of the latest wall/PD session (never overwritten by SDP Mac USB) */
} K70ChargeRing;

static inline int k70_chg_is_wall_or_pd(const K70ChargeSample *s) {
    if (!s->online) return 0;
    /* USB types: 2=DCP, 6=PD, 7=PD_DRP, 8=PD_PPS; real_type >= 2 (non-SDP/non-CDP=3) or USB >= 6.5V or >= 1.5A.
     * Note: K70 ADSP reports a static baseline power_max_w=33W even on 5V/0.5A Mac SDP, never identify a charger by its power rating. */
    if (s->usb_type == 2 || s->usb_type >= 6) return 1;
    if (s->real_type == 2 || s->real_type >= 6) return 1;
    if (s->usb_mv >= 6500 || s->usb_ma >= 1500) return 1;
    return 0;
}

static inline void k70_chg_session_reset(K70ChargeSession *sess, uint32_t gen, uint32_t now_ms) {
    memset(sess, 0, sizeof(*sess));
    sess->gen = gen;
    sess->start_ms = now_ms;
    sess->end_ms = now_ms;
}

static inline void k70_chg_ring_init(K70ChargeRing *r) {
    memset(r, 0, sizeof(*r));
}

static inline void k70_chg_ring_freeze_active(K70ChargeRing *r) {
    if (!r->active.count || !r->last_online) return;
    /* Preserve rich wall/PD sessions separately so host Mac USB reconnect never clobbers them. */
    if (r->active.saw_pd_or_wall) {
        r->frozen_wall = r->active;
    }
    {
        r->frozen = r->active;
        r->freeze_count++;
    }
}

static inline void k70_chg_ring_record(K70ChargeRing *r, const K70ChargeSample *in, uint8_t event) {
    K70ChargeSample s = *in;
    const uint8_t online_now = s.online ? 1u : 0u;

    if (!r->last_online_valid) {
        r->last_online_valid = 1u;
        r->last_online = online_now;
        r->cur_gen = 1u;
        k70_chg_session_reset(&r->active, r->cur_gen, s.uptime_ms);
    } else if (online_now != r->last_online) {
        if (!online_now) {
            /* Unplug: append unplug sample to active session, then freeze it! */
            s.event = K70ChgEvUnplug;
            s.gen = r->cur_gen;
            s.seq = ++r->seq;
            s.interval_ms = r->last_sample_ms ? (s.uptime_ms - r->last_sample_ms) : 0u;
            r->last_sample_ms = s.uptime_ms;
            r->active.samples[r->active.write_idx & (K70_CHG_SESSION_CAP - 1u)] = s;
            r->active.write_idx++;
            if (r->active.count < K70_CHG_SESSION_CAP) r->active.count++;
            r->active.total_samples++;
            r->active.end_ms = s.uptime_ms;
            k70_chg_ring_freeze_active(r);
            r->last_online = 0u;
            r->cur_gen++;
            k70_chg_session_reset(&r->active, r->cur_gen, s.uptime_ms);
            return;
        } else {
            /* New plug-in: freeze prior offline session if non-empty, start new generation */
            if (r->active.count > 0u) k70_chg_ring_freeze_active(r);
            r->last_online = 1u;
            r->cur_gen++;
            k70_chg_session_reset(&r->active, r->cur_gen, s.uptime_ms);
            event = K70ChgEvPlug;
        }
    }

    s.event = event;
    s.gen = r->cur_gen;
    s.seq = ++r->seq;
    s.interval_ms = r->last_sample_ms ? (s.uptime_ms - r->last_sample_ms) : 0u;
    r->last_sample_ms = s.uptime_ms;

    K70ChargeSession *a = &r->active;
    if (a->total_samples == 0u) a->start_ms = s.uptime_ms;
    a->end_ms = s.uptime_ms;
    a->samples[a->write_idx & (K70_CHG_SESSION_CAP - 1u)] = s;
    a->write_idx++;
    if (a->count < K70_CHG_SESSION_CAP) a->count++;
    a->total_samples++;

    if (s.usb_mv > 0 && s.usb_ma > 0) {
        const int32_t mw = ((int32_t)s.usb_mv * (int32_t)s.usb_ma) / 1000;
        if (mw > a->peak_usb_mw) a->peak_usb_mw = mw;
    }
    if (s.batt_mv > 0 && s.batt_ma > 0) {
        const int32_t bmw = ((int32_t)s.batt_mv * (int32_t)s.batt_ma) / 1000;
        if (bmw > a->peak_batt_mw) a->peak_batt_mw = bmw;
    }
    if (s.usb_mv > a->peak_usb_mv) a->peak_usb_mv = s.usb_mv;
    if (s.usb_ma > a->peak_usb_ma) a->peak_usb_ma = s.usb_ma;
    if (s.batt_ma > a->peak_batt_ma) a->peak_batt_ma = s.batt_ma;
    if (s.batt_temp_dc > a->peak_temp_dc) a->peak_temp_dc = s.batt_temp_dc;
    if (s.power_max_w > a->peak_power_max_w) a->peak_power_max_w = s.power_max_w;
    if (s.usb_type > a->max_usb_type) a->max_usb_type = s.usb_type;
    if (s.real_type > a->max_real_type) a->max_real_type = s.real_type;
    if (k70_chg_is_wall_or_pd(&s)) a->saw_pd_or_wall = 1u;
    if ((s.auth_flags & 0x0404u) == 0x0404u || (s.auth_verified & 0x04u)) a->auth_passed = 1u;
}

#ifdef __cplusplus
}
#endif

#endif /* K70_CHARGE_RING_H */
