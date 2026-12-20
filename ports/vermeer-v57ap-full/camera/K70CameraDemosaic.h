// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fast, zero-fallback MIPI CSI-2 RAW10 -> NV12 / BGRA converter for real sensor
// frames in ISP.mediacapture. Never generates synthetic colors or test bars;
// returns 0 on invalid geometry or missing source.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include <math.h>
#include "K70CameraShm.h"

typedef struct K70RawFrameDesc {
    const uint8_t *data;
    size_t   dataBytes;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t bayerOrder; /* K70CamBayer */
    uint32_t blackLevel; /* 10-bit black pedestal, typically 64 */
    uint8_t  quarterTurns; /* 0, 1 (90 CW), 2 (180), 3 (270 CW) */
    bool     mirrorX;
} K70RawFrameDesc;

static inline uint16_t k70_raw10_at(const uint8_t *row, uint32_t x) {
    const uint32_t g = (x >> 2) * 5u;
    const uint32_t k = x & 3u;
    return (uint16_t)(((uint32_t)row[g + k] << 2) | ((row[g + 4] >> (2u * k)) & 3u));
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

typedef struct K70ToneGains {
    uint32_t gainR, gainG, gainB; /* Q12 fixed point */
    uint32_t black;
    uint32_t meanG;
    uint8_t  lut[1024]; /* 10-bit linear -> 8-bit sRGB */
} K70ToneGains;

static inline void k70_init_srgb_lut(uint8_t lut[1024]) {
    static uint8_t cached[1024];
    static int ready = 0;
    if (!__atomic_load_n(&ready, __ATOMIC_ACQUIRE)) {
        for (uint32_t i = 0; i < 1024; i++) {
            double x = (double)i / 1023.0;
            double y = (x <= 0.0031308) ? (12.92 * x) : (1.055 * pow(x, 1.0 / 2.4) - 0.055);
            int v = (int)(y * 255.0 + 0.5);
            if (v < 0) v = 0;
            if (v > 255) v = 255;
            cached[i] = (uint8_t)v;
        }
        __atomic_store_n(&ready, 1, __ATOMIC_RELEASE);
    }
    for (uint32_t i = 0; i < 1024; i++) lut[i] = cached[i];
}

static inline void k70_estimate_gains(const K70RawFrameDesc *src, K70ToneGains *tg) {
    const uint32_t qw = src->width >> 1;
    const uint32_t qh = src->height >> 1;
    const uint32_t blk = src->blackLevel < 512 ? src->blackLevel : 64u;
    const uint32_t sx = qw > 32 ? qw / 32 : 1;
    const uint32_t sy = qh > 24 ? qh / 24 : 1;
    uint64_t sr = 0, sg = 0, sb = 0, cnt = 0;
    for (uint32_t y = sy / 2; y < qh; y += sy) {
        for (uint32_t x = sx / 2; x < qw; x += sx) {
            uint16_t r, g, b;
            k70_raw10_quad(src->data, src->stride, x, y, src->bayerOrder, &r, &g, &b);
            sr += r > blk ? (uint32_t)(r - blk) : 0u;
            sg += g > blk ? (uint32_t)(g - blk) : 0u;
            sb += b > blk ? (uint32_t)(b - blk) : 0u;
            ++cnt;
        }
    }
    if (!cnt) cnt = 1;
    uint32_t mr = (uint32_t)(sr / cnt);
    uint32_t mg = (uint32_t)(sg / cnt);
    uint32_t mb = (uint32_t)(sb / cnt);
    tg->black = blk;
    tg->meanG = mg;
    /* Only apply gentle digital exposure boost when real signal is present (> 4 LSB above black).
     * Never stretch pure black read noise into bright gray. */
    uint32_t baseGain = 4096u; /* 1.0x */
    if (mg >= 6u && mg < 220u) {
        baseGain = (220u * 4096u) / mg;
        if (baseGain > 16384u) baseGain = 16384u; /* cap at 4.0x */
    }
    /* Gray-world AWB clamped to [0.75x, 2.5x] when signal is above noise floor. */
    uint32_t wbR = 4096u, wbB = 4096u;
    if (mg >= 8u && mr >= 4u && mb >= 4u) {
        wbR = (mg * 4096u) / mr;
        wbB = (mg * 4096u) / mb;
        if (wbR < 3072u) wbR = 3072u;
        if (wbR > 10240u) wbR = 10240u;
        if (wbB < 3072u) wbB = 3072u;
        if (wbB > 10240u) wbB = 10240u;
    }
    tg->gainG = baseGain;
    tg->gainR = (uint32_t)(((uint64_t)baseGain * wbR) >> 12);
    tg->gainB = (uint32_t)(((uint64_t)baseGain * wbB) >> 12);
    k70_init_srgb_lut(tg->lut);
}

static inline bool k70_valid_raw(const K70RawFrameDesc *s) {
    if (!s || !s->data || s->width < 64 || s->height < 64 || (s->width & 3u) || (s->height & 1u))
        return false;
    const size_t minRow = ((size_t)s->width * 10u) / 8u;
    if (s->stride < minRow || (size_t)s->stride * s->height > s->dataBytes)
        return false;
    return true;
}

static inline void k70_map_quad(uint32_t dx, uint32_t dy, uint32_t dw, uint32_t dh,
                                uint32_t qw, uint32_t qh, uint8_t turns, bool mirrorX,
                                uint32_t *outQx, uint32_t *outQy) {
    /* Oriented logical source quad dimensions */
    const uint32_t ow = (turns & 1u) ? qh : qw;
    const uint32_t oh = (turns & 1u) ? qw : qh;
    /* Aspect-preserving center crop */
    uint32_t cropW = ow, cropH = oh, offX = 0, offY = 0;
    if ((uint64_t)ow * dh > (uint64_t)dw * oh) {
        cropW = (uint32_t)(((uint64_t)oh * dw) / dh);
        if (cropW < 1) cropW = 1;
        offX = (ow - cropW) >> 1;
    } else if ((uint64_t)ow * dh < (uint64_t)dw * oh) {
        cropH = (uint32_t)(((uint64_t)ow * dh) / dw);
        if (cropH < 1) cropH = 1;
        offY = (oh - cropH) >> 1;
    }
    uint32_t u = offX + (uint32_t)(((uint64_t)dx * cropW) / dw);
    uint32_t v = offY + (uint32_t)(((uint64_t)dy * cropH) / dh);
    if (u >= ow) u = ow - 1;
    if (v >= oh) v = oh - 1;
    if (mirrorX) u = ow - 1 - u;
    uint32_t sx, sy;
    switch (turns & 3u) {
        case 1: sx = v; sy = qh - 1 - u; break;
        case 2: sx = qw - 1 - u; sy = qh - 1 - v; break;
        case 3: sx = qw - 1 - v; sy = u; break;
        default: sx = u; sy = v; break;
    }
    *outQx = sx;
    *outQy = sy;
}

static inline void k70_sample_rgb8(const K70RawFrameDesc *src, const K70ToneGains *tg,
                                   uint32_t qx, uint32_t qy,
                                   uint8_t *oR, uint8_t *oG, uint8_t *oB) {
    uint16_t rr, gg, bb;
    k70_raw10_quad(src->data, src->stride, qx, qy, src->bayerOrder, &rr, &gg, &bb);
    uint32_t r = rr > tg->black ? (uint32_t)(rr - tg->black) : 0u;
    uint32_t g = gg > tg->black ? (uint32_t)(gg - tg->black) : 0u;
    uint32_t b = bb > tg->black ? (uint32_t)(bb - tg->black) : 0u;
    r = (r * tg->gainR) >> 12; if (r > 1023u) r = 1023u;
    g = (g * tg->gainG) >> 12; if (g > 1023u) g = 1023u;
    b = (b * tg->gainB) >> 12; if (b > 1023u) b = 1023u;
    *oR = tg->lut[r];
    *oG = tg->lut[g];
    *oB = tg->lut[b];
}

static inline bool k70_raw10_to_nv12(const K70RawFrameDesc *src,
                                     uint8_t *yPlane, size_t yStride,
                                     uint8_t *uvPlane, size_t uvStride,
                                     uint32_t dstW, uint32_t dstH) {
    if (!k70_valid_raw(src) || !yPlane || !uvPlane || dstW < 2 || dstH < 2 ||
        yStride < dstW || uvStride < (dstW & ~1u)) return false;
    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const uint32_t qw = src->width >> 1, qh = src->height >> 1;
    for (uint32_t dy = 0; dy < dstH; dy++) {
        uint8_t *yr = yPlane + (size_t)dy * yStride;
        uint8_t *uvr = ((dy & 1u) == 0 && (dy / 2) < (dstH / 2)) ? (uvPlane + (size_t)(dy >> 1) * uvStride) : NULL;
        for (uint32_t dx = 0; dx < dstW; dx++) {
            uint32_t qx, qy;
            k70_map_quad(dx, dy, dstW, dstH, qw, qh, src->quarterTurns, src->mirrorX, &qx, &qy);
            uint8_t R, G, B;
            k70_sample_rgb8(src, &tg, qx, qy, &R, &G, &B);
            /* BT.601 full-range ('420f') */
            int Y = (77 * R + 150 * G + 29 * B + 128) >> 8;
            yr[dx] = (uint8_t)(Y < 0 ? 0 : Y > 255 ? 255 : Y);
            if (uvr && (dx & 1u) == 0 && dx + 1 < dstW) {
                int U = ((-43 * R - 85 * G + 128 * B + 128) >> 8) + 128;
                int V = ((128 * R - 107 * G - 21 * B + 128) >> 8) + 128;
                uvr[dx]     = (uint8_t)(U < 0 ? 0 : U > 255 ? 255 : U);
                uvr[dx + 1] = (uint8_t)(V < 0 ? 0 : V > 255 ? 255 : V);
            }
        }
    }
    return true;
}

static inline bool k70_raw10_to_bgra(const K70RawFrameDesc *src,
                                     uint8_t *base, size_t stride,
                                     uint32_t dstW, uint32_t dstH) {
    if (!k70_valid_raw(src) || !base || !dstW || !dstH || stride < (size_t)dstW * 4u)
        return false;
    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const uint32_t qw = src->width >> 1, qh = src->height >> 1;
    for (uint32_t dy = 0; dy < dstH; dy++) {
        uint8_t *row = base + (size_t)dy * stride;
        for (uint32_t dx = 0; dx < dstW; dx++) {
            uint32_t qx, qy;
            k70_map_quad(dx, dy, dstW, dstH, qw, qh, src->quarterTurns, src->mirrorX, &qx, &qy);
            uint8_t R, G, B;
            k70_sample_rgb8(src, &tg, qx, qy, &R, &G, &B);
            row[dx * 4 + 0] = B;
            row[dx * 4 + 1] = G;
            row[dx * 4 + 2] = R;
            row[dx * 4 + 3] = 255u;
        }
    }
    return true;
}

static inline bool k70_raw10_to_nv12_10bit(const K70RawFrameDesc *src,
                                           uint8_t *yPlane, size_t yStride,
                                           uint8_t *uvPlane, size_t uvStride,
                                           uint32_t dstW, uint32_t dstH, bool is422) {
    if (!k70_valid_raw(src) || !yPlane || !uvPlane || dstW < 2 || dstH < 2 ||
        yStride < (size_t)dstW * 2u || uvStride < (size_t)(dstW & ~1u) * 2u) return false;
    K70ToneGains tg;
    k70_estimate_gains(src, &tg);
    const uint32_t qw = src->width >> 1, qh = src->height >> 1;
    for (uint32_t dy = 0; dy < dstH; dy++) {
        uint16_t *yr = (uint16_t *)(yPlane + (size_t)dy * yStride);
        const bool writeUv = is422 || ((dy & 1u) == 0 && (dy >> 1) < (dstH >> 1));
        uint16_t *uvr = writeUv ? (uint16_t *)(uvPlane + (size_t)(is422 ? dy : (dy >> 1)) * uvStride) : NULL;
        for (uint32_t dx = 0; dx < dstW; dx++) {
            uint32_t qx, qy;
            k70_map_quad(dx, dy, dstW, dstH, qw, qh, src->quarterTurns, src->mirrorX, &qx, &qy);
            uint8_t R, G, B;
            k70_sample_rgb8(src, &tg, qx, qy, &R, &G, &B);
            int Y = (77 * R + 150 * G + 29 * B + 128) >> 8;
            if (Y < 0) Y = 0; if (Y > 255) Y = 255;
            yr[dx] = (uint16_t)((Y << 8) | Y);
            if (uvr && (dx & 1u) == 0 && dx + 1 < dstW) {
                int U = ((-43 * R - 85 * G + 128 * B + 128) >> 8) + 128;
                int V = ((128 * R - 107 * G - 21 * B + 128) >> 8) + 128;
                if (U < 0) U = 0; if (U > 255) U = 255;
                if (V < 0) V = 0; if (V > 255) V = 255;
                uvr[dx]     = (uint16_t)((U << 8) | U);
                uvr[dx + 1] = (uint16_t)((V << 8) | V);
            }
        }
    }
    return true;
}
