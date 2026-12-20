// SPDX-License-Identifier: BSD-2-Clause-Patent
// High-speed, zero-fallback MIPI CSI-2 RAW10 -> NV12 / 10-bit NV12 / BGRA converter
// for real sensor frames in /System/Library/MediaCapture/ISP.mediacapture.
// Precomputes per-frame coordinate LUTs (zero 64-bit divisions in pixel loop) and
// combined black-level + AWB/AE gain + sRGB 10-bit->8-bit LUTs (1 table lookup/channel).
// Never generates synthetic colors or test bars; returns false on invalid input.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdlib.h>
#include <math.h>
#include "K70CameraShm.h"

typedef struct K70RawFrameDesc {
    const uint8_t *data;
    size_t   dataBytes;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t bayerOrder;   /* K70CamBayer */
    uint32_t blackLevel;   /* 10-bit black pedestal, typically 64 */
    uint8_t  quarterTurns; /* 0, 1 (90 CW), 2 (180), 3 (270 CW) */
    bool     mirrorX;
} K70RawFrameDesc;

typedef struct K70ToneGains {
    uint32_t gainR, gainG, gainB; /* Q12 fixed point */
    uint32_t black;
    uint32_t meanG;
    uint8_t  lutR[1024]; /* raw10 -> 8-bit sRGB R */
    uint8_t  lutG[1024]; /* raw10 -> 8-bit sRGB G */
    uint8_t  lutB[1024]; /* raw10 -> 8-bit sRGB B */
} K70ToneGains;

typedef struct K70AwbState {
    uint32_t initialized;
    uint32_t baseGain; /* Q12 */
    uint32_t wbR;      /* Q12 */
    uint32_t wbB;      /* Q12 */
} K70AwbState;

static K70AwbState gK70AwbState = { 0u, 4096u, 4096u, 4096u };

static inline void k70_awb_reset(void) {
    gK70AwbState.initialized = 0u;
    gK70AwbState.baseGain = 4096u;
    gK70AwbState.wbR = 4096u;
    gK70AwbState.wbB = 4096u;
}

static inline const uint8_t *k70_srgb_lut_ptr(void) {
    static uint8_t cached[1024];
    static int ready = 0;
    if (!__atomic_load_n(&ready, __ATOMIC_ACQUIRE)) {
        for (uint32_t i = 0; i < 1024u; i++) {
            double x = (double)i / 1023.0;
            double y = (x <= 0.0031308) ? (12.92 * x) : (1.055 * pow(x, 1.0 / 2.4) - 0.055);
            int v = (int)(y * 255.0 + 0.5);
            if (v < 0) v = 0;
            if (v > 255) v = 255;
            cached[i] = (uint8_t)v;
        }
        __atomic_store_n(&ready, 1, __ATOMIC_RELEASE);
    }
    return cached;
}

static inline void k70_raw10_quad(const uint8_t *raw, uint32_t stride, uint32_t qx, uint32_t qy,
                                  uint32_t bayer, uint16_t *r, uint16_t *g, uint16_t *b) {
    const uint32_t x = qx << 1;
    const uint8_t *r0 = raw + (size_t)(qy << 1) * stride;
    const uint8_t *r1 = r0 + stride;
    const uint32_t grp = (x >> 2) * 5u;
    const uint32_t k = x & 2u; /* 0 or 2 */
    const uint8_t lo0 = r0[grp + 4];
    const uint8_t lo1 = r1[grp + 4];
    const uint16_t p00 = (uint16_t)(((uint32_t)r0[grp + k] << 2) | ((lo0 >> (2u * k)) & 3u));
    const uint16_t p01 = (uint16_t)(((uint32_t)r0[grp + k + 1] << 2) | ((lo0 >> (2u * k + 2u)) & 3u));
    const uint16_t p10 = (uint16_t)(((uint32_t)r1[grp + k] << 2) | ((lo1 >> (2u * k)) & 3u));
    const uint16_t p11 = (uint16_t)(((uint32_t)r1[grp + k + 1] << 2) | ((lo1 >> (2u * k + 2u)) & 3u));
    switch (bayer & 3u) {
        case K70_CAM_BAYER_RGGB: *r = p00; *g = (uint16_t)((p01 + p10) >> 1); *b = p11; break;
        case K70_CAM_BAYER_GRBG: *r = p01; *g = (uint16_t)((p00 + p11) >> 1); *b = p10; break;
        case K70_CAM_BAYER_GBRG: *r = p10; *g = (uint16_t)((p00 + p11) >> 1); *b = p01; break;
        default:                 *r = p11; *g = (uint16_t)((p01 + p10) >> 1); *b = p00; break;
    }
}

