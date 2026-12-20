// SPDX-License-Identifier: BSD-2-Clause-Patent
// High-speed, full-resolution bilinear, 4-core parallel, zero-WC-readback
// MIPI CSI-2 RAW10 -> NV12 / 10-bit NV12 / BGRA converter for real sensor frames
// in /System/Library/MediaCapture/ISP.mediacapture.
//
// Key improvements over DemosaicV3:
// - True full-resolution (3280x2464) 3-line bilinear Bayer demosaic instead of
//   2x2 quad averaging (1640x1232), doubling linear sharpness (4x real pixel detail).
// - Horizontal Q8 linear resampling into L1-resident outY/outUV stack buffers.
// - ZERO read-backs from destination IOSurface (yPlane/uvPlane); all destination
//   writes are pure sequential write-only memcpy() calls (eliminates ARM64
//   Write-Combining read-back stalls that caused 176ms..2.3s frame times!).
// - 4-way parallel band processing via GCD dispatch_apply across SM8550 cores.
// - Never generates synthetic colors or test bars; returns false on invalid input.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#if defined(__APPLE__) && !defined(K70_DEMOSAIC_SINGLE_THREAD)
#include <dispatch/dispatch.h>
#define K70_DEMOSAIC_HAS_GCD 1
#else
#define K70_DEMOSAIC_HAS_GCD 0
#endif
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

/* Sequential 4-pixel-per-5-byte MIPI CSI-2 RAW10 row unpacker -> 10-bit values in L1 cache. */
static inline void k70_unpack_raw10_row(const uint8_t *srcRow, uint32_t width, uint16_t *dst) {
    const uint32_t groups = width >> 2;
    const uint8_t *p = srcRow;
    uint16_t *o = dst;
    for (uint32_t g = 0; g < groups; g++, p += 5, o += 4) {
        const uint32_t lo = p[4];
        o[0] = (uint16_t)(((uint32_t)p[0] << 2) | (lo & 3u));
        o[1] = (uint16_t)(((uint32_t)p[1] << 2) | ((lo >> 2) & 3u));
        o[2] = (uint16_t)(((uint32_t)p[2] << 2) | ((lo >> 4) & 3u));
        o[3] = (uint16_t)(((uint32_t)p[3] << 2) | ((lo >> 6) & 3u));
    }
}

/* True full-resolution bilinear Bayer demosaic for one native row `sy` into L1 sRGB->YUV buffers.
 * Supports all 4 Bayer orders via rRow=(bayer>>1)&1, rCol=bayer&1.
 * When `wantChroma` is false, skips U/V calculation completely for speed. */
