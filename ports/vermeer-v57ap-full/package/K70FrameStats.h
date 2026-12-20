// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bounded, zero-printf per-frame flip interval & display-stall ring for Redmi K70 (vermeer).
// Safe on both kernel IOWorkLoop (no heap alloc, no float, plain .bss zero-init) and host unit tests.
#ifndef K70_FRAME_STATS_H
#define K70_FRAME_STATS_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

#define K70_FRAME_RING_CAP 512u
// Two single-producer timelines. A host must report gaps, overwrite, and missed PP observations.
#ifdef K70_FRAME_TRACE
extern void k70_trace_display_event(unsigned kind, uint64_t us);
#else
static inline void k70_trace_display_event(unsigned kind,uint64_t us) {(void)kind;(void)us;}
#endif
#define K70_FRAME_ACTIVE_MAX_US 250000u /* legacy diagnostic ring only. A gap may be a stall */

typedef struct {
    uint64_t all_sum_us,all_max_us,pp_last_us,pp_max_us,pp_sum_us;
    uint32_t all_count,pp_count,pp_intervals,pp_gaps,nonmonotonic,pp_lost;
    uint32_t generation;
    uint32_t total_flips;
    uint32_t active_intervals;
    uint32_t idle_gaps;
    uint64_t last_flip_us;
    uint64_t active_dt_sum_us;
    uint32_t active_dt_min_us;
    uint32_t active_dt_max_us;
    /* Buckets for active intervals (120 Hz target = 8333 us):
     * [0] <= 9500 us (on-time 120Hz)
     * [1] 9501..12500 us (1.14x..1.5x)
     * [2] 12501..16700 us (>1.5x = missed 120Hz slot)
     * [3] 16701..33333 us (>2x = <60Hz hitch)
     * [4] > 33333 us (>4x = severe jank) */
    uint32_t buckets[5];
    uint32_t ring_write;
    uint32_t ring_count;
    uint32_t dt_ring[K70_FRAME_RING_CAP];
    /* Validation-to-flip delay in this measurement window */
    uint32_t val2flip_count;
    uint64_t val2flip_sum_us;
    uint32_t val2flip_max_us;
    uint32_t val2flip_gt12ms;
    /* DPU cmd-mode TX busy deferrals (fenceTimer) & waitCmdTxIdle busy-spins */
    uint32_t tx_defer_count;
    uint32_t tx_spin_count;
    uint64_t tx_spin_sum_us;
    uint32_t tx_spin_max_us;
    uint32_t tx_timeout_count;
    /* Vsync timer cadence & panel TE observation */
    uint32_t vsync_ticks;
    uint32_t vsync_late;
    uint32_t te_prev_cnt;
    uint32_t te_cnt_valid;
    uint32_t te_delta_0;
    uint32_t te_delta_1;
    uint32_t te_delta_2plus;
    uint32_t te_line_min;
    uint32_t te_line_max;
} K70FrameStats;

typedef struct {
    uint32_t sample_count;
    uint32_t avg_us;
    uint32_t min_us;
    uint32_t p50_us;
    uint32_t p95_us;
    uint32_t p99_us;
    uint32_t max_us;
    uint32_t avg_fps_x10; /* tenths of FPS, e.g. 1185 = 118.5 fps */
    uint32_t hitch_gt12_5ms;
    uint32_t hitch_gt16_7ms;
    uint32_t hitch_gt33_3ms;
} K70FrameSummary;

static inline void k70_frame_stats_reset(K70FrameStats *s) {
    const uint32_t next_gen = s->generation + 1u;
    memset(s, 0, sizeof(*s));
    s->generation = next_gen;
}