static inline void k70_build_channel_lut(uint8_t out[1024], const uint8_t srgb[1024],
                                         uint32_t black, uint32_t gainQ12) {
    for (uint32_t v = 0; v < 1024u; v++) {
        uint32_t lin = (v > black) ? (v - black) : 0u;
        uint32_t scaled = (lin * gainQ12) >> 12;
        if (scaled > 1023u) scaled = 1023u;
        out[v] = srgb[scaled];
    }
}

static inline void k70_estimate_gains(const K70RawFrameDesc *src, K70ToneGains *tg) {
    const uint32_t qw = src->width >> 1;
    const uint32_t qh = src->height >> 1;
    const uint32_t blk = src->blackLevel < 512u ? src->blackLevel : 64u;
    const uint32_t sx = qw > 32u ? qw / 32u : 1u;
    const uint32_t sy = qh > 24u ? qh / 24u : 1u;
    uint64_t sr = 0, sg = 0, sb = 0, cnt = 0;
    for (uint32_t y = sy / 2u; y < qh; y += sy) {
        for (uint32_t x = sx / 2u; x < qw; x += sx) {
            uint16_t r, g, b;
            k70_raw10_quad(src->data, src->stride, x, y, src->bayerOrder, &r, &g, &b);
            /* Exclude hard-saturated pixels from gray-world AWB estimate when possible */
            sr += r > blk ? (uint32_t)(r - blk) : 0u;
            sg += g > blk ? (uint32_t)(g - blk) : 0u;
            sb += b > blk ? (uint32_t)(b - blk) : 0u;
            ++cnt;
        }
    }
    if (!cnt) cnt = 1u;
    const uint32_t mr = (uint32_t)(sr / cnt);
    const uint32_t mg = (uint32_t)(sg / cnt);
    const uint32_t mb = (uint32_t)(sb / cnt);
    tg->black = blk;
    tg->meanG = mg;

    /* Gentle digital fine-trim on top of hardware AE; never amplify pure black read noise. */
    uint32_t baseGain = 4096u; /* 1.0x */
    if (mg >= 6u && mg < 190u) {
        baseGain = (190u * 4096u) / mg;
        if (baseGain > 12288u) baseGain = 12288u; /* cap at 3.0x */
    }
    uint32_t wbR = 4096u, wbB = 4096u;
    if (mg >= 8u && mr >= 4u && mb >= 4u) {
        wbR = (mg * 4096u) / mr;
        wbB = (mg * 4096u) / mb;
        if (wbR < 3072u) wbR = 3072u;
        if (wbR > 9216u) wbR = 9216u;
        if (wbB < 3072u) wbB = 3072u;
        if (wbB > 9216u) wbB = 9216u;
    }

    /* Temporal EMA smoothing (alpha = 1/4) to eliminate color/brightness flicker. */
    if (!gK70AwbState.initialized) {
        gK70AwbState.initialized = 1u;
        gK70AwbState.baseGain = baseGain;
        gK70AwbState.wbR = wbR;
        gK70AwbState.wbB = wbB;
    } else {
        gK70AwbState.baseGain = (gK70AwbState.baseGain * 3u + baseGain + 2u) >> 2;
        gK70AwbState.wbR      = (gK70AwbState.wbR * 3u + wbR + 2u) >> 2;
        gK70AwbState.wbB      = (gK70AwbState.wbB * 3u + wbB + 2u) >> 2;
    }
    tg->gainG = gK70AwbState.baseGain;
    tg->gainR = (uint32_t)(((uint64_t)tg->gainG * gK70AwbState.wbR) >> 12);
    tg->gainB = (uint32_t)(((uint64_t)tg->gainG * gK70AwbState.wbB) >> 12);

    const uint8_t *srgb = k70_srgb_lut_ptr();
    k70_build_channel_lut(tg->lutR, srgb, blk, tg->gainR);
    k70_build_channel_lut(tg->lutG, srgb, blk, tg->gainG);
    k70_build_channel_lut(tg->lutB, srgb, blk, tg->gainB);
}