static inline void k70_demosaic_row_fullres_yuv(
    const uint16_t *prev, const uint16_t *cur, const uint16_t *next,
    uint32_t width, uint32_t sy, uint32_t bayer,
    const K70ToneGains *tg, bool fullRange, bool wantChroma,
    uint8_t *srcY, uint8_t *srcU, uint8_t *srcV)
{
    const uint8_t *lR = tg->lutR;
    const uint8_t *lG = tg->lutG;
    const uint8_t *lB = tg->lutB;
    const uint32_t rRow = (bayer >> 1) & 1u;
    const uint32_t rCol = bayer & 1u;
    const bool isRedRow = ((sy & 1u) == rRow);

    /* Helper macro to convert one full-res (rr, gg, bb) 10-bit pixel to Y (and optional U/V). */
#define K70_EMIT_YUV(IDX, RR, GG, BB) do { \
        const int _R = lR[(RR)]; \
        const int _G = lG[(GG)]; \
        const int _B = lB[(BB)]; \
        if (fullRange) { \
            srcY[(IDX)] = k70_clamp8((77 * _R + 150 * _G + 29 * _B + 128) >> 8); \
            if (wantChroma) { \
                srcU[(IDX)] = k70_clamp8(((-43 * _R - 85 * _G + 128 * _B + 128) >> 8) + 128); \
                srcV[(IDX)] = k70_clamp8(((128 * _R - 107 * _G - 21 * _B + 128) >> 8) + 128); \
            } \
        } else { \
            srcY[(IDX)] = k70_clamp8(16 + ((47 * _R + 157 * _G + 16 * _B + 128) >> 8)); \
            if (wantChroma) { \
                srcU[(IDX)] = k70_clamp8(((-26 * _R - 87 * _G + 112 * _B + 128) >> 8) + 128); \
                srcV[(IDX)] = k70_clamp8(((112 * _R - 102 * _G - 10 * _B + 128) >> 8) + 128); \
            } \
        } \
    } while (0)

    /* Fast interior loop (x = 1..width-2, processed in pairs starting at x=2, border pixels handled cleanly). */
    const uint32_t wm1 = width - 1u;
    for (uint32_t bx = 0; bx < 2u; bx++) {
        const uint32_t x = bx;
        const uint32_t xl = (x > 0u) ? (x - 1u) : 1u;
        const uint32_t xr = x + 1u;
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
        K70_EMIT_YUV(x, rr, gg, bb);
    }

    if (isRedRow) {
        if (rCol == 0u) {
            /* Even x = R, Odd x+1 = Gr (RGGB / GBRG-odd) */
            for (uint32_t x = 2u; x < width - 2u; x += 2u) {
                const uint32_t r0 = cur[x];
                const uint32_t g0 = ((uint32_t)cur[x - 1u] + cur[x + 1u] + prev[x] + next[x] + 2u) >> 2;
                const uint32_t b0 = ((uint32_t)prev[x - 1u] + prev[x + 1u] + next[x - 1u] + next[x + 1u] + 2u) >> 2;
                K70_EMIT_YUV(x, r0, g0, b0);

                const uint32_t g1 = cur[x + 1u];
                const uint32_t r1 = ((uint32_t)cur[x] + cur[x + 2u] + 1u) >> 1;
                const uint32_t b1 = ((uint32_t)prev[x + 1u] + next[x + 1u] + 1u) >> 1;
                K70_EMIT_YUV(x + 1u, r1, g1, b1);
            }
        } else {
            /* Even x = Gr, Odd x+1 = R (GRBG / BGGR-odd) */
            for (uint32_t x = 2u; x < width - 2u; x += 2u) {
                const uint32_t g0 = cur[x];
                const uint32_t r0 = ((uint32_t)cur[x - 1u] + cur[x + 1u] + 1u) >> 1;
                const uint32_t b0 = ((uint32_t)prev[x] + next[x] + 1u) >> 1;
                K70_EMIT_YUV(x, r0, g0, b0);

                const uint32_t r1 = cur[x + 1u];
                const uint32_t g1 = ((uint32_t)cur[x] + cur[x + 2u] + prev[x + 1u] + next[x + 1u] + 2u) >> 2;
                const uint32_t b1 = ((uint32_t)prev[x] + prev[x + 2u] + next[x] + next[x + 2u] + 2u) >> 2;
                K70_EMIT_YUV(x + 1u, r1, g1, b1);
            }
        }
    } else {
        if (rCol == 0u) {
            /* Even x = Gb, Odd x+1 = B (RGGB-odd / GBRG-even) */
            for (uint32_t x = 2u; x < width - 2u; x += 2u) {
                const uint32_t g0 = cur[x];
                const uint32_t r0 = ((uint32_t)prev[x] + next[x] + 1u) >> 1;
                const uint32_t b0 = ((uint32_t)cur[x - 1u] + cur[x + 1u] + 1u) >> 1;
                K70_EMIT_YUV(x, r0, g0, b0);

                const uint32_t b1 = cur[x + 1u];
                const uint32_t g1 = ((uint32_t)cur[x] + cur[x + 2u] + prev[x + 1u] + next[x + 1u] + 2u) >> 2;
                const uint32_t r1 = ((uint32_t)prev[x] + prev[x + 2u] + next[x] + next[x + 2u] + 2u) >> 2;
                K70_EMIT_YUV(x + 1u, r1, g1, b1);
            }
        } else {
            /* Even x = B, Odd x+1 = Gb (GRBG-odd / BGGR-even) */
            for (uint32_t x = 2u; x < width - 2u; x += 2u) {
                const uint32_t b0 = cur[x];
                const uint32_t g0 = ((uint32_t)cur[x - 1u] + cur[x + 1u] + prev[x] + next[x] + 2u) >> 2;
                const uint32_t r0 = ((uint32_t)prev[x - 1u] + prev[x + 1u] + next[x - 1u] + next[x + 1u] + 2u) >> 2;
                K70_EMIT_YUV(x, r0, g0, b0);

                const uint32_t g1 = cur[x + 1u];
                const uint32_t r1 = ((uint32_t)prev[x + 1u] + next[x + 1u] + 1u) >> 1;
                const uint32_t b1 = ((uint32_t)cur[x] + cur[x + 2u] + 1u) >> 1;
                K70_EMIT_YUV(x + 1u, r1, g1, b1);
            }
        }
    }

    for (uint32_t x = width - 2u; x < width; x++) {
        const uint32_t xl = x - 1u;
        const uint32_t xr = (x < wm1) ? (x + 1u) : (wm1 - 1u);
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
        K70_EMIT_YUV(x, rr, gg, bb);
    }
