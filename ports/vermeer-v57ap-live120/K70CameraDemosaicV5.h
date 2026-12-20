// SPDX-License-Identifier: BSD-2-Clause-Patent
// High-speed ARM64 NEON full-resolution demosaic + optical barrel LDC undistortion +
// real digital zoom MIPI CSI-2 RAW10 -> NV12 / 10-bit NV12 / BGRA converter.
//
// Key improvements over DemosaicV4:
// - 2-stage architecture with persistent intermediate full-res Y + half-res UV buffer
//   (freed on stream stop via k70_demosaic_v5_release_cache()):
//     Stage 1: ARM64 NEON full-res 3-line bilinear Bayer demosaic + sRGB/AWB LUT +
//              NEON RGB->Y/UV over ONLY the active ROI rows [minSy..maxSy], 6-way parallel.
//     Stage 2: Cached 65x49 Q16 fixed-point warp grid combining physical radial barrel
//              undistortion (LDC, zero black borders) + digital zoom (zoomFactor >= 1.0),
//              with bilinear Y sampling into L1 stack buffers and pure sequential write-only
//              memcpy() to IOSurface (zero Write-Combining read-backs!).
// - Never generates synthetic colors or test bars; returns false on invalid input.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#if defined(__ARM_NEON) || defined(__ARM_NEON__)
#include <arm_neon.h>
#define K70_DEMOSAIC_HAS_NEON 1
#else
#define K70_DEMOSAIC_HAS_NEON 0
#endif
#if defined(__APPLE__) && !defined(K70_DEMOSAIC_SINGLE_THREAD)
#include <dispatch/dispatch.h>
#define K70_DEMOSAIC_HAS_GCD 1
#else
#define K70_DEMOSAIC_HAS_GCD 0
#endif
#include "K70CameraShm.h"

#define K70_WARP_GX 64u
#define K70_WARP_GY 48u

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
    float    zoomFactor;   /* >= 1.0f (<= 1.0f treated as 1.0f) */
    float    ldcK1;        /* radial barrel coeff (< 0 undistorts barrel, 0 = off) */
    float    ldcK2;        /* radial k2 coeff */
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

/* Reusable intermediate full-res Y + half-res UV buffer (freed on k70_demosaic_v5_release_cache). */
typedef struct K70MidYuvCache {
    uint8_t *buf;
    size_t   capBytes;
    uint32_t w, h;
} K70MidYuvCache;

static K70MidYuvCache gK70MidYuv = { NULL, 0, 0, 0 };

static inline void k70_demosaic_v5_release_cache(void) {
    if (gK70MidYuv.buf) {
        free(gK70MidYuv.buf);
        gK70MidYuv.buf = NULL;
    }
    gK70MidYuv.capBytes = 0;
    gK70MidYuv.w = 0;
    gK70MidYuv.h = 0;
}