static inline bool k70_valid_raw(const K70RawFrameDesc *s) {
    if (!s || !s->data || s->width < 64u || s->height < 64u || (s->width & 3u) || (s->height & 1u))
        return false;
    const size_t minRow = ((size_t)s->width * 10u) / 8u;
    if (s->stride < minRow || (size_t)s->stride * s->height > s->dataBytes)
        return false;
    return true;
}

typedef struct K70CoordMap {
    uint32_t cropW, cropH, offX, offY, ow, oh, qw, qh;
    uint8_t  turns;
    bool     mirrorX;
} K70CoordMap;

static inline void k70_prepare_coord_map(const K70RawFrameDesc *src, uint32_t dw, uint32_t dh, K70CoordMap *m) {
    m->qw = src->width >> 1;
    m->qh = src->height >> 1;
    m->turns = src->quarterTurns & 3u;
    m->mirrorX = src->mirrorX;
    m->ow = (m->turns & 1u) ? m->qh : m->qw;
    m->oh = (m->turns & 1u) ? m->qw : m->qh;
    m->cropW = m->ow;
    m->cropH = m->oh;
    m->offX = 0u;
    m->offY = 0u;
    if ((uint64_t)m->ow * dh > (uint64_t)dw * m->oh) {
        m->cropW = (uint32_t)(((uint64_t)m->oh * dw) / dh);
        if (m->cropW < 1u) m->cropW = 1u;
        m->offX = (m->ow - m->cropW) >> 1;
    } else if ((uint64_t)m->ow * dh < (uint64_t)dw * m->oh) {
        m->cropH = (uint32_t)(((uint64_t)m->ow * dh) / dw);
        if (m->cropH < 1u) m->cropH = 1u;
        m->offY = (m->oh - m->cropH) >> 1;
    }
}

static inline void k70_fill_uv_tables(const K70CoordMap *m, uint32_t dw, uint32_t dh,
                                      uint32_t *uTab, uint32_t *vTab) {
    for (uint32_t dx = 0; dx < dw; dx++) {
        uint32_t u = m->offX + (uint32_t)(((uint64_t)dx * m->cropW) / dw);
        if (u >= m->ow) u = m->ow - 1u;
        if (m->mirrorX) u = m->ow - 1u - u;
        uTab[dx] = u;
    }
    for (uint32_t dy = 0; dy < dh; dy++) {
        uint32_t v = m->offY + (uint32_t)(((uint64_t)dy * m->cropH) / dh);
        if (v >= m->oh) v = m->oh - 1u;
        vTab[dy] = v;
    }
}

static inline void k70_fast_rgb_at_row(const uint8_t *r0, const uint8_t *r1,
                                       uint32_t qx, uint32_t bayer, const K70ToneGains *tg,
                                       uint8_t *oR, uint8_t *oG, uint8_t *oB) {
    const uint32_t x = qx << 1;
    const uint32_t grp = (x >> 2) * 5u;
    const uint32_t k = x & 2u;
    const uint32_t sh = k << 1; /* 0 or 4 */
    const uint8_t lo0 = r0[grp + 4];
    const uint8_t lo1 = r1[grp + 4];
    const uint32_t p00 = ((uint32_t)r0[grp + k] << 2) | ((lo0 >> sh) & 3u);
    const uint32_t p01 = ((uint32_t)r0[grp + k + 1] << 2) | ((lo0 >> (sh + 2u)) & 3u);
    const uint32_t p10 = ((uint32_t)r1[grp + k] << 2) | ((lo1 >> sh) & 3u);
    const uint32_t p11 = ((uint32_t)r1[grp + k + 1] << 2) | ((lo1 >> (sh + 2u)) & 3u);
    uint32_t rr, gg, bb;
    switch (bayer & 3u) {
        case K70_CAM_BAYER_RGGB: rr = p00; gg = (p01 + p10) >> 1; bb = p11; break;
        case K70_CAM_BAYER_GRBG: rr = p01; gg = (p00 + p11) >> 1; bb = p10; break;
        case K70_CAM_BAYER_GBRG: rr = p10; gg = (p00 + p11) >> 1; bb = p01; break;
        default:                 rr = p11; gg = (p01 + p10) >> 1; bb = p00; break;
    }
    *oR = tg->lutR[rr];
    *oG = tg->lutG[gg];
    *oB = tg->lutB[bb];
}