#undef K70_EMIT_YUV
}

static inline void k70_demosaic_row_fullres_rgb(
    const uint16_t *prev, const uint16_t *cur, const uint16_t *next,
    uint32_t width, uint32_t sy, uint32_t bayer,
    const K70ToneGains *tg,
    uint8_t *srcR, uint8_t *srcG, uint8_t *srcB)
{
    const uint8_t *lR = tg->lutR;
    const uint8_t *lG = tg->lutG;
    const uint8_t *lB = tg->lutB;
    const uint32_t rRow = (bayer >> 1) & 1u;
    const uint32_t rCol = bayer & 1u;
    const bool isRedRow = ((sy & 1u) == rRow);
    const uint32_t wm1 = width - 1u;

    for (uint32_t x = 0; x < width; x++) {
        const uint32_t xl = (x > 0u) ? (x - 1u) : 1u;
        const uint32_t xr = (x < wm1) ? (x + 1u) : (wm1 - 1u);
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
        srcR[x] = lR[rr];
        srcG[x] = lG[gg];
        srcB[x] = lB[bb];
    }
}

/* Full-resolution coordinate + Q8 linear horizontal resampling LUTs (cached across frames). */
typedef struct K70FullLutCache {
    uint32_t srcW, srcH, dstW, dstH;
    uint8_t  turns;
    bool     mirrorX;
    uint16_t uIdx0[8192];
    uint16_t uIdx1[8192];
    uint8_t  uFrac[8192]; /* Q8 weight [0..255] for uIdx1 */
    uint16_t vTab[8192];
} K70FullLutCache;

static K70FullLutCache gK70FullLut = { 0 };

static inline const K70FullLutCache *k70_get_full_luts(const K70RawFrameDesc *src, uint32_t dw, uint32_t dh) {
    const uint8_t turns = src->quarterTurns & 3u;
    const bool mirrorX = src->mirrorX;
    if (gK70FullLut.srcW != src->width || gK70FullLut.srcH != src->height ||
        gK70FullLut.dstW != dw || gK70FullLut.dstH != dh ||
        gK70FullLut.turns != turns || gK70FullLut.mirrorX != mirrorX) {
        const uint32_t sw = src->width;
        const uint32_t sh = src->height;
        const uint32_t ow = (turns & 1u) ? sh : sw;
        const uint32_t oh = (turns & 1u) ? sw : sh;
        uint32_t cropW = ow, cropH = oh, offX = 0u, offY = 0u;
        if ((uint64_t)ow * dh > (uint64_t)dw * oh) {
            cropW = (uint32_t)(((uint64_t)oh * dw) / dh);
            if (cropW < 2u) cropW = 2u;
            offX = (ow - cropW) >> 1;
        } else if ((uint64_t)ow * dh < (uint64_t)dw * oh) {
            cropH = (uint32_t)(((uint64_t)ow * dh) / dw);
            if (cropH < 2u) cropH = 2u;
            offY = (oh - cropH) >> 1;
        }
        const uint32_t maxU = ow - 1u;
        for (uint32_t dx = 0; dx < dw; dx++) {
            /* Q8 fixed-point source coordinate in [offX, offX + cropW - 1] */
            uint64_t posQ8 = ((uint64_t)offX << 8) +
                             ((dw > 1u) ? (((uint64_t)dx * (uint64_t)(cropW - 1u) << 8) / (uint64_t)(dw - 1u)) : 0ULL);
            uint32_t i0 = (uint32_t)(posQ8 >> 8);
            uint32_t fr = (uint32_t)(posQ8 & 255u);
            if (i0 >= maxU) { i0 = maxU; fr = 0u; }
            uint32_t i1 = (i0 < maxU) ? (i0 + 1u) : maxU;
            if (mirrorX) { i0 = maxU - i0; i1 = maxU - i1; }
            if (turns == 2u) { i0 = (sw - 1u) - i0; i1 = (sw - 1u) - i1; }
            gK70FullLut.uIdx0[dx] = (uint16_t)i0;
            gK70FullLut.uIdx1[dx] = (uint16_t)i1;
            gK70FullLut.uFrac[dx] = (uint8_t)fr;
        }
        const uint32_t maxV = oh - 1u;
        for (uint32_t dy = 0; dy < dh; dy++) {
            uint32_t v = offY + (uint32_t)(((uint64_t)dy * cropH) / dh);
            if (v > maxV) v = maxV;
            if (turns == 2u) v = (sh - 1u) - v;
            gK70FullLut.vTab[dy] = (uint16_t)v;
        }
        gK70FullLut.srcW = sw;
        gK70FullLut.srcH = sh;
        gK70FullLut.dstW = dw;
        gK70FullLut.dstH = dh;
        gK70FullLut.turns = turns;
        gK70FullLut.mirrorX = mirrorX;
    }
    return &gK70FullLut;
}

