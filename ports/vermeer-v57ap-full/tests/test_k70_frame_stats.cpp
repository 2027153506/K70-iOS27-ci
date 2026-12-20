// Host unit test for K70FrameStats.h
#include <cassert>
#include <cstdio>
#include "K70FrameStats.h"

int main() {
    K70FrameStats s{};
    uint64_t t = 1000000ull;
    // 100 frames at ~120Hz (8333 us) + 4 frames at 16666 us + 1 frame at 40000 us + 1 idle gap (500000 us)
    k70_frame_stats_on_flip(&s, t, 400, 10, 100);
    for (int i = 0; i < 95; ++i) {
        t += 8333;
        k70_frame_stats_on_flip(&s, t, 500, (uint32_t)(11 + i), 200);
    }
    for (int i = 0; i < 4; ++i) {
        t += 16800;
        k70_frame_stats_on_flip(&s, t, 14000, (uint32_t)(107 + i * 2), 300);
    }
    t += 40000;
    k70_frame_stats_on_flip(&s, t, 20000, 118, 400);
    t += 500000; // idle gap (> 250ms), must NOT pollute active cadence
    k70_frame_stats_on_flip(&s, t, 300, 178, 500);

    assert(s.total_flips == 102);
    assert(s.active_intervals == 100);
    assert(s.idle_gaps == 1);
    assert(s.buckets[0] == 95);
    assert(s.buckets[3] == 4);
    assert(s.buckets[4] == 1);
    assert(s.val2flip_gt12ms == 5);
    assert(s.te_delta_1 == 95);
    assert(s.te_delta_2plus == 5);

    K70FrameSummary sum{};
    k70_frame_stats_summarize(&s, &sum);
    assert(sum.sample_count == 100);
    assert(sum.p50_us == 8333);
    assert(sum.p95_us == 16800);
    assert(sum.p99_us == 40000);
    assert(sum.max_us == 40000);
    assert(sum.hitch_gt12_5ms == 5);
    assert(sum.hitch_gt16_7ms == 5);
    assert(sum.hitch_gt33_3ms == 1);

    k70_frame_stats_on_tx_spin(&s, 1500);
    k70_frame_stats_on_tx_spin(&s, 4500);
    assert(s.tx_spin_count == 2 && s.tx_spin_sum_us == 6000 && s.tx_spin_max_us == 4500);

    k70_frame_stats_reset(&s);
    assert(s.generation == 1 && s.total_flips == 0 && s.ring_count == 0);
    printf("PASS test_k70_frame_stats: n=%u p50=%uus p95=%uus p99=%uus fps=%u.%u\n",
           sum.sample_count, sum.p50_us, sum.p95_us, sum.p99_us, sum.avg_fps_x10 / 10, sum.avg_fps_x10 % 10);
    return 0;
}