static inline bool k70_mid_yuv_ensure(uint32_t srcW, uint32_t srcH,
                                      uint8_t **outY, uint8_t **outUV) {
    const size_t yBytes = (size_t)srcW * (size_t)srcH;
    const size_t uvW = (size_t)(srcW >> 1) * 2u;
    const size_t uvH = (size_t)(srcH >> 1);
    const size_t uvBytes = uvW * uvH;
    const size_t yAligned = (yBytes + 63u) & ~(size_t)63u;
    const size_t need = yAligned + uvBytes + 64u;
    if (!gK70MidYuv.buf || gK70MidYuv.capBytes < need) {
        void *nb = NULL;
        if (posix_memalign(&nb, 64u, need) != 0 || !nb) return false;
        free(gK70MidYuv.buf);
        gK70MidYuv.buf = (uint8_t *)nb;
        gK70MidYuv.capBytes = need;
    }
    gK70MidYuv.w = srcW;
    gK70MidYuv.h = srcH;
    *outY = gK70MidYuv.buf;
    *outUV = gK70MidYuv.buf + yAligned;
    return true;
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
    const uint32_t k = x & 2u;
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
    uint64_t usr = 0, usg = 0, usb = 0, ucnt = 0;
    for (uint32_t y = sy / 2u; y < qh; y += sy) {
        for (uint32_t x = sx / 2u; x < qw; x += sx) {
            uint16_t r, g, b;
            k70_raw10_quad(src->data, src->stride, x, y, src->bayerOrder, &r, &g, &b);
            uint32_t lr = r > blk ? (uint32_t)(r - blk) : 0u;
            uint32_t lg = g > blk ? (uint32_t)(g - blk) : 0u;
            uint32_t lb = b > blk ? (uint32_t)(b - blk) : 0u;
            sr += lr; sg += lg; sb += lb; ++cnt;
            if (r < 990u && g < 990u && b < 990u) {
                usr += lr; usg += lg; usb += lb; ++ucnt;
            }
        }
    }
    if (!cnt) cnt = 1u;
    const uint32_t mgAll = (uint32_t)(sg / cnt);
    const uint32_t mr = (uint32_t)(ucnt >= 16u ? (usr / ucnt) : (sr / cnt));
    const uint32_t mg = (uint32_t)(ucnt >= 16u ? (usg / ucnt) : mgAll);
    const uint32_t mb = (uint32_t)(ucnt >= 16u ? (usb / ucnt) : (sb / cnt));
    tg->black = blk;
    tg->meanG = mgAll;

    uint32_t baseGain = 4096u;
    if (mgAll >= 6u && mgAll < 190u) {
        baseGain = (190u * 4096u) / mgAll;
        if (baseGain > 12288u) baseGain = 12288u;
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
    if (!s || !s->data || s->width < 64u || s->height < 64u || s->width > 8192u ||
        s->height > 8192u || (s->width & 3u) || (s->height & 1u))
        return false;
    const size_t minRow = ((size_t)s->width * 10u) / 8u;
    if (s->stride < minRow || (size_t)s->stride * s->height > s->dataBytes)
        return false;
    return true;
}

static inline uint8_t k70_clamp8(int v) {
    return (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
}

/* Fast MIPI CSI-2 RAW10 row unpacker (4 pixels per 5 bytes) -> uint16_t[width] in L1 cache. */
static inline void k70_unpack_raw10_row_v5(const uint8_t *srcRow, uint32_t width, uint16_t *dst) {
    const uint8_t *p = srcRow;
    uint16_t *o = dst;
    uint32_t g = width >> 2;
#if K70_DEMOSAIC_HAS_NEON
    while (g >= 4u) {
        /* 20 bytes -> 16 pixels */
        const uint8_t lo0 = p[4], lo1 = p[9], lo2 = p[14], lo3 = p[19];
        uint8x16_t hi;
        {
            uint8_t tmp[16] = {
                p[0], p[1], p[2], p[3],
                p[5], p[6], p[7], p[8],
                p[10], p[11], p[12], p[13],
                p[15], p[16], p[17], p[18]
            };
            hi = vld1q_u8(tmp);
        }
        uint8x16_t lo;
        {
            uint8_t ltmp[16] = {
                (uint8_t)(lo0 & 3u), (uint8_t)((lo0 >> 2) & 3u), (uint8_t)((lo0 >> 4) & 3u), (uint8_t)((lo0 >> 6) & 3u),
                (uint8_t)(lo1 & 3u), (uint8_t)((lo1 >> 2) & 3u), (uint8_t)((lo1 >> 4) & 3u), (uint8_t)((lo1 >> 6) & 3u),
                (uint8_t)(lo2 & 3u), (uint8_t)((lo2 >> 2) & 3u), (uint8_t)((lo2 >> 4) & 3u), (uint8_t)((lo2 >> 6) & 3u),
                (uint8_t)(lo3 & 3u), (uint8_t)((lo3 >> 2) & 3u), (uint8_t)((lo3 >> 4) & 3u), (uint8_t)((lo3 >> 6) & 3u),
            };
            lo = vld1q_u8(ltmp);
        }
        uint16x8_t w0 = vorrq_u16(vshll_n_u8(vget_low_u8(hi), 2), vmovl_u8(vget_low_u8(lo)));
        uint16x8_t w1 = vorrq_u16(vshll_n_u8(vget_high_u8(hi), 2), vmovl_u8(vget_high_u8(lo)));
        vst1q_u16(o, w0);
        vst1q_u16(o + 8, w1);
        p += 20;
        o += 16;
        g -= 4u;
    }
#endif
    while (g--) {
        const uint32_t lo = p[4];
        o[0] = (uint16_t)(((uint32_t)p[0] << 2) | (lo & 3u));
        o[1] = (uint16_t)(((uint32_t)p[1] << 2) | ((lo >> 2) & 3u));
        o[2] = (uint16_t)(((uint32_t)p[2] << 2) | ((lo >> 4) & 3u));
        o[3] = (uint16_t)(((uint32_t)p[3] << 2) | ((lo >> 6) & 3u));
        p += 5;
        o += 4;
    }
}

/* Scalar single-pixel helper for border pixels and scalar reference fallback. */
static inline void k70_demosaic_px_scalar(
    const uint16_t *prev, const uint16_t *cur, const uint16_t *next,
    uint32_t x, uint32_t width, bool isRedRow, uint32_t rCol,
    const K70ToneGains *tg, uint8_t *outR, uint8_t *outG, uint8_t *outB)
{
    const uint32_t xl = (x > 0u) ? (x - 1u) : 1u;
    const uint32_t xr = (x + 1u < width) ? (x + 1u) : (width - 2u);
    const bool isRCol = ((x & 1u) == rCol);
    uint32_t rr, gg, bb;
    if (isRedRow) {
        if (isRCol) {
            rr = cur[x];
            gg = ((uint32_t)cur[xl] + cur[xr] + prev[x] + next[x] + 2u) >> 2;
            bb = ((uint32_t)prev[xl] + prev[xr] + next[xl] + next[xr] + 2u) >> 2;
        } else {
            gg = cur[x];
            rr = ((uint32_t)cur[xl] + cur[xr] + 1u) >> 1;
            bb = ((uint32_t)prev[x] + next[x] + 1u) >> 1;
        }
    } else {
        if (isRCol) {
            gg = cur[x];
            rr = ((uint32_t)prev[x] + next[x] + 1u) >> 1;
            bb = ((uint32_t)cur[xl] + cur[xr] + 1u) >> 1;
        } else {
            bb = cur[x];
            gg = ((uint32_t)cur[xl] + cur[xr] + prev[x] + next[x] + 2u) >> 2;
            rr = ((uint32_t)prev[xl] + prev[xr] + next[xl] + next[xr] + 2u) >> 2;
        }
    }
    *outR = tg->lutR[rr];
    *outG = tg->lutG[gg];
    *outB = tg->lutB[bb];
}

static inline void k70_rgb_pair_to_yuv_scalar(
    uint8_t r0, uint8_t g0, uint8_t b0,
    uint8_t r1, uint8_t g1, uint8_t b1,
    bool fullRange, bool wantChroma,
    uint8_t *dstY, uint8_t *dstUV)
{
    if (fullRange) {
        dstY[0] = k70_clamp8((77 * (int)r0 + 150 * (int)g0 + 29 * (int)b0 + 128) >> 8);
        dstY[1] = k70_clamp8((77 * (int)r1 + 150 * (int)g1 + 29 * (int)b1 + 128) >> 8);
        if (wantChroma) {
            const int rm = ((int)r0 + (int)r1 + 1) >> 1;
            const int gm = ((int)g0 + (int)g1 + 1) >> 1;
            const int bm = ((int)b0 + (int)b1 + 1) >> 1;
            dstUV[0] = k70_clamp8(((-43 * rm - 85 * gm + 128 * bm + 128) >> 8) + 128);
            dstUV[1] = k70_clamp8(((128 * rm - 107 * gm - 21 * bm + 128) >> 8) + 128);
        }
    } else {
        dstY[0] = k70_clamp8(16 + ((47 * (int)r0 + 157 * (int)g0 + 16 * (int)b0 + 128) >> 8));
        dstY[1] = k70_clamp8(16 + ((47 * (int)r1 + 157 * (int)g1 + 16 * (int)b1 + 128) >> 8));
        if (wantChroma) {
            const int rm = ((int)r0 + (int)r1 + 1) >> 1;
            const int gm = ((int)g0 + (int)g1 + 1) >> 1;
            const int bm = ((int)b0 + (int)b1 + 1) >> 1;
            dstUV[0] = k70_clamp8(((-26 * rm - 87 * gm + 112 * bm + 128) >> 8) + 128);
            dstUV[1] = k70_clamp8(((112 * rm - 102 * gm - 10 * bm + 128) >> 8) + 128);
        }
    }
}

#if K70_DEMOSAIC_HAS_NEON
static inline uint16x8_t k70_avg4_u16(uint16x8_t a, uint16x8_t b, uint16x8_t c, uint16x8_t d) {
    uint16x8_t s0 = vaddq_u16(a, b);
    uint16x8_t s1 = vaddq_u16(c, d);
    return vshrq_n_u16(vaddq_u16(vaddq_u16(s0, s1), vdupq_n_u16(2)), 2);
}

static inline void k70_neon_emit_16_yuv(
    uint16x8_t r0v, uint16x8_t g0v, uint16x8_t b0v,
    uint16x8_t r1v, uint16x8_t g1v, uint16x8_t b1v,
    const uint8_t *lR, const uint8_t *lG, const uint8_t *lB,
    bool fullRange, bool wantChroma,
    uint8_t *dstY, uint8_t *dstUV)
{
    uint16_t rr0[8], gg0[8], bb0[8], rr1[8], gg1[8], bb1[8];
    vst1q_u16(rr0, r0v); vst1q_u16(gg0, g0v); vst1q_u16(bb0, b0v);
    vst1q_u16(rr1, r1v); vst1q_u16(gg1, g1v); vst1q_u16(bb1, b1v);

    uint8_t r0b[8], g0b[8], b0b[8], r1b[8], g1b[8], b1b[8];
    for (int i = 0; i < 8; i++) {
        r0b[i] = lR[rr0[i]]; g0b[i] = lG[gg0[i]]; b0b[i] = lB[bb0[i]];
        r1b[i] = lR[rr1[i]]; g1b[i] = lG[gg1[i]]; b1b[i] = lB[bb1[i]];
    }
    uint8x8_t vr0 = vld1_u8(r0b), vg0 = vld1_u8(g0b), vb0 = vld1_u8(b0b);
    uint8x8_t vr1 = vld1_u8(r1b), vg1 = vld1_u8(g1b), vb1 = vld1_u8(b1b);

    uint8x8_t vy0, vy1;
    if (fullRange) {
        const uint8x8_t cR = vdup_n_u8(77), cG = vdup_n_u8(150), cB = vdup_n_u8(29);
        vy0 = vrshrn_n_u16(vmlal_u8(vmlal_u8(vmull_u8(vr0, cR), vg0, cG), vb0, cB), 8);
        vy1 = vrshrn_n_u16(vmlal_u8(vmlal_u8(vmull_u8(vr1, cR), vg1, cG), vb1, cB), 8);
    } else {
        const uint8x8_t cR = vdup_n_u8(47), cG = vdup_n_u8(157), cB = vdup_n_u8(16), c16 = vdup_n_u8(16);
        vy0 = vadd_u8(c16, vrshrn_n_u16(vmlal_u8(vmlal_u8(vmull_u8(vr0, cR), vg0, cG), vb0, cB), 8));
        vy1 = vadd_u8(c16, vrshrn_n_u16(vmlal_u8(vmlal_u8(vmull_u8(vr1, cR), vg1, cG), vb1, cB), 8));
    }
    uint8x8x2_t yPair = { { vy0, vy1 } };
    vst2_u8(dstY, yPair);

    if (wantChroma) {
        int16x8_t rm = vreinterpretq_s16_u16(vmovl_u8(vrhadd_u8(vr0, vr1)));
        int16x8_t gm = vreinterpretq_s16_u16(vmovl_u8(vrhadd_u8(vg0, vg1)));
        int16x8_t bm = vreinterpretq_s16_u16(vmovl_u8(vrhadd_u8(vb0, vb1)));
        int16x8_t uAcc, vAcc;
        if (fullRange) {
            uAcc = vmlsq_n_s16(vmlsq_n_s16(vshlq_n_s16(bm, 7), rm, 43), gm, 85);
            vAcc = vmlsq_n_s16(vmlsq_n_s16(vshlq_n_s16(rm, 7), gm, 107), bm, 21);
        } else {
            uAcc = vmlsq_n_s16(vmlsq_n_s16(vmulq_n_s16(bm, 112), rm, 26), gm, 87);
            vAcc = vmlsq_n_s16(vmlsq_n_s16(vmulq_n_s16(rm, 112), gm, 102), bm, 10);
        }
        uint8x8_t vu = vqmovun_s16(vaddq_s16(vrshrq_n_s16(uAcc, 8), vdupq_n_s16(128)));
        uint8x8_t vv = vqmovun_s16(vaddq_s16(vrshrq_n_s16(vAcc, 8), vdupq_n_s16(128)));
        uint8x8x2_t uvPair = { { vu, vv } };
        vst2_u8(dstUV, uvPair);
    }
}
#endif

/* Stage 1: Full-resolution bilinear Bayer demosaic of one row `sy` into `dstY[width]`
 * and optional half-width interleaved `dstUV[width]` (when wantChroma==true, i.e. sy even). */
static inline void k70_demosaic_row_fullres_yuv_v5(
    const uint16_t *prev, const uint16_t *cur, const uint16_t *next,
    uint32_t width, uint32_t sy, uint32_t bayer,
    const K70ToneGains *tg, bool fullRange, bool wantChroma,
    uint8_t *dstY, uint8_t *dstUV)
{
    const uint32_t rRow = (bayer >> 1) & 1u;
    const uint32_t rCol = bayer & 1u;
    const bool isRedRow = ((sy & 1u) == rRow);

    /* Left border pair (x = 0, 1) */
    {
        uint8_t r0, g0, b0, r1, g1, b1;
        k70_demosaic_px_scalar(prev, cur, next, 0u, width, isRedRow, rCol, tg, &r0, &g0, &b0);
        k70_demosaic_px_scalar(prev, cur, next, 1u, width, isRedRow, rCol, tg, &r1, &g1, &b1);
        k70_rgb_pair_to_yuv_scalar(r0, g0, b0, r1, g1, b1, fullRange, wantChroma, dstY, dstUV);
    }

    uint32_t x = 2u;
#if K70_DEMOSAIC_HAS_NEON
    const uint8_t *lR = tg->lutR;
    const uint8_t *lG = tg->lutG;
    const uint8_t *lB = tg->lutB;
    if (isRedRow) {
        if (rCol == 0u) {
            /* Even = R, Odd = Gr */
            for (; x + 16u <= width - 2u; x += 16u) {
                uint16x8x2_t c  = vld2q_u16(cur + x);
                uint16x8x2_t cL = vld2q_u16(cur + x - 2u);
                uint16x8x2_t cR = vld2q_u16(cur + x + 2u);
                uint16x8x2_t p  = vld2q_u16(prev + x);
                uint16x8x2_t pL = vld2q_u16(prev + x - 2u);
                uint16x8x2_t n  = vld2q_u16(next + x);
                uint16x8x2_t nL = vld2q_u16(next + x - 2u);

                uint16x8_t r0v = c.val[0];
                uint16x8_t g0v = k70_avg4_u16(cL.val[1], c.val[1], p.val[0], n.val[0]);
                uint16x8_t b0v = k70_avg4_u16(pL.val[1], p.val[1], nL.val[1], n.val[1]);
                uint16x8_t r1v = vrhaddq_u16(c.val[0], cR.val[0]);
                uint16x8_t g1v = c.val[1];
                uint16x8_t b1v = vrhaddq_u16(p.val[1], n.val[1]);
                k70_neon_emit_16_yuv(r0v, g0v, b0v, r1v, g1v, b1v, lR, lG, lB,
                                     fullRange, wantChroma, dstY + x, dstUV ? (dstUV + x) : NULL);
            }
        } else {
            /* Even = Gr, Odd = R */
            for (; x + 16u <= width - 2u; x += 16u) {
                uint16x8x2_t c  = vld2q_u16(cur + x);
                uint16x8x2_t cL = vld2q_u16(cur + x - 2u);
                uint16x8x2_t cR = vld2q_u16(cur + x + 2u);
                uint16x8x2_t p  = vld2q_u16(prev + x);
                uint16x8x2_t pR = vld2q_u16(prev + x + 2u);
                uint16x8x2_t n  = vld2q_u16(next + x);
                uint16x8x2_t nR = vld2q_u16(next + x + 2u);

                uint16x8_t r0v = vrhaddq_u16(cL.val[1], c.val[1]);
                uint16x8_t g0v = c.val[0];
                uint16x8_t b0v = vrhaddq_u16(p.val[0], n.val[0]);
                uint16x8_t r1v = c.val[1];
                uint16x8_t g1v = k70_avg4_u16(c.val[0], cR.val[0], p.val[1], n.val[1]);
                uint16x8_t b1v = k70_avg4_u16(p.val[0], pR.val[0], n.val[0], nR.val[0]);
                k70_neon_emit_16_yuv(r0v, g0v, b0v, r1v, g1v, b1v, lR, lG, lB,
                                     fullRange, wantChroma, dstY + x, dstUV ? (dstUV + x) : NULL);
            }
        }
    } else {
        if (rCol == 0u) {
            /* Even = Gb, Odd = B */
            for (; x + 16u <= width - 2u; x += 16u) {
                uint16x8x2_t c  = vld2q_u16(cur + x);
                uint16x8x2_t cL = vld2q_u16(cur + x - 2u);
                uint16x8x2_t cR = vld2q_u16(cur + x + 2u);
                uint16x8x2_t p  = vld2q_u16(prev + x);
                uint16x8x2_t pR = vld2q_u16(prev + x + 2u);
                uint16x8x2_t n  = vld2q_u16(next + x);
                uint16x8x2_t nR = vld2q_u16(next + x + 2u);

                uint16x8_t r0v = vrhaddq_u16(p.val[0], n.val[0]);
                uint16x8_t g0v = c.val[0];
                uint16x8_t b0v = vrhaddq_u16(cL.val[1], c.val[1]);
                uint16x8_t r1v = k70_avg4_u16(p.val[0], pR.val[0], n.val[0], nR.val[0]);
                uint16x8_t g1v = k70_avg4_u16(c.val[0], cR.val[0], p.val[1], n.val[1]);
                uint16x8_t b1v = c.val[1];
                k70_neon_emit_16_yuv(r0v, g0v, b0v, r1v, g1v, b1v, lR, lG, lB,
                                     fullRange, wantChroma, dstY + x, dstUV ? (dstUV + x) : NULL);
            }
        } else {
            /* Even = B, Odd = Gb */
            for (; x + 16u <= width - 2u; x += 16u) {
                uint16x8x2_t c  = vld2q_u16(cur + x);
                uint16x8x2_t cL = vld2q_u16(cur + x - 2u);
                uint16x8x2_t cR = vld2q_u16(cur + x + 2u);
                uint16x8x2_t p  = vld2q_u16(prev + x);
                uint16x8x2_t pL = vld2q_u16(prev + x - 2u);
                uint16x8x2_t n  = vld2q_u16(next + x);
                uint16x8x2_t nL = vld2q_u16(next + x - 2u);

                uint16x8_t r0v = k70_avg4_u16(pL.val[1], p.val[1], nL.val[1], n.val[1]);
                uint16x8_t g0v = k70_avg4_u16(cL.val[1], c.val[1], p.val[0], n.val[0]);
                uint16x8_t b0v = c.val[0];
                uint16x8_t r1v = vrhaddq_u16(p.val[1], n.val[1]);
                uint16x8_t g1v = c.val[1];
                uint16x8_t b1v = vrhaddq_u16(c.val[0], cR.val[0]);
                k70_neon_emit_16_yuv(r0v, g0v, b0v, r1v, g1v, b1v, lR, lG, lB,
                                     fullRange, wantChroma, dstY + x, dstUV ? (dstUV + x) : NULL);
            }
        }
    }
#endif

    /* Remaining tail pairs up to width */
    for (; x < width; x += 2u) {
        uint8_t r0, g0, b0, r1, g1, b1;
        k70_demosaic_px_scalar(prev, cur, next, x, width, isRedRow, rCol, tg, &r0, &g0, &b0);
        k70_demosaic_px_scalar(prev, cur, next, x + 1u, width, isRedRow, rCol, tg, &r1, &g1, &b1);
        k70_rgb_pair_to_yuv_scalar(r0, g0, b0, r1, g1, b1, fullRange, wantChroma,
                                   dstY + x, dstUV ? (dstUV + x) : NULL);
    }
}

/* 3-slot rolling RAW10 row window in L1 cache. */
typedef struct K70RowWindowV5 {
    uint16_t *slot[3];
    uint32_t  rowIdx[3];
} K70RowWindowV5;

static inline void k70_row_window_get3_v5(
    K70RowWindowV5 *w, const uint8_t *raw, size_t rawStride,
    uint32_t srcW, uint32_t srcH, uint32_t sy,
    const uint16_t **outPrev, const uint16_t **outCur, const uint16_t **outNext)
{
    const uint32_t want[3] = {
        (sy > 0u) ? (sy - 1u) : 1u,
        sy,
        (sy + 1u < srcH) ? (sy + 1u) : (srcH - 2u),
    };
    const uint16_t *ptrs[3] = { NULL, NULL, NULL };
    bool used[3] = { false, false, false };
    for (int k = 0; k < 3; k++) {
        for (int s = 0; s < 3; s++) {
            if (w->rowIdx[s] == want[k]) {
                ptrs[k] = w->slot[s];
                used[s] = true;
                break;
            }
        }
    }
    for (int k = 0; k < 3; k++) {
        if (ptrs[k]) continue;
        int pick = 0;
        for (int s = 0; s < 3; s++) {
            if (!used[s]) { pick = s; break; }
        }
        k70_unpack_raw10_row_v5(raw + (size_t)want[k] * rawStride, srcW, w->slot[pick]);
        w->rowIdx[pick] = want[k];
        used[pick] = true;
        ptrs[k] = w->slot[pick];
    }
    *outPrev = ptrs[0];
    *outCur  = ptrs[1];
    *outNext = ptrs[2];
}

/* Cached 65x49 Q16 fixed-point warp grid combining LDC barrel undistortion + digital zoom + rotation/mirror. */
typedef struct K70WarpGridCache {
    uint32_t srcW, srcH, dstW, dstH;
    uint8_t  turns;
    bool     mirrorX;
    int32_t  zoomQ8;
    int32_t  k1Q12;
    int32_t  k2Q12;
    uint32_t minSy;
    uint32_t maxSy; /* inclusive */
    int32_t  gxX[K70_WARP_GY + 1u][K70_WARP_GX + 1u]; /* source X in Q16 [0 .. (srcW-1)<<16] */
    int32_t  gxY[K70_WARP_GY + 1u][K70_WARP_GX + 1u]; /* source Y in Q16 [0 .. (srcH-1)<<16] */
    uint32_t cellX[K70_WARP_GX + 1u];                 /* output X boundaries [0..dstW] */
    uint32_t cellY[K70_WARP_GY + 1u];                 /* output Y boundaries [0..dstH] */
} K70WarpGridCache;

static K70WarpGridCache gK70WarpGrid = { 0 };

static inline const K70WarpGridCache *k70_get_warp_grid(
    const K70RawFrameDesc *src, uint32_t dw, uint32_t dh)
{
    const uint8_t turns = src->quarterTurns & 3u;
    const bool mirrorX = src->mirrorX;
    float z = src->zoomFactor;
    if (!(z >= 1.0f)) z = 1.0f;
    if (z > 16.0f) z = 16.0f;
    float k1 = src->ldcK1;
    float k2 = src->ldcK2;
    if (k1 < -0.45f) k1 = -0.45f;
    if (k1 >  0.25f) k1 =  0.25f;
    if (k2 < -0.20f) k2 = -0.20f;
    if (k2 >  0.20f) k2 =  0.20f;

    const int32_t zoomQ8 = (int32_t)(z * 256.0f + 0.5f);
    const int32_t k1Q12  = (int32_t)(k1 * 4096.0f + (k1 >= 0.0f ? 0.5f : -0.5f));
    const int32_t k2Q12  = (int32_t)(k2 * 4096.0f + (k2 >= 0.0f ? 0.5f : -0.5f));

    if (gK70WarpGrid.srcW == src->width && gK70WarpGrid.srcH == src->height &&
        gK70WarpGrid.dstW == dw && gK70WarpGrid.dstH == dh &&
        gK70WarpGrid.turns == turns && gK70WarpGrid.mirrorX == mirrorX &&
        gK70WarpGrid.zoomQ8 == zoomQ8 && gK70WarpGrid.k1Q12 == k1Q12 &&
        gK70WarpGrid.k2Q12 == k2Q12) {
        return &gK70WarpGrid;
    }

    const uint32_t sw = src->width;
    const uint32_t sh = src->height;
    const double ow = (double)((turns & 1u) ? sh : sw);
    const double oh = (double)((turns & 1u) ? sw : sh);
    double cropW = ow, cropH = oh;
    if (ow * (double)dh > (double)dw * oh) {
        cropW = (oh * (double)dw) / (double)dh;
        if (cropW < 2.0) cropW = 2.0;
    } else if (ow * (double)dh < (double)dw * oh) {
        cropH = (ow * (double)dh) / (double)dw;
        if (cropH < 2.0) cropH = 2.0;
    }

    const double hw = (cropW - 1.0) * 0.5;
    const double hh = (cropH - 1.0) * 0.5;
    const double rDiag = hypot(hw, hh);
    const double invRDiag = (rDiag > 1e-6) ? (1.0 / rDiag) : 1.0;
    const double ax = hw * invRDiag;
    const double ay = hh * invRDiag;
    const double dk1 = (double)k1Q12 / 4096.0;
    const double dk2 = (double)k2Q12 / 4096.0;
    const double dz  = (double)zoomQ8 / 256.0;

    /* Find exact max normalized distortion along the zoom=1.0 border so corners/edges
     * NEVER sample outside the sensor (zero black borders, max FOV). */
    double maxEdge = 0.01;
    for (int i = 0; i <= 64; i++) {
        const double t = (double)i / 64.0;
        /* Horizontal border (nx=t, ny=1.0) */
        {
            const double u = t * ax, v = ay;
            const double r2 = u * u + v * v;
            const double f = 1.0 + dk1 * r2 + dk2 * r2 * r2;
            const double fx = fabs(t * f);
            const double fy = fabs(f);
            if (fx > maxEdge) maxEdge = fx;
            if (fy > maxEdge) maxEdge = fy;
        }
        /* Vertical border (nx=1.0, ny=t) */
        {
            const double u = ax, v = t * ay;
            const double r2 = u * u + v * v;
            const double f = 1.0 + dk1 * r2 + dk2 * r2 * r2;
            const double fx = fabs(f);
            const double fy = fabs(t * f);
            if (fx > maxEdge) maxEdge = fx;
            if (fy > maxEdge) maxEdge = fy;
        }
    }
    const double invEdge = 1.0 / maxEdge;

    for (uint32_t gx = 0; gx <= K70_WARP_GX; gx++) {
        gK70WarpGrid.cellX[gx] = (gx == K70_WARP_GX) ? dw : (uint32_t)(((uint64_t)gx * dw) / K70_WARP_GX);
    }
    for (uint32_t gy = 0; gy <= K70_WARP_GY; gy++) {
        gK70WarpGrid.cellY[gy] = (gy == K70_WARP_GY) ? dh : (uint32_t)(((uint64_t)gy * dh) / K70_WARP_GY);
    }

    const double cxSrc = (double)(sw - 1u) * 0.5;
    const double cySrc = (double)(sh - 1u) * 0.5;
    const double maxXQ = (double)(sw - 1u) * 65536.0;
    const double maxYQ = (double)(sh - 1u) * 65536.0;

    uint32_t minSy = sh - 1u;
    uint32_t maxSy = 0u;

    for (uint32_t gy = 0; gy <= K70_WARP_GY; gy++) {
        const double dyPos = (gy == K70_WARP_GY) ? (double)(dh - 1u) : (double)gK70WarpGrid.cellY[gy];
        const double ny = (dh > 1u) ? ((2.0 * dyPos / (double)(dh - 1u)) - 1.0) : 0.0;
        for (uint32_t gx = 0; gx <= K70_WARP_GX; gx++) {
            const double dxPos = (gx == K70_WARP_GX) ? (double)(dw - 1u) : (double)gK70WarpGrid.cellX[gx];
            double nx = (dw > 1u) ? ((2.0 * dxPos / (double)(dw - 1u)) - 1.0) : 0.0;
            if (mirrorX) nx = -nx;

            /* Undistorted camera ray scaled by digital zoom */
            const double u = (nx / dz) * ax;
            const double v = (ny / dz) * ay;
            const double r2 = u * u + v * v;
            const double f = (1.0 + dk1 * r2 + dk2 * r2 * r2) * invEdge;

            /* Oriented sensor offset from center in pixels */
            const double ox = u * rDiag * f;
            const double oy = v * rDiag * f;

            /* Map oriented (ox, oy) -> native sensor (sx, sy) */
            double sx, sy;
            switch (turns) {
                case 1u: sx = cxSrc - oy; sy = cySrc + ox; break;
                case 2u: sx = cxSrc - ox; sy = cySrc - oy; break;
                case 3u: sx = cxSrc + oy; sy = cySrc - ox; break;
                default: sx = cxSrc + ox; sy = cySrc + oy; break;
            }
            double qx = sx * 65536.0;
            double qy = sy * 65536.0;
            if (qx < 0.0) qx = 0.0;
            if (qx > maxXQ) qx = maxXQ;
            if (qy < 0.0) qy = 0.0;
            if (qy > maxYQ) qy = maxYQ;
            gK70WarpGrid.gxX[gy][gx] = (int32_t)(qx + 0.5);
            gK70WarpGrid.gxY[gy][gx] = (int32_t)(qy + 0.5);

            const uint32_t iy = (uint32_t)(gK70WarpGrid.gxY[gy][gx] >> 16);
            if (iy < minSy) minSy = iy;
            if (iy + 1u > maxSy) maxSy = iy + 1u;
        }
    }
    /* Align ROI to even boundaries with 2-row safety margin for bilinear & 4:2:0 UV. */
    minSy = (minSy >= 2u) ? ((minSy - 2u) & ~1u) : 0u;
    maxSy = (maxSy + 2u < sh) ? ((maxSy + 2u) | 1u) : (sh - 1u);
    if (maxSy >= sh) maxSy = sh - 1u;

    gK70WarpGrid.srcW = sw;
    gK70WarpGrid.srcH = sh;
    gK70WarpGrid.dstW = dw;
    gK70WarpGrid.dstH = dh;
    gK70WarpGrid.turns = turns;
    gK70WarpGrid.mirrorX = mirrorX;
    gK70WarpGrid.zoomQ8 = zoomQ8;
    gK70WarpGrid.k1Q12 = k1Q12;
    gK70WarpGrid.k2Q12 = k2Q12;
    gK70WarpGrid.minSy = minSy;
    gK70WarpGrid.maxSy = maxSy;
    return &gK70WarpGrid;
}

/* Stage 1 band worker: unpack + NEON demosaic native rows [sy0 .. sy1) into midY & midUV. */
static inline void k70_stage1_demosaic_band(
    const K70RawFrameDesc *src, const K70ToneGains *tg, bool fullRange,
    uint8_t *midY, uint8_t *midUV, uint32_t sy0, uint32_t sy1)
{
    const uint32_t srcW = src->width;
    const uint32_t srcH = src->height;
    const uint32_t bayer = src->bayerOrder & 3u;
    const uint8_t *raw = src->data;
    const size_t rawStride = (size_t)src->stride;
    const size_t uvRowStride = (size_t)(srcW >> 1) * 2u;

    uint16_t rawStk[3][4096];
    uint16_t *rawHeap = NULL;
    uint16_t *s0 = rawStk[0], *s1 = rawStk[1], *s2 = rawStk[2];
    if (srcW > 4096u) {
        rawHeap = (uint16_t *)malloc((size_t)srcW * 3u * sizeof(uint16_t));
        if (!rawHeap) return;
        s0 = rawHeap; s1 = rawHeap + srcW; s2 = rawHeap + (size_t)srcW * 2u;
    }

    K70RowWindowV5 rw = { { s0, s1, s2 }, { UINT32_MAX, UINT32_MAX, UINT32_MAX } };
    for (uint32_t sy = sy0; sy < sy1; sy++) {
        const uint16_t *pRow, *cRow, *nRow;
        k70_row_window_get3_v5(&rw, raw, rawStride, srcW, srcH, sy, &pRow, &cRow, &nRow);
        const bool wantChroma = ((sy & 1u) == 0u) && ((sy >> 1) < (srcH >> 1));
        uint8_t *dstY = midY + (size_t)sy * srcW;
        uint8_t *dstUV = wantChroma ? (midUV + (size_t)(sy >> 1) * uvRowStride) : NULL;
        k70_demosaic_row_fullres_yuv_v5(pRow, cRow, nRow, srcW, sy, bayer, tg,
                                        fullRange, wantChroma, dstY, dstUV);
    }

    if (rawHeap) free(rawHeap);
}

/* Stage 2 band worker (8-bit NV12): warp midY/midUV -> L1 outY/outUV -> write-only memcpy to IOSurface. */
static inline void k70_stage2_warp_nv12_8bit_band(
    const uint8_t *midY, const uint8_t *midUV, uint32_t srcW, uint32_t srcH,
    const K70WarpGridCache *grid,
    uint8_t *yPlane, size_t yStride, uint8_t *uvPlane, size_t uvStride,
    uint32_t dstW, uint32_t dstH, uint32_t yStart, uint32_t yEnd)
{
    const uint32_t uvW = dstW & ~1u;
    const uint32_t maxSrcX = srcW - 1u;
    const uint32_t maxSrcY = srcH - 1u;
    const uint32_t maxUvX  = (srcW >> 1) - 1u;
    const uint32_t maxUvY  = (srcH >> 1) - 1u;
    const size_t   uvSrcStride = (size_t)(srcW >> 1) * 2u;

    uint8_t outYStk[4096], outUVStk[4096];
    uint8_t *heap = NULL;
    uint8_t *outY = outYStk, *outUV = outUVStk;
    if (dstW > 4096u) {
        heap = (uint8_t *)malloc((size_t)dstW * 2u);
        if (!heap) return;
        outY = heap;
        outUV = heap + dstW;
    }

    uint32_t gy = 0u;
    while (gy + 1u < K70_WARP_GY && grid->cellY[gy + 1u] <= yStart) gy++;

    for (uint32_t dy = yStart; dy < yEnd; dy++) {
        while (gy + 1u < K70_WARP_GY && dy >= grid->cellY[gy + 1u]) gy++;
        const uint32_t cy0 = grid->cellY[gy];
        const uint32_t cy1 = grid->cellY[gy + 1u];
        const uint32_t ch = (cy1 > cy0) ? (cy1 - cy0) : 1u;
        const int64_t wy = (int64_t)(((uint64_t)(dy - cy0) << 16) / ch);

        const bool needUV = ((dy & 1u) == 0u) && ((dy >> 1) < (dstH >> 1));

        for (uint32_t gx = 0u; gx < K70_WARP_GX; gx++) {
            const uint32_t x0 = grid->cellX[gx];
            const uint32_t x1 = grid->cellX[gx + 1u];
            if (x1 <= x0) continue;
            const int32_t cw = (int32_t)(x1 - x0);

            const int32_t u00 = grid->gxX[gy][gx];
            const int32_t u01 = grid->gxX[gy][gx + 1u];
            const int32_t u10 = grid->gxX[gy + 1u][gx];
            const int32_t u11 = grid->gxX[gy + 1u][gx + 1u];

            const int32_t v00 = grid->gxY[gy][gx];
            const int32_t v01 = grid->gxY[gy][gx + 1u];
            const int32_t v10 = grid->gxY[gy + 1u][gx];
            const int32_t v11 = grid->gxY[gy + 1u][gx + 1u];

            int32_t uL = u00 + (int32_t)(((int64_t)(u10 - u00) * wy) >> 16);
            int32_t uR = u01 + (int32_t)(((int64_t)(u11 - u01) * wy) >> 16);
            int32_t vL = v00 + (int32_t)(((int64_t)(v10 - v00) * wy) >> 16);
            int32_t vR = v01 + (int32_t)(((int64_t)(v11 - v01) * wy) >> 16);

            const int32_t du = (uR - uL) / cw;
            const int32_t dv = (vR - vL) / cw;

            int32_t u = uL;
            int32_t v = vL;
            for (uint32_t dx = x0; dx < x1; dx++, u += du, v += dv) {
                uint32_t sx = (u > 0) ? (uint32_t)(u >> 16) : 0u;
                uint32_t sy = (v > 0) ? (uint32_t)(v >> 16) : 0u;
                uint32_t fx = (u > 0) ? (uint32_t)((u >> 8) & 255) : 0u;
                uint32_t fy = (v > 0) ? (uint32_t)((v >> 8) & 255) : 0u;
                if (sx >= maxSrcX) { sx = maxSrcX; fx = 0u; }
                if (sy >= maxSrcY) { sy = maxSrcY; fy = 0u; }
                const uint32_t sx1 = (sx < maxSrcX) ? (sx + 1u) : maxSrcX;
                const uint32_t sy1 = (sy < maxSrcY) ? (sy + 1u) : maxSrcY;

                const uint8_t *r0 = midY + (size_t)sy * srcW;
                const uint8_t *r1 = midY + (size_t)sy1 * srcW;
                const uint32_t top = (uint32_t)r0[sx] * (256u - fx) + (uint32_t)r0[sx1] * fx;
                const uint32_t bot = (uint32_t)r1[sx] * (256u - fx) + (uint32_t)r1[sx1] * fx;
                outY[dx] = (uint8_t)((top * (256u - fy) + bot * fy + 32768u) >> 16);

                if (needUV && (dx & 1u) == 0u && dx < uvW) {
                    uint32_t ux = sx >> 1;
                    uint32_t uy = sy >> 1;
                    if (ux > maxUvX) ux = maxUvX;
                    if (uy > maxUvY) uy = maxUvY;
                    const uint8_t *uvp = midUV + (size_t)uy * uvSrcStride + (size_t)ux * 2u;
                    outUV[dx]      = uvp[0];
                    outUV[dx + 1u] = uvp[1];
                }
            }
        }
        /* Pure sequential write-only streaming copies to IOSurface! */
        memcpy(yPlane + (size_t)dy * yStride, outY, dstW);
        if (needUV) {
            memcpy(uvPlane + (size_t)(dy >> 1) * uvStride, outUV, uvW);
        }
    }

    if (heap) free(heap);
}

/* Stage 2 band worker (10-bit NV12 / X422): warp midY/midUV -> L1 uint16_t -> write-only memcpy. */
static inline void k70_stage2_warp_nv12_10bit_band(
    const uint8_t *midY, const uint8_t *midUV, uint32_t srcW, uint32_t srcH,
    const K70WarpGridCache *grid,
    uint8_t *yPlane, size_t yStride, uint8_t *uvPlane, size_t uvStride,
    uint32_t dstW, uint32_t dstH, bool is422, uint32_t yStart, uint32_t yEnd)
{
    const uint32_t uvW = dstW & ~1u;
    const uint32_t maxSrcX = srcW - 1u;
    const uint32_t maxSrcY = srcH - 1u;
    const uint32_t maxUvX  = (srcW >> 1) - 1u;
    const uint32_t maxUvY  = (srcH >> 1) - 1u;
    const size_t   uvSrcStride = (size_t)(srcW >> 1) * 2u;

    uint16_t outYStk[4096], outUVStk[4096];
    uint16_t *heap = NULL;
    uint16_t *outY = outYStk, *outUV = outUVStk;
    if (dstW > 4096u) {
        heap = (uint16_t *)malloc((size_t)dstW * 2u * sizeof(uint16_t));
        if (!heap) return;
        outY = heap;
        outUV = heap + dstW;
    }

    uint32_t gy = 0u;
    while (gy + 1u < K70_WARP_GY && grid->cellY[gy + 1u] <= yStart) gy++;

    for (uint32_t dy = yStart; dy < yEnd; dy++) {
        while (gy + 1u < K70_WARP_GY && dy >= grid->cellY[gy + 1u]) gy++;
        const uint32_t cy0 = grid->cellY[gy];
        const uint32_t cy1 = grid->cellY[gy + 1u];
        const uint32_t ch = (cy1 > cy0) ? (cy1 - cy0) : 1u;
        const int64_t wy = (int64_t)(((uint64_t)(dy - cy0) << 16) / ch);

        const bool needUV = is422 || (((dy & 1u) == 0u) && ((dy >> 1) < (dstH >> 1)));

        for (uint32_t gx = 0u; gx < K70_WARP_GX; gx++) {
            const uint32_t x0 = grid->cellX[gx];
            const uint32_t x1 = grid->cellX[gx + 1u];
            if (x1 <= x0) continue;
            const int32_t cw = (int32_t)(x1 - x0);

            int32_t uL = grid->gxX[gy][gx] + (int32_t)(((int64_t)(grid->gxX[gy + 1u][gx] - grid->gxX[gy][gx]) * wy) >> 16);
            int32_t uR = grid->gxX[gy][gx + 1u] + (int32_t)(((int64_t)(grid->gxX[gy + 1u][gx + 1u] - grid->gxX[gy][gx + 1u]) * wy) >> 16);
            int32_t vL = grid->gxY[gy][gx] + (int32_t)(((int64_t)(grid->gxY[gy + 1u][gx] - grid->gxY[gy][gx]) * wy) >> 16);
            int32_t vR = grid->gxY[gy][gx + 1u] + (int32_t)(((int64_t)(grid->gxY[gy + 1u][gx + 1u] - grid->gxY[gy][gx + 1u]) * wy) >> 16);

            const int32_t du = (uR - uL) / cw;
            const int32_t dv = (vR - vL) / cw;
            int32_t u = uL, v = vL;
            for (uint32_t dx = x0; dx < x1; dx++, u += du, v += dv) {
                uint32_t sx = (u > 0) ? (uint32_t)(u >> 16) : 0u;
                uint32_t sy = (v > 0) ? (uint32_t)(v >> 16) : 0u;
                uint32_t fx = (u > 0) ? (uint32_t)((u >> 8) & 255) : 0u;
                uint32_t fy = (v > 0) ? (uint32_t)((v >> 8) & 255) : 0u;
                if (sx >= maxSrcX) { sx = maxSrcX; fx = 0u; }
                if (sy >= maxSrcY) { sy = maxSrcY; fy = 0u; }
                const uint32_t sx1 = (sx < maxSrcX) ? (sx + 1u) : maxSrcX;
                const uint32_t sy1 = (sy < maxSrcY) ? (sy + 1u) : maxSrcY;

                const uint8_t *r0 = midY + (size_t)sy * srcW;
                const uint8_t *r1 = midY + (size_t)sy1 * srcW;
                const uint32_t top = (uint32_t)r0[sx] * (256u - fx) + (uint32_t)r0[sx1] * fx;
                const uint32_t bot = (uint32_t)r1[sx] * (256u - fx) + (uint32_t)r1[sx1] * fx;
                const uint32_t y8 = (top * (256u - fy) + bot * fy + 32768u) >> 16;
                outY[dx] = (uint16_t)((y8 << 8) | y8);

                if (needUV && (dx & 1u) == 0u && dx < uvW) {
                    uint32_t ux = sx >> 1;
                    uint32_t uy = sy >> 1;
                    if (ux > maxUvX) ux = maxUvX;
                    if (uy > maxUvY) uy = maxUvY;
                    const uint8_t *uvp = midUV + (size_t)uy * uvSrcStride + (size_t)ux * 2u;
                    const uint32_t u8 = uvp[0], v8 = uvp[1];
                    outUV[dx]      = (uint16_t)((u8 << 8) | u8);
                    outUV[dx + 1u] = (uint16_t)((v8 << 8) | v8);
                }
            }
        }
        memcpy(yPlane + (size_t)dy * yStride, outY, (size_t)dstW * sizeof(uint16_t));
        if (needUV) {
            const uint32_t uvRow = is422 ? dy : (dy >> 1);
            memcpy(uvPlane + (size_t)uvRow * uvStride, outUV, (size_t)uvW * sizeof(uint16_t));
        }
    }

    if (heap) free(heap);
}

static inline void k70_run_stage1(
    const K70RawFrameDesc *src, const K70ToneGains *tg, bool fullRange,
    const K70WarpGridCache *grid, uint8_t *midY, uint8_t *midUV)
{
    const uint32_t syStart = grid->minSy;
    const uint32_t syEnd = grid->maxSy + 1u;
    const uint32_t nRows = (syEnd > syStart) ? (syEnd - syStart) : 0u;
    if (!nRows) return;
#if K70_DEMOSAIC_HAS_GCD
    if (nRows >= 128u) {
        const size_t nBands = 6u;
        const uint32_t bandH = ((nRows / (uint32_t)nBands) + 1u) & ~1u;
        dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0);
        dispatch_apply(nBands, q, ^(size_t b) {
            uint32_t y0 = syStart + (uint32_t)b * bandH;
            if (y0 >= syEnd) return;
            uint32_t y1 = (b + 1u == nBands) ? syEnd : (y0 + bandH);
            if (y1 > syEnd) y1 = syEnd;
            k70_stage1_demosaic_band(src, tg, fullRange, midY, midUV, y0, y1);
        });
        return;
    }
#endif
    k70_stage1_demosaic_band(src, tg, fullRange, midY, midUV, syStart, syEnd);
}

static inline bool k70_raw10_to_nv12_ex(const K70RawFrameDesc *src,
                                        uint8_t *yPlane, size_t yStride,
                                        uint8_t *uvPlane, size_t uvStride,
                                        uint32_t dstW, uint32_t dstH,
                                        bool fullRange) {
    if (!k70_valid_raw(src) || !yPlane || !uvPlane || dstW < 2u || dstH < 2u ||
        dstW > 8192u || dstH > 8192u || yStride < dstW || uvStride < (dstW & ~1u))
        return false;

    uint8_t *midY = NULL, *midUV = NULL;
    if (!k70_mid_yuv_ensure(src->width, src->height, &midY, &midUV)) return false;

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const K70WarpGridCache *grid = k70_get_warp_grid(src, dstW, dstH);

    k70_run_stage1(src, &tg, fullRange, grid, midY, midUV);

#if K70_DEMOSAIC_HAS_GCD
    if (dstH >= 128u) {
        const size_t nBands = 6u;
        const uint32_t bandH = ((dstH / (uint32_t)nBands) + 1u) & ~1u;
        dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0);
        dispatch_apply(nBands, q, ^(size_t b) {
            uint32_t y0 = (uint32_t)b * bandH;
            if (y0 >= dstH) return;
            uint32_t y1 = (b + 1u == nBands) ? dstH : (y0 + bandH);
            if (y1 > dstH) y1 = dstH;
            k70_stage2_warp_nv12_8bit_band(midY, midUV, src->width, src->height, grid,
                                           yPlane, yStride, uvPlane, uvStride,
                                           dstW, dstH, y0, y1);
        });
        return true;
    }
#endif
    k70_stage2_warp_nv12_8bit_band(midY, midUV, src->width, src->height, grid,
                                   yPlane, yStride, uvPlane, uvStride,
                                   dstW, dstH, 0u, dstH);
    return true;
}