/* Load 3 unpacked 10-bit rows (sy-1, sy, sy+1) with 3-slot rolling reuse in L1 cache. */
typedef struct K70RowWindow {
    uint16_t *slot[3];
    uint32_t  rowIdx[3];
} K70RowWindow;

static inline void k70_row_window_get3(K70RowWindow *w, const uint8_t *raw, size_t rawStride,
                                       uint32_t srcW, uint32_t srcH, uint32_t sy,
                                       const uint16_t **outPrev, const uint16_t **outCur, const uint16_t **outNext) {
    const uint32_t want[3] = {
        (sy > 0u) ? (sy - 1u) : 1u,
        sy,
        (sy + 1u < srcH) ? (sy + 1u) : (srcH - 2u),
    };
    const uint16_t *ptrs[3] = { NULL, NULL, NULL };
    bool used[3] = { false, false, false };
    /* First pass: reuse any already-unpacked rows. */
    for (int k = 0; k < 3; k++) {
        for (int s = 0; s < 3; s++) {
            if (w->rowIdx[s] == want[k]) {
                ptrs[k] = w->slot[s];
                used[s] = true;
                break;
            }
        }
    }
    /* Second pass: unpack missing rows into unused slots. */
    for (int k = 0; k < 3; k++) {
        if (ptrs[k]) continue;
        int pick = 0;
        for (int s = 0; s < 3; s++) {
            if (!used[s]) { pick = s; break; }
        }
        k70_unpack_raw10_row(raw + (size_t)want[k] * rawStride, srcW, w->slot[pick]);
        w->rowIdx[pick] = want[k];
        used[pick] = true;
        ptrs[k] = w->slot[pick];
    }
    *outPrev = ptrs[0];
    *outCur  = ptrs[1];
    *outNext = ptrs[2];
}