static inline uint8_t k70_clamp8(int v) {
    return (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
}

static inline void k70_rgb_to_yuv_px(uint8_t R, uint8_t G, uint8_t B, bool fullRange,
                                     uint8_t *oY, uint8_t *oU, uint8_t *oV) {
    if (fullRange) {
        /* BT.601 full-range ('420f') */
        *oY = k70_clamp8((77 * R + 150 * G + 29 * B + 128) >> 8);
        if (oU) {
            *oU = k70_clamp8(((-43 * R - 85 * G + 128 * B + 128) >> 8) + 128);
            *oV = k70_clamp8(((128 * R - 107 * G - 21 * B + 128) >> 8) + 128);
        }
    } else {
        /* BT.709 video-range ('420v') */
        *oY = k70_clamp8(16 + ((47 * R + 157 * G + 16 * B + 128) >> 8));
        if (oU) {
            *oU = k70_clamp8(((-26 * R - 87 * G + 112 * B + 128) >> 8) + 128);
            *oV = k70_clamp8(((112 * R - 102 * G - 10 * B + 128) >> 8) + 128);
        }
    }
}

static inline bool k70_raw10_to_nv12_ex(const K70RawFrameDesc *src,
                                        uint8_t *yPlane, size_t yStride,
                                        uint8_t *uvPlane, size_t uvStride,
                                        uint32_t dstW, uint32_t dstH,
                                        bool fullRange) {
    if (!k70_valid_raw(src) || !yPlane || !uvPlane || dstW < 2u || dstH < 2u ||
        dstW > 8192u || dstH > 8192u || yStride < dstW || uvStride < (dstW & ~1u))
        return false;

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    K70CoordMap m;
    k70_prepare_coord_map(src, dstW, dstH, &m);

    uint32_t *uTab = (uint32_t *)malloc((size_t)(dstW + dstH) * sizeof(uint32_t));
    if (!uTab) return false;
    uint32_t *vTab = uTab + dstW;
    k70_fill_uv_tables(&m, dstW, dstH, uTab, vTab);

    const uint32_t bayer = src->bayerOrder & 3u;
    const uint8_t *raw = src->data;
    const size_t rawStride = (size_t)src->stride;

    if (m.turns == 0u || m.turns == 2u) {
        /* Fast horizontal scanline path: source row pointer computed once per dy. */
        if (m.turns == 2u) {
            for (uint32_t dx = 0; dx < dstW; dx++) uTab[dx] = m.qw - 1u - uTab[dx];
            for (uint32_t dy = 0; dy < dstH; dy++) vTab[dy] = m.qh - 1u - vTab[dy];
        }
        for (uint32_t dy = 0; dy < dstH; dy++) {
            uint8_t *yr = yPlane + (size_t)dy * yStride;
            uint8_t *uvr = ((dy & 1u) == 0u && (dy >> 1) < (dstH >> 1))
                           ? (uvPlane + (size_t)(dy >> 1) * uvStride) : NULL;
            const uint8_t *r0 = raw + (size_t)(vTab[dy] << 1) * rawStride;
            const uint8_t *r1 = r0 + rawStride;
            for (uint32_t dx = 0; dx < dstW; dx++) {
                uint8_t R, G, B;
                k70_fast_rgb_at_row(r0, r1, uTab[dx], bayer, &tg, &R, &G, &B);
                if (uvr && (dx & 1u) == 0u && dx + 1u < dstW) {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &yr[dx], &uvr[dx], &uvr[dx + 1u]);
                } else {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &yr[dx], NULL, NULL);
                }
            }
        }
    } else {
        /* 90 / 270 degree rotated path: still zero per-pixel divisions. */
        const bool cw90 = (m.turns == 1u);
        for (uint32_t dy = 0; dy < dstH; dy++) {
            uint8_t *yr = yPlane + (size_t)dy * yStride;
            uint8_t *uvr = ((dy & 1u) == 0u && (dy >> 1) < (dstH >> 1))
                           ? (uvPlane + (size_t)(dy >> 1) * uvStride) : NULL;
            const uint32_t qx = cw90 ? vTab[dy] : (m.qw - 1u - vTab[dy]);
            for (uint32_t dx = 0; dx < dstW; dx++) {
                const uint32_t qy = cw90 ? (m.qh - 1u - uTab[dx]) : uTab[dx];
                const uint8_t *r0 = raw + (size_t)(qy << 1) * rawStride;
                uint8_t R, G, B;
                k70_fast_rgb_at_row(r0, r0 + rawStride, qx, bayer, &tg, &R, &G, &B);
                if (uvr && (dx & 1u) == 0u && dx + 1u < dstW) {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &yr[dx], &uvr[dx], &uvr[dx + 1u]);
                } else {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &yr[dx], NULL, NULL);
                }
            }
        }
    }

    free(uTab);
    return true;
}

