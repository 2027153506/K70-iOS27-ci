// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host ASan+UBSan test for K70CameraDemosaic.h (zero-fallback RAW10 -> NV12/BGRA/10-bit).
#include <cassert>
#include <cstdio>
#include <vector>
#include "K70CameraDemosaic.h"

static void setRaw10(uint8_t *buf, uint32_t stride, uint32_t x, uint32_t y, uint16_t v) {
    uint8_t *row = buf + (size_t)y * stride;
    uint32_t g = (x >> 2) * 5u, k = x & 3u;
    row[g + k] = (uint8_t)(v >> 2);
    row[g + 4] = (uint8_t)((row[g + 4] & ~(3u << (2u * k))) | ((v & 3u) << (2u * k)));
}

int main() {
    const uint32_t W = 128, H = 96, S = 160;
    std::vector<uint8_t> raw(S * H, 0);
    // Reject null/small/truncated inputs (no synthetic fallback).
    uint8_t y0[64 * 48], uv0[64 * 24], bgra0[64 * 48 * 4];
    K70RawFrameDesc bad{};
    assert(!k70_raw10_to_nv12(&bad, y0, 64, uv0, 64, 64, 48));
    bad = { raw.data(), S * H - 1, W, H, S, K70_CAM_BAYER_RGGB, 64, 0, false };
    assert(!k70_raw10_to_bgra(&bad, bgra0, 64 * 4, 64, 48));
    // Fill dark frame at black pedestal 64 -> stays near zero (does NOT stretch noise to bright gray).
    for (uint32_t y = 0; y < H; y++)
        for (uint32_t x = 0; x < W; x++)
            setRaw10(raw.data(), S, x, y, 64);
    K70RawFrameDesc desc{ raw.data(), S * H, W, H, S, K70_CAM_BAYER_RGGB, 64, 0, false };
    assert(k70_raw10_to_nv12(&desc, y0, 64, uv0, 64, 64, 48));
    assert(y0[0] == 0 && y0[64 * 24 + 32] == 0 && uv0[0] == 128 && uv0[1] == 128);
    // Fill left half bright red (R=564, G=64, B=64), right half bright green (R=64, G=564, B=64).
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            bool left = x < W / 2;
            uint32_t p = ((y & 1) << 1) | (x & 1); // RGGB: 0=R, 1=Gr, 2=Gb, 3=B
            uint16_t v = 64;
            if (left && p == 0) v = 564;
            if (!left && (p == 1 || p == 2)) v = 564;
            setRaw10(raw.data(), S, x, y, v);
        }
    }
    assert(k70_raw10_to_bgra(&desc, bgra0, 64 * 4, 64, 48));
    // Left pixel (8, 24): R high, G/B low. Right pixel (56, 24): G high, R/B low.
    uint8_t *lp = bgra0 + (24 * 64 + 8) * 4;
    uint8_t *rp = bgra0 + (24 * 64 + 56) * 4;
    assert(lp[2] > 100 && lp[1] < 5 && lp[0] < 5 && lp[3] == 255);
    assert(rp[1] > 100 && rp[2] < 5 && rp[0] < 5 && rp[3] == 255);
    // 10-bit biplanar output + rotation + mirror.
    std::vector<uint8_t> y10(64 * 2 * 48), uv10(64 * 2 * 48);
    desc.quarterTurns = 2; desc.mirrorX = false;
    assert(k70_raw10_to_nv12_10bit(&desc, y10.data(), 128, uv10.data(), 128, 64, 48, false));
    assert(k70_raw10_to_nv12_10bit(&desc, y10.data(), 128, uv10.data(), 128, 64, 48, true));
    std::printf("host demosaic: zero-fallback, black pedestal, RGGB split, NV12/BGRA/10-bit ok\n");
    return 0;
}