static inline void k70_nv12_8bit_band(
    const K70RawFrameDesc *src, const K70ToneGains *tg, const K70FullLutCache *lut,
    uint8_t *yPlane, size_t yStride, uint8_t *uvPlane, size_t uvStride,
    uint32_t dstW, uint32_t dstH, bool fullRange, uint32_t yStart, uint32_t yEnd)
{
    const uint32_t srcW = src->width;
    const uint32_t srcH = src->height;
    const uint32_t bayer = src->bayerOrder & 3u;
    const uint8_t *raw = src->data;
    const size_t rawStride = (size_t)src->stride;
    const uint16_t *u0 = lut->uIdx0;
    const uint16_t *u1 = lut->uIdx1;
    const uint8_t  *uf = lut->uFrac;
    const uint16_t *vTab = lut->vTab;
    const uint32_t uvW = dstW & ~1u;

    /* Per-band L1-resident scratch buffers (stack for <= 4096, heap fallback for > 4096). */
    uint16_t rawStk[3][4096];
    uint8_t  srcYStk[4096], srcUStk[4096], srcVStk[4096];
    uint8_t  outYStk[4096], outUVStk[4096];
    uint16_t *rawHeap = NULL;
    uint8_t  *byteHeap = NULL;
    uint16_t *s0 = rawStk[0], *s1 = rawStk[1], *s2 = rawStk[2];
    uint8_t  *srcY = srcYStk, *srcU = srcUStk, *srcV = srcVStk;
    uint8_t  *outY = outYStk, *outUV = outUVStk;
    if (srcW > 4096u || dstW > 4096u) {
        rawHeap = (uint16_t *)malloc((size_t)srcW * 3u * sizeof(uint16_t));
        byteHeap = (uint8_t *)malloc((size_t)srcW * 3u + (size_t)dstW * 2u);
        if (!rawHeap || !byteHeap) { free(rawHeap); free(byteHeap); return; }
        s0 = rawHeap; s1 = rawHeap + srcW; s2 = rawHeap + (size_t)srcW * 2u;
        srcY = byteHeap; srcU = srcY + srcW; srcV = srcU + srcW;
        outY = srcV + srcW; outUV = outY + dstW;
    }

    K70RowWindow rw = { { s0, s1, s2 }, { UINT32_MAX, UINT32_MAX, UINT32_MAX } };
    uint32_t lastYRow = UINT32_MAX;
    uint32_t lastUVRow = UINT32_MAX;
    bool haveChromaForLastY = false;

    for (uint32_t dy = yStart; dy < yEnd; dy++) {
        const uint32_t sy = vTab[dy];
        const bool needUV = ((dy & 1u) == 0u) && ((dy >> 1) < (dstH >> 1));
        uint8_t *yr = yPlane + (size_t)dy * yStride;

        if (sy != lastYRow || (needUV && !haveChromaForLastY)) {
            const uint16_t *pRow, *cRow, *nRow;
            k70_row_window_get3(&rw, raw, rawStride, srcW, srcH, sy, &pRow, &cRow, &nRow);
            k70_demosaic_row_fullres_yuv(pRow, cRow, nRow, srcW, sy, bayer, tg, fullRange,
                                         needUV, srcY, srcU, srcV);
            /* Horizontal Q8 linear resample into L1 outY[] (ZERO IOSurface reads!). */
            for (uint32_t dx = 0; dx < dstW; dx++) {
                const uint32_t f = uf[dx];
                const uint32_t a = srcY[u0[dx]];
                const uint32_t b = srcY[u1[dx]];
                outY[dx] = (uint8_t)((a * (256u - f) + b * f + 128u) >> 8);
            }
            lastYRow = sy;
            haveChromaForLastY = needUV;
        }
        /* Pure sequential write-only streaming copy to IOSurface Y plane. */
        memcpy(yr, outY, dstW);

        if (needUV) {
            uint8_t *uvr = uvPlane + (size_t)(dy >> 1) * uvStride;
            if (sy != lastUVRow) {
                for (uint32_t dx = 0; dx < uvW; dx += 2u) {
                    const uint32_t i = u0[dx];
                    outUV[dx]      = srcU[i];
                    outUV[dx + 1u] = srcV[i];
                }
                lastUVRow = sy;
            }
            /* Pure sequential write-only streaming copy to IOSurface UV plane. */
            memcpy(uvr, outUV, uvW);
        }
    }

    if (rawHeap) free(rawHeap);
    if (byteHeap) free(byteHeap);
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
    const K70FullLutCache *lut = k70_get_full_luts(src, dstW, dstH);

    if (lut->turns == 0u || lut->turns == 2u) {
#if K70_DEMOSAIC_HAS_GCD
        if (dstH >= 256u) {
            const size_t nBands = 4u;
            const uint32_t bandH = ((dstH / (uint32_t)nBands) + 1u) & ~1u;
            dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0);
            dispatch_apply(nBands, q, ^(size_t b) {
                uint32_t y0 = (uint32_t)b * bandH;
                if (y0 >= dstH) return;
                uint32_t y1 = (b + 1u == nBands) ? dstH : (y0 + bandH);
                if (y1 > dstH) y1 = dstH;
                k70_nv12_8bit_band(src, &tg, lut, yPlane, yStride, uvPlane, uvStride,
                                   dstW, dstH, fullRange, y0, y1);
            });
            return true;
        }
#endif
        k70_nv12_8bit_band(src, &tg, lut, yPlane, yStride, uvPlane, uvStride,
                           dstW, dstH, fullRange, 0u, dstH);
        return true;
    }

    /* 90/270-degree fallback (rarely used on K70). */
    const uint32_t uvW = dstW & ~1u;
    uint8_t outY[8192], outUV[8192];
    for (uint32_t dy = 0; dy < dstH; dy++) {
        const uint32_t sx = (lut->turns == 1u) ? (src->width - 1u - (lut->vTab[dy] & ~1u)) : (lut->vTab[dy] & ~1u);
        const uint32_t qx = sx >> 1;
        const bool needUV = ((dy & 1u) == 0u) && ((dy >> 1) < (dstH >> 1));
        for (uint32_t dx = 0; dx < dstW; dx++) {
            const uint32_t sy = (lut->turns == 1u) ? lut->uIdx0[dx] : (src->height - 1u - lut->uIdx0[dx]);
            uint16_t rr, gg, bb;
            k70_raw10_quad(src->data, src->stride, qx, sy >> 1, src->bayerOrder, &rr, &gg, &bb);
            const int R = tg.lutR[rr], G = tg.lutG[gg], B = tg.lutB[bb];
            outY[dx] = fullRange
                ? k70_clamp8((77 * R + 150 * G + 29 * B + 128) >> 8)
                : k70_clamp8(16 + ((47 * R + 157 * G + 16 * B + 128) >> 8));
            if (needUV && (dx & 1u) == 0u && dx < uvW) {
                outUV[dx] = fullRange
                    ? k70_clamp8(((-43 * R - 85 * G + 128 * B + 128) >> 8) + 128)
                    : k70_clamp8(((-26 * R - 87 * G + 112 * B + 128) >> 8) + 128);
                outUV[dx + 1u] = fullRange
                    ? k70_clamp8(((128 * R - 107 * G - 21 * B + 128) >> 8) + 128)
                    : k70_clamp8(((112 * R - 102 * G - 10 * B + 128) >> 8) + 128);
            }
        }
        memcpy(yPlane + (size_t)dy * yStride, outY, dstW);
        if (needUV) memcpy(uvPlane + (size_t)(dy >> 1) * uvStride, outUV, uvW);
    }
    return true;
}