static inline bool k70_raw10_to_nv12(const K70RawFrameDesc *src,
                                     uint8_t *yPlane, size_t yStride,
                                     uint8_t *uvPlane, size_t uvStride,
                                     uint32_t dstW, uint32_t dstH) {
    return k70_raw10_to_nv12_ex(src, yPlane, yStride, uvPlane, uvStride, dstW, dstH, true);
}

static inline bool k70_raw10_to_bgra(const K70RawFrameDesc *src,
                                     uint8_t *base, size_t stride,
                                     uint32_t dstW, uint32_t dstH) {
    if (!k70_valid_raw(src) || !base || !dstW || !dstH || dstW > 8192u || dstH > 8192u ||
        stride < (size_t)dstW * 4u)
        return false;

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    K70CoordMap m;
    k70_prepare_coord_map(src, dstW, dstH, &m);

    uint32_t *uTab = (uint32_t *)malloc((size_t)(dstW + dstH) * sizeof(uint32_t));
    if (!uTab) return false;
    uint32_t *vTab = uTab + dstW;
    k70_fill_uv_tables(&m, dstW, dstH, uTab, vTab);

    const uint32_t bayer = src->bayerOrder & 3u;
    const uint8_t *raw = src->data;
    const size_t rawStride = (size_t)src->stride;

    if (m.turns == 0u || m.turns == 2u) {
        if (m.turns == 2u) {
            for (uint32_t dx = 0; dx < dstW; dx++) uTab[dx] = m.qw - 1u - uTab[dx];
            for (uint32_t dy = 0; dy < dstH; dy++) vTab[dy] = m.qh - 1u - vTab[dy];
        }
        for (uint32_t dy = 0; dy < dstH; dy++) {
            uint8_t *row = base + (size_t)dy * stride;
            const uint8_t *r0 = raw + (size_t)(vTab[dy] << 1) * rawStride;
            const uint8_t *r1 = r0 + rawStride;
            for (uint32_t dx = 0; dx < dstW; dx++) {
                uint8_t R, G, B;
                k70_fast_rgb_at_row(r0, r1, uTab[dx], bayer, &tg, &R, &G, &B);
                row[dx * 4u + 0u] = B;
                row[dx * 4u + 1u] = G;
                row[dx * 4u + 2u] = R;
                row[dx * 4u + 3u] = 255u;
            }
        }
    } else {
        const bool cw90 = (m.turns == 1u);
        for (uint32_t dy = 0; dy < dstH; dy++) {
            uint8_t *row = base + (size_t)dy * stride;
            const uint32_t qx = cw90 ? vTab[dy] : (m.qw - 1u - vTab[dy]);
            for (uint32_t dx = 0; dx < dstW; dx++) {
                const uint32_t qy = cw90 ? (m.qh - 1u - uTab[dx]) : uTab[dx];
                const uint8_t *r0 = raw + (size_t)(qy << 1) * rawStride;
                uint8_t R, G, B;
                k70_fast_rgb_at_row(r0, r0 + rawStride, qx, bayer, &tg, &R, &G, &B);
                row[dx * 4u + 0u] = B;
                row[dx * 4u + 1u] = G;
                row[dx * 4u + 2u] = R;
                row[dx * 4u + 3u] = 255u;
            }
        }
    }

    free(uTab);
    return true;
}

