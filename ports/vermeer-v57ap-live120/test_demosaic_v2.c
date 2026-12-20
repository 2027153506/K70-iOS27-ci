// Host unit test + ASan/UBSan + speed benchmark for K70CameraDemosaicV2.h
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "K70CameraDemosaicV2.h"

static void pack_raw10_pixel(uint8_t *row, uint32_t x, uint16_t val10) {
    const uint32_t grp = (x >> 2) * 5u;
    const uint32_t k = x & 3u;
    row[grp + k] = (uint8_t)((val10 >> 2) & 0xffu);
    row[grp + 4] = (uint8_t)((row[grp + 4] & ~(3u << (2u * k))) | ((val10 & 3u) << (2u * k)));
}

static void fill_rggb_gradient(uint8_t *buf, uint32_t w, uint32_t h, uint32_t stride, uint32_t bayer) {
    memset(buf, 0, (size_t)stride * h);
    for (uint32_t y = 0; y < h; y++) {
        uint8_t *row = buf + (size_t)y * stride;
        for (uint32_t x = 0; x < w; x++) {
            uint16_t rVal = (uint16_t)(64u + ((x * 500u) / w));
            uint16_t gVal = (uint16_t)(64u + ((y * 500u) / h));
            uint16_t bVal = (uint16_t)(64u + 250u);
            int p = ((y & 1u) << 1) | (x & 1u);
            uint16_t v = gVal;
            switch (bayer) {
                case K70_CAM_BAYER_RGGB: v = (p == 0) ? rVal : (p == 3) ? bVal : gVal; break;
                case K70_CAM_BAYER_GRBG: v = (p == 1) ? rVal : (p == 2) ? bVal : gVal; break;
                case K70_CAM_BAYER_GBRG: v = (p == 2) ? rVal : (p == 1) ? bVal : gVal; break;
                case K70_CAM_BAYER_BGGR: v = (p == 3) ? rVal : (p == 0) ? bVal : gVal; break;
            }
            pack_raw10_pixel(row, x, v);
        }
    }
}

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6;
}

int main(void) {
    /* 1. Invalid inputs MUST fail cleanly (zero fallback) */
    uint8_t tiny[64] = {0};
    K70RawFrameDesc bad = { NULL, 0, 3280, 2464, 4112, K70_CAM_BAYER_RGGB, 64, 0, false };
    assert(!k70_raw10_to_nv12(&bad, tiny, 8, tiny, 8, 8, 8));
    bad.data = tiny; bad.dataBytes = sizeof(tiny);
    assert(!k70_raw10_to_nv12(&bad, tiny, 8, tiny, 8, 8, 8));
    assert(!k70_raw10_to_bgra(&bad, tiny, 32, 8, 8));
    assert(!k70_raw10_to_nv12_10bit(&bad, tiny, 16, tiny, 16, 8, 8, false));

    /* 2. Full IMX355 3280x2464 RAW10 (stride 4112) functional + color + rotation tests */
    const uint32_t W = 3280, H = 2464, S = 4112;
    const size_t rawSz = (size_t)S * H;
    uint8_t *raw = (uint8_t *)malloc(rawSz);
    assert(raw != NULL);

    uint8_t *yBuf = (uint8_t *)malloc(1920u * 1080u * 2u);
    uint8_t *uvBuf = (uint8_t *)malloc(1920u * 1080u * 2u);
    uint8_t *bgra = (uint8_t *)malloc(1440u * 1080u * 4u);
    assert(yBuf && uvBuf && bgra);

    for (uint32_t bayer = 0; bayer < 4; bayer++) {
        k70_awb_reset();
        fill_rggb_gradient(raw, W, H, S, bayer);
        K70RawFrameDesc d = { raw, rawSz, W, H, S, bayer, 64, 0, false };
        assert(k70_raw10_to_bgra(&d, bgra, 640u * 4u, 640, 480));
        /* Left-to-right gradient in R, top-to-bottom gradient in G */
        uint8_t rLeft  = bgra[(240u * 640u + 20u) * 4u + 2u];
        uint8_t rRight = bgra[(240u * 640u + 620u) * 4u + 2u];
        uint8_t gTop   = bgra[(20u * 640u + 320u) * 4u + 1u];
        uint8_t gBot   = bgra[(460u * 640u + 320u) * 4u + 1u];
        assert(rRight > rLeft + 60u);
        assert(gBot > gTop + 60u);
        assert(bgra[3] == 255u);
    }

    /* 3. Test all 4 rotations + mirror + NV12 full/video + 10-bit 420/422 */
    k70_awb_reset();
    fill_rggb_gradient(raw, W, H, S, K70_CAM_BAYER_RGGB);
    for (uint8_t turns = 0; turns < 4; turns++) {
        for (int mir = 0; mir < 2; mir++) {
            K70RawFrameDesc d = { raw, rawSz, W, H, S, K70_CAM_BAYER_RGGB, 64, turns, mir != 0 };
            assert(k70_raw10_to_nv12_ex(&d, yBuf, 640, uvBuf, 640, 640, 480, true));
            assert(k70_raw10_to_nv12_ex(&d, yBuf, 640, uvBuf, 640, 640, 480, false));
            assert(k70_raw10_to_nv12_10bit_ex(&d, yBuf, 640 * 2, uvBuf, 640 * 2, 640, 480, false, true));
            assert(k70_raw10_to_nv12_10bit_ex(&d, yBuf, 640 * 2, uvBuf, 640 * 2, 640, 480, true, false));
            assert(k70_raw10_to_bgra(&d, bgra, 640 * 4, 640, 480));
        }
    }

    /* 4. Benchmark 3280x2464 RAW10 -> 1440x1080 NV12 (typical Camera.app 4:3 viewfinder) */
    K70RawFrameDesc d0 = { raw, rawSz, W, H, S, K70_CAM_BAYER_RGGB, 64, 0, false };
    const int iters = 10;
    double t0 = now_ms();
    for (int i = 0; i < iters; i++) {
        assert(k70_raw10_to_nv12(&d0, yBuf, 1440, uvBuf, 1440, 1440, 1080));
    }
    double ms1440 = (now_ms() - t0) / iters;

    /* 5. Still capture 3280x2464 -> 4224x3024 NV12 */
    uint8_t *stillY = (uint8_t *)malloc(4224u * 3024u);
    uint8_t *stillUV = (uint8_t *)malloc(4224u * 1512u);
    assert(stillY && stillUV);
    double ts0 = now_ms();
    assert(k70_raw10_to_nv12(&d0, stillY, 4224, stillUV, 4224, 4224, 3024));
    double msStill = now_ms() - ts0;

    printf("PASS K70CameraDemosaicV2: 1440x1080=%.2f ms/frame, 4224x3024_still=%.2f ms\n", ms1440, msStill);
    free(stillY); free(stillUV); free(bgra); free(uvBuf); free(yBuf); free(raw);
    return 0;
}