static inline void k70_frame_stats_on_flip(
    K70FrameStats *s,
    uint64_t now_us,
    uint32_t val2flip_us,
    uint32_t te_cnt_16,
    uint32_t te_line_16
) {
    k70_trace_display_event(0,now_us);
    s->total_flips++;
    if (val2flip_us > 0u) {
        s->val2flip_count++;
        s->val2flip_sum_us += val2flip_us;
        if (val2flip_us > s->val2flip_max_us) s->val2flip_max_us = val2flip_us;
        if (val2flip_us > 12500u) s->val2flip_gt12ms++;
    }
    if (s->te_line_min == 0u || (te_line_16 > 0u && te_line_16 < s->te_line_min)) {
        if (te_line_16 > 0u) s->te_line_min = te_line_16;
    }
    if (te_line_16 > s->te_line_max) s->te_line_max = te_line_16;

    if (s->last_flip_us > 0u && now_us > s->last_flip_us) {
        const uint64_t dt64 = now_us - s->last_flip_us;
        s->all_count++;s->all_sum_us+=dt64;
        if(dt64>s->all_max_us)s->all_max_us=dt64;
        if (dt64 <= K70_FRAME_ACTIVE_MAX_US) {
            const uint32_t dt = (uint32_t)dt64;
            s->active_intervals++;
            s->active_dt_sum_us += dt;
            if (s->active_dt_min_us == 0u || dt < s->active_dt_min_us) s->active_dt_min_us = dt;
            if (dt > s->active_dt_max_us) s->active_dt_max_us = dt;
            if (dt <= 9500u) s->buckets[0]++;
            else if (dt <= 12500u) s->buckets[1]++;
            else if (dt <= 16700u) s->buckets[2]++;
            else if (dt <= 33333u) s->buckets[3]++;
            else s->buckets[4]++;

            s->dt_ring[s->ring_write & (K70_FRAME_RING_CAP - 1u)] = dt;
            s->ring_write++;
            if (s->ring_count < K70_FRAME_RING_CAP) s->ring_count++;

            if (s->te_cnt_valid) {
                const uint32_t dte = (te_cnt_16 - s->te_prev_cnt) & 0xffffu;
                if (dte == 0u) s->te_delta_0++;
                else if (dte == 1u) s->te_delta_1++;
                else s->te_delta_2plus++;
            }
        } else {
            s->idle_gaps++;
        }
    }
    if (s->last_flip_us && now_us<=s->last_flip_us)++s->nonmonotonic;
    s->last_flip_us = now_us;
    s->te_prev_cnt = te_cnt_16 & 0xffffu;
    s->te_cnt_valid = 1u;
}

static inline void k70_frame_pp(K70FrameStats *s,uint64_t us,int success) {
    k70_trace_display_event(1,success?us:0);
    if(!success){s->pp_lost++;s->pp_last_us=0;return;}
    if(s->pp_last_us && us>s->pp_last_us) {
        uint64_t dt=us-s->pp_last_us;
        ++s->pp_intervals;s->pp_sum_us+=dt;
        if(dt>s->pp_max_us)s->pp_max_us=dt;
        if(dt>250000)++s->pp_gaps;
    } else if(s->pp_last_us) ++s->nonmonotonic;
    s->pp_last_us=us;++s->pp_count;
}

static inline void k70_frame_stats_on_tx_spin(K70FrameStats *s, uint32_t spun_us) {
    if (spun_us == 0u) return;
    s->tx_spin_count++;
    s->tx_spin_sum_us += spun_us;
    if (spun_us > s->tx_spin_max_us) s->tx_spin_max_us = spun_us;
}

static inline void k70_frame_stats_sort_u32(uint32_t *a, uint32_t n) {
    /* Simple in-place shell sort: deterministic, zero recursion, fast for n <= 512 */
    static const uint16_t gaps[] = {257, 113, 53, 23, 11, 5, 3, 1};
    for (size_t gi = 0; gi < sizeof(gaps) / sizeof(gaps[0]); ++gi) {
        const uint32_t gap = gaps[gi];
        for (uint32_t i = gap; i < n; ++i) {
            const uint32_t v = a[i];
            uint32_t j = i;
            while (j >= gap && a[j - gap] > v) {
                a[j] = a[j - gap];
                j -= gap;
            }
            a[j] = v;
        }
    }
}

static inline void k70_frame_stats_summarize(const K70FrameStats *s, K70FrameSummary *out) {
    memset(out, 0, sizeof(*out));
    uint32_t n = s->ring_count;
    if (n == 0u) return;
    if (n > K70_FRAME_RING_CAP) n = K70_FRAME_RING_CAP;

    uint32_t tmp[K70_FRAME_RING_CAP];
    const uint32_t start = (s->ring_write >= n) ? (s->ring_write - n) : 0u;
    uint64_t sum = 0;
    for (uint32_t i = 0; i < n; ++i) {
        const uint32_t v = s->dt_ring[(start + i) & (K70_FRAME_RING_CAP - 1u)];
        tmp[i] = v;
        sum += v;
        if (v > 12500u) out->hitch_gt12_5ms++;
        if (v > 16700u) out->hitch_gt16_7ms++;
        if (v > 33333u) out->hitch_gt33_3ms++;
    }
    k70_frame_stats_sort_u32(tmp, n);
    out->sample_count = n;
    out->avg_us = (uint32_t)(sum / n);
    out->min_us = tmp[0];
    const uint32_t i50 = (n * 50u) / 100u;
    const uint32_t i95 = (n * 95u) / 100u;
    const uint32_t i99 = (n * 99u) / 100u;
    out->p50_us = tmp[i50 < n ? i50 : (n - 1u)];
    out->p95_us = tmp[i95 < n ? i95 : (n - 1u)];
    out->p99_us = tmp[i99 < n ? i99 : (n - 1u)];
    out->max_us = tmp[n - 1u];
    out->avg_fps_x10 = out->avg_us ? (uint32_t)(10000000ull / out->avg_us) : 0u;
}

#ifdef __cplusplus
}
#endif

#endif /* K70_FRAME_STATS_H */