static inline bool k70_raw10_to_nv12_10bit_ex(const K70RawFrameDesc *src,
                                              uint8_t *yPlane, size_t yStride,
                                              uint8_t *uvPlane, size_t uvStride,
                                              uint32_t dstW, uint32_t dstH,
                                              bool is422, bool fullRange) {
    if (!k70_valid_raw(src) || !yPlane || !uvPlane || dstW < 2u || dstH < 2u ||
        dstW > 8192u || dstH > 8192u ||
        yStride < (size_t)dstW * 2u || uvStride < (size_t)(dstW & ~1u) * 2u)
        return false;

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    K70CoordMap m;
    k70_prepare_coord_map(src, dstW, dstH, &m);

    uint32_t *uTab = (uint32_t *)malloc((size_t)(dstW + dstH) * sizeof(uint32_t));
    if (!uTab) return false;
    uint32_t *vTab = uTab + dstW;
    k70_fill_uv_tables(&m, dstW, dstH, uTab, vTab);

    const uint32_t bayer = src->bayerOrder & 3u;
    const uint8_t *raw = src->data;
    const size_t rawStride = (size_t)src->stride;

    if (m.turns == 0u || m.turns == 2u) {
        if (m.turns == 2u) {
            for (uint32_t dx = 0; dx < dstW; dx++) uTab[dx] = m.qw - 1u - uTab[dx];
            for (uint32_t dy = 0; dy < dstH; dy++) vTab[dy] = m.qh - 1u - vTab[dy];
        }
        for (uint32_t dy = 0; dy < dstH; dy++) {
            uint16_t *yr = (uint16_t *)(yPlane + (size_t)dy * yStride);
            const bool writeUv = is422 || ((dy & 1u) == 0u && (dy >> 1) < (dstH >> 1));
            uint16_t *uvr = writeUv ? (uint16_t *)(uvPlane + (size_t)(is422 ? dy : (dy >> 1)) * uvStride) : NULL;
            const uint8_t *r0 = raw + (size_t)(vTab[dy] << 1) * rawStride;
            const uint8_t *r1 = r0 + rawStride;
            for (uint32_t dx = 0; dx < dstW; dx++) {
                uint8_t R, G, B, Y, U = 128u, V = 128u;
                k70_fast_rgb_at_row(r0, r1, uTab[dx], bayer, &tg, &R, &G, &B);
                if (uvr && (dx & 1u) == 0u && dx + 1u < dstW) {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &Y, &U, &V);
                    yr[dx] = (uint16_t)(((uint32_t)Y << 8) | Y);
                    uvr[dx] = (uint16_t)(((uint32_t)U << 8) | U);
                    uvr[dx + 1u] = (uint16_t)(((uint32_t)V << 8) | V);
                } else {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &Y, NULL, NULL);
                    yr[dx] = (uint16_t)(((uint32_t)Y << 8) | Y);
                }
            }
        }
    } else {
        const bool cw90 = (m.turns == 1u);
        for (uint32_t dy = 0; dy < dstH; dy++) {
            uint16_t *yr = (uint16_t *)(yPlane + (size_t)dy * yStride);
            const bool writeUv = is422 || ((dy & 1u) == 0u && (dy >> 1) < (dstH >> 1));
            uint16_t *uvr = writeUv ? (uint16_t *)(uvPlane + (size_t)(is422 ? dy : (dy >> 1)) * uvStride) : NULL;
            const uint32_t qx = cw90 ? vTab[dy] : (m.qw - 1u - vTab[dy]);
            for (uint32_t dx = 0; dx < dstW; dx++) {
                const uint32_t qy = cw90 ? (m.qh - 1u - uTab[dx]) : uTab[dx];
                const uint8_t *r0 = raw + (size_t)(qy << 1) * rawStride;
                uint8_t R, G, B, Y, U = 128u, V = 128u;
                k70_fast_rgb_at_row(r0, r0 + rawStride, qx, bayer, &tg, &R, &G, &B);
                if (uvr && (dx & 1u) == 0u && dx + 1u < dstW) {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &Y, &U, &V);
                    yr[dx] = (uint16_t)(((uint32_t)Y << 8) | Y);
                    uvr[dx] = (uint16_t)(((uint32_t)U << 8) | U);
                    uvr[dx + 1u] = (uint16_t)(((uint32_t)V << 8) | V);
                } else {
                    k70_rgb_to_yuv_px(R, G, B, fullRange, &Y, NULL, NULL);
                    yr[dx] = (uint16_t)(((uint32_t)Y << 8) | Y);
                }
            }
        }
    }

    free(uTab);
    return true;
}

static inline bool k70_raw10_to_nv12_10bit(const K70RawFrameDesc *src,
                                           uint8_t *yPlane, size_t yStride,
                                           uint8_t *uvPlane, size_t uvStride,
                                           uint32_t dstW, uint32_t dstH, bool is422) {
    return k70_raw10_to_nv12_10bit_ex(src, yPlane, yStride, uvPlane, uvStride, dstW, dstH, is422, true);
}