static inline void k70_nv12_10bit_band(
    const K70RawFrameDesc *src, const K70ToneGains *tg, const K70FullLutCache *lut,
    uint8_t *yPlane, size_t yStride, uint8_t *uvPlane, size_t uvStride,
    uint32_t dstW, uint32_t dstH, bool is422, bool fullRange, uint32_t yStart, uint32_t yEnd)
{
    const uint32_t srcW = src->width;
    const uint32_t srcH = src->height;
    const uint32_t bayer = src->bayerOrder & 3u;
    const uint8_t *raw = src->data;
    const size_t rawStride = (size_t)src->stride;
    const uint16_t *u0 = lut->uIdx0;
    const uint16_t *u1 = lut->uIdx1;
    const uint8_t  *uf = lut->uFrac;
    const uint16_t *vTab = lut->vTab;
    const uint32_t uvW = dstW & ~1u;

    uint16_t rawStk[3][4096];
    uint8_t  srcYStk[4096], srcUStk[4096], srcVStk[4096];
    uint16_t outYStk[4096], outUVStk[4096];
    uint16_t *rawHeap = NULL, *outHeap = NULL;
    uint8_t  *byteHeap = NULL;
    uint16_t *s0 = rawStk[0], *s1 = rawStk[1], *s2 = rawStk[2];
    uint8_t  *srcY = srcYStk, *srcU = srcUStk, *srcV = srcVStk;
    uint16_t *outY = outYStk, *outUV = outUVStk;
    if (srcW > 4096u || dstW > 4096u) {
        rawHeap = (uint16_t *)malloc((size_t)srcW * 3u * sizeof(uint16_t));
        outHeap = (uint16_t *)malloc((size_t)dstW * 2u * sizeof(uint16_t));
        byteHeap = (uint8_t *)malloc((size_t)srcW * 3u);
        if (!rawHeap || !outHeap || !byteHeap) { free(rawHeap); free(outHeap); free(byteHeap); return; }
        s0 = rawHeap; s1 = rawHeap + srcW; s2 = rawHeap + (size_t)srcW * 2u;
        outY = outHeap; outUV = outHeap + dstW;
        srcY = byteHeap; srcU = srcY + srcW; srcV = srcU + srcW;
    }

    K70RowWindow rw = { { s0, s1, s2 }, { UINT32_MAX, UINT32_MAX, UINT32_MAX } };
    uint32_t lastYRow = UINT32_MAX, lastUVRow = UINT32_MAX;
    bool haveChromaForLastY = false;

    for (uint32_t dy = yStart; dy < yEnd; dy++) {
        const uint32_t sy = vTab[dy];
        const bool needUV = is422 || (((dy & 1u) == 0u) && ((dy >> 1) < (dstH >> 1)));
        uint16_t *yr = (uint16_t *)(yPlane + (size_t)dy * yStride);

        if (sy != lastYRow || (needUV && !haveChromaForLastY)) {
            const uint16_t *pRow, *cRow, *nRow;
            k70_row_window_get3(&rw, raw, rawStride, srcW, srcH, sy, &pRow, &cRow, &nRow);
            k70_demosaic_row_fullres_yuv(pRow, cRow, nRow, srcW, sy, bayer, tg, fullRange,
                                         needUV, srcY, srcU, srcV);
            for (uint32_t dx = 0; dx < dstW; dx++) {
                const uint32_t f = uf[dx];
                const uint32_t y8 = (srcY[u0[dx]] * (256u - f) + srcY[u1[dx]] * f + 128u) >> 8;
                outY[dx] = (uint16_t)((y8 << 8) | y8);
            }
            lastYRow = sy;
            haveChromaForLastY = needUV;
        }
        memcpy(yr, outY, (size_t)dstW * sizeof(uint16_t));

        if (needUV) {
            const uint32_t uvRow = is422 ? dy : (dy >> 1);
            uint16_t *uvr = (uint16_t *)(uvPlane + (size_t)uvRow * uvStride);
            if (sy != lastUVRow) {
                for (uint32_t dx = 0; dx < uvW; dx += 2u) {
                    const uint32_t i = u0[dx];
                    const uint32_t u8 = srcU[i], v8 = srcV[i];
                    outUV[dx]      = (uint16_t)((u8 << 8) | u8);
                    outUV[dx + 1u] = (uint16_t)((v8 << 8) | v8);
                }
                lastUVRow = sy;
            }
            memcpy(uvr, outUV, (size_t)uvW * sizeof(uint16_t));
        }
    }

    if (rawHeap) free(rawHeap);
    if (outHeap) free(outHeap);
    if (byteHeap) free(byteHeap);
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

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const K70FullLutCache *lut = k70_get_full_luts(src, dstW, dstH);

    if (lut->turns == 0u || lut->turns == 2u) {
#if K70_DEMOSAIC_HAS_GCD
        if (dstH >= 256u) {
            const size_t nBands = 4u;
            const uint32_t bandH = ((dstH / (uint32_t)nBands) + 1u) & ~1u;
            dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0);
            dispatch_apply(nBands, q, ^(size_t b) {
                uint32_t y0 = (uint32_t)b * bandH;
                if (y0 >= dstH) return;
                uint32_t y1 = (b + 1u == nBands) ? dstH : (y0 + bandH);
                if (y1 > dstH) y1 = dstH;
                k70_nv12_10bit_band(src, &tg, lut, yPlane, yStride, uvPlane, uvStride,
                                    dstW, dstH, is422, fullRange, y0, y1);
            });
            return true;
        }
#endif
        k70_nv12_10bit_band(src, &tg, lut, yPlane, yStride, uvPlane, uvStride,
                            dstW, dstH, is422, fullRange, 0u, dstH);
        return true;
    }

    const uint32_t uvW = dstW & ~1u;
    uint16_t outY[8192], outUV[8192];
    for (uint32_t dy = 0; dy < dstH; dy++) {
        const uint32_t sx = (lut->turns == 1u) ? (src->width - 1u - (lut->vTab[dy] & ~1u)) : (lut->vTab[dy] & ~1u);
        const uint32_t qx = sx >> 1;
        const bool needUV = is422 || (((dy & 1u) == 0u) && ((dy >> 1) < (dstH >> 1)));
        for (uint32_t dx = 0; dx < dstW; dx++) {
            const uint32_t sy = (lut->turns == 1u) ? lut->uIdx0[dx] : (src->height - 1u - lut->uIdx0[dx]);
            uint16_t rr, gg, bb;
            k70_raw10_quad(src->data, src->stride, qx, sy >> 1, src->bayerOrder, &rr, &gg, &bb);
            const int R = tg.lutR[rr], G = tg.lutG[gg], B = tg.lutB[bb];
            const uint8_t y8 = fullRange
                ? k70_clamp8((77 * R + 150 * G + 29 * B + 128) >> 8)
                : k70_clamp8(16 + ((47 * R + 157 * G + 16 * B + 128) >> 8));
            outY[dx] = (uint16_t)(((uint32_t)y8 << 8) | y8);
            if (needUV && (dx & 1u) == 0u && dx < uvW) {
                const uint8_t u8 = fullRange
                    ? k70_clamp8(((-43 * R - 85 * G + 128 * B + 128) >> 8) + 128)
                    : k70_clamp8(((-26 * R - 87 * G + 112 * B + 128) >> 8) + 128);
                const uint8_t v8 = fullRange
                    ? k70_clamp8(((128 * R - 107 * G - 21 * B + 128) >> 8) + 128)
                    : k70_clamp8(((112 * R - 102 * G - 10 * B + 128) >> 8) + 128);
                outUV[dx]      = (uint16_t)(((uint32_t)u8 << 8) | u8);
                outUV[dx + 1u] = (uint16_t)(((uint32_t)v8 << 8) | v8);
            }
        }
        memcpy(yPlane + (size_t)dy * yStride, outY, (size_t)dstW * sizeof(uint16_t));
        if (needUV) memcpy(uvPlane + (size_t)(is422 ? dy : (dy >> 1)) * uvStride, outUV, (size_t)uvW * sizeof(uint16_t));
    }
    return true;
}