static inline bool k70_raw10_to_nv12_10bit_ex(const K70RawFrameDesc *src,
                                              uint8_t *yPlane, size_t yStride,
                                              uint8_t *uvPlane, size_t uvStride,
                                              uint32_t dstW, uint32_t dstH,
                                              bool is422, bool fullRange) {
    if (!k70_valid_raw(src) || !yPlane || !uvPlane || dstW < 2u || dstH < 2u ||
        dstW > 8192u || dstH > 8192u || yStride < (size_t)dstW * 2u ||
        uvStride < (size_t)(dstW & ~1u) * 2u)
        return false;

    uint8_t *midY = NULL, *midUV = NULL;
    if (!k70_mid_yuv_ensure(src->width, src->height, &midY, &midUV)) return false;

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const K70WarpGridCache *grid = k70_get_warp_grid(src, dstW, dstH);

    k70_run_stage1(src, &tg, fullRange, grid, midY, midUV);

#if K70_DEMOSAIC_HAS_GCD
    if (dstH >= 128u) {
        const size_t nBands = 6u;
        const uint32_t bandH = ((dstH / (uint32_t)nBands) + 1u) & ~1u;
        dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0);
        dispatch_apply(nBands, q, ^(size_t b) {
            uint32_t y0 = (uint32_t)b * bandH;
            if (y0 >= dstH) return;
            uint32_t y1 = (b + 1u == nBands) ? dstH : (y0 + bandH);
            if (y1 > dstH) y1 = dstH;
            k70_stage2_warp_nv12_10bit_band(midY, midUV, src->width, src->height, grid,
                                            yPlane, yStride, uvPlane, uvStride,
                                            dstW, dstH, is422, y0, y1);
        });
        return true;
    }
#endif
    k70_stage2_warp_nv12_10bit_band(midY, midUV, src->width, src->height, grid,
                                    yPlane, yStride, uvPlane, uvStride,
                                    dstW, dstH, is422, 0u, dstH);
    return true;
}

static inline bool k70_raw10_to_bgra(const K70RawFrameDesc *src, uint8_t *bgra, size_t stride,
                                     uint32_t dstW, uint32_t dstH) {
    if (!k70_valid_raw(src) || !bgra || dstW < 2u || dstH < 2u || dstW > 8192u || dstH > 8192u ||
        stride < (size_t)dstW * 4u)
        return false;

    uint8_t *midY = NULL, *midUV = NULL;
    if (!k70_mid_yuv_ensure(src->width, src->height, &midY, &midUV)) return false;

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const K70WarpGridCache *grid = k70_get_warp_grid(src, dstW, dstH);
    k70_run_stage1(src, &tg, true, grid, midY, midUV);

    const uint32_t srcW = src->width, srcH = src->height;
    const uint32_t maxSrcX = srcW - 1u, maxSrcY = srcH - 1u;
    const uint32_t maxUvX = (srcW >> 1) - 1u, maxUvY = (srcH >> 1) - 1u;
    const size_t uvSrcStride = (size_t)(srcW >> 1) * 2u;

    uint8_t *outRow = (uint8_t *)malloc((size_t)dstW * 4u);
    if (!outRow) return false;

    uint32_t gy = 0u;
    for (uint32_t dy = 0; dy < dstH; dy++) {
        while (gy + 1u < K70_WARP_GY && dy >= grid->cellY[gy + 1u]) gy++;
        const uint32_t cy0 = grid->cellY[gy], cy1 = grid->cellY[gy + 1u];
        const uint32_t ch = (cy1 > cy0) ? (cy1 - cy0) : 1u;
        const int64_t wy = (int64_t)(((uint64_t)(dy - cy0) << 16) / ch);

        for (uint32_t gx = 0u; gx < K70_WARP_GX; gx++) {
            const uint32_t x0 = grid->cellX[gx], x1 = grid->cellX[gx + 1u];
            if (x1 <= x0) continue;
            const int32_t cw = (int32_t)(x1 - x0);
            int32_t uL = grid->gxX[gy][gx] + (int32_t)(((int64_t)(grid->gxX[gy + 1u][gx] - grid->gxX[gy][gx]) * wy) >> 16);
            int32_t uR = grid->gxX[gy][gx + 1u] + (int32_t)(((int64_t)(grid->gxX[gy + 1u][gx + 1u] - grid->gxX[gy][gx + 1u]) * wy) >> 16);
            int32_t vL = grid->gxY[gy][gx] + (int32_t)(((int64_t)(grid->gxY[gy + 1u][gx] - grid->gxY[gy][gx]) * wy) >> 16);
            int32_t vR = grid->gxY[gy][gx + 1u] + (int32_t)(((int64_t)(grid->gxY[gy + 1u][gx + 1u] - grid->gxY[gy][gx + 1u]) * wy) >> 16);
            const int32_t du = (uR - uL) / cw, dv = (vR - vL) / cw;
            int32_t u = uL, v = vL;
            for (uint32_t dx = x0; dx < x1; dx++, u += du, v += dv) {
                uint32_t sx = (u > 0) ? (uint32_t)(u >> 16) : 0u;
                uint32_t sy = (v > 0) ? (uint32_t)(v >> 16) : 0u;
                if (sx > maxSrcX) sx = maxSrcX;
                if (sy > maxSrcY) sy = maxSrcY;
                const int Y = (int)midY[(size_t)sy * srcW + sx];
                uint32_t ux = sx >> 1, uy = sy >> 1;
                if (ux > maxUvX) ux = maxUvX;
                if (uy > maxUvY) uy = maxUvY;
                const uint8_t *uvp = midUV + (size_t)uy * uvSrcStride + (size_t)ux * 2u;
                const int U = (int)uvp[0] - 128;
                const int V = (int)uvp[1] - 128;
                outRow[dx * 4u + 0u] = k70_clamp8(Y + ((454 * U + 128) >> 8));
                outRow[dx * 4u + 1u] = k70_clamp8(Y - ((88 * U + 183 * V + 128) >> 8));
                outRow[dx * 4u + 2u] = k70_clamp8(Y + ((359 * V + 128) >> 8));
                outRow[dx * 4u + 3u] = 0xFFu;
            }
        }
        memcpy(bgra + (size_t)dy * stride, outRow, (size_t)dstW * 4u);
    }
    free(outRow);
    return true;
}