static inline bool k70_raw10_to_bgra(const K70RawFrameDesc *src, uint8_t *bgra, size_t stride,
                                     uint32_t dstW, uint32_t dstH) {
    if (!k70_valid_raw(src) || !bgra || dstW < 2u || dstH < 2u || dstW > 8192u || dstH > 8192u ||
        stride < (size_t)dstW * 4u)
        return false;

    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const K70FullLutCache *lut = k70_get_full_luts(src, dstW, dstH);

    uint16_t *rawHeap = (uint16_t *)malloc((size_t)src->width * 3u * sizeof(uint16_t));
    uint8_t  *rgbHeap = (uint8_t *)malloc((size_t)src->width * 3u + (size_t)dstW * 4u);
    if (!rawHeap || !rgbHeap) { free(rawHeap); free(rgbHeap); return false; }
    K70RowWindow rw = { { rawHeap, rawHeap + src->width, rawHeap + (size_t)src->width * 2u },
                        { UINT32_MAX, UINT32_MAX, UINT32_MAX } };
    uint8_t *srcR = rgbHeap, *srcG = srcR + src->width, *srcB = srcG + src->width;
    uint8_t *outRow = srcB + src->width;
    uint32_t lastRow = UINT32_MAX;

    for (uint32_t dy = 0; dy < dstH; dy++) {
        const uint32_t sy = lut->vTab[dy];
        if (sy != lastRow) {
            const uint16_t *pRow, *cRow, *nRow;
            k70_row_window_get3(&rw, src->data, src->stride, src->width, src->height, sy, &pRow, &cRow, &nRow);
            k70_demosaic_row_fullres_rgb(pRow, cRow, nRow, src->width, sy, src->bayerOrder & 3u, &tg, srcR, srcG, srcB);
            for (uint32_t dx = 0; dx < dstW; dx++) {
                const uint32_t i0 = lut->uIdx0[dx], i1 = lut->uIdx1[dx], f = lut->uFrac[dx], mf = 256u - f;
                outRow[dx * 4u + 0u] = (uint8_t)((srcB[i0] * mf + srcB[i1] * f + 128u) >> 8);
                outRow[dx * 4u + 1u] = (uint8_t)((srcG[i0] * mf + srcG[i1] * f + 128u) >> 8);
                outRow[dx * 4u + 2u] = (uint8_t)((srcR[i0] * mf + srcR[i1] * f + 128u) >> 8);
                outRow[dx * 4u + 3u] = 0xFFu;
            }
            lastRow = sy;
        }
        memcpy(bgra + (size_t)dy * stride, outRow, (size_t)dstW * 4u);
    }
    free(rawHeap);
    free(rgbHeap);
    return true;
}
