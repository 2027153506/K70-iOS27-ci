// SPDX-License-Identifier: BSD-2-Clause-Patent
// Shared ABI between kernel AppleCameraUserClient and ISP.mediacapture.
// Read-only from userspace; DMA never writes directly into the staging buffer.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define K70_CAM_SHM_MAGIC   0x4B373043u /* 'K70C' */
#define K70_CAM_SHM_VERSION 1u
#define K70_CAM_HDR_BYTES   4096u
#define K70_CAM_BUF_BYTES   (12u * 1024u * 1024u) /* fits 3280x2464 RAW10 (10.13 MB) & 2304x1728 (4.98 MB) */

enum K70CamState {
    K70_CAM_STATE_IDLE      = 0,
    K70_CAM_STATE_STARTING  = 1,
    K70_CAM_STATE_STREAMING = 2,
    K70_CAM_STATE_STOPPING  = 3,
    K70_CAM_STATE_ERROR     = 4,
};

enum K70CamFormat {
    K70_CAM_FMT_NONE      = 0,
    K70_CAM_FMT_RAW10_CSI = 1, /* MIPI CSI-2 packed RAW10, 4 px per 5 bytes */
};

enum K70CamBayer {
    K70_CAM_BAYER_RGGB = 0,
    K70_CAM_BAYER_GRBG = 1,
    K70_CAM_BAYER_GBRG = 2,
    K70_CAM_BAYER_BGGR = 3,
};

enum K70CamSelector {
    K70_CAM_SEL_START_STREAM  = 0, /* in: [slot] (2=IMX355 ultra, 1=OV16A1Q front), out: [] */
    K70_CAM_SEL_STOP_STREAM   = 1, /* in: [], out: [] */
    K70_CAM_SEL_ACQUIRE_FRAME = 2, /* in: [lastSeq], out: [seq, slot, w, h, stride, bayer, black, crcOk, sofTicks] */
    K70_CAM_SEL_GET_STATUS    = 3, /* in: [], out: [state, activeSlot, seq, lastErr, sensorMask] */
};

enum K70CamMemType {
    K70_CAM_MEM_HEADER = 0,
    K70_CAM_MEM_FRAME  = 1,
};

struct K70CamShmHeader {
    uint32_t magic;
    uint32_t version;
    uint32_t state;
    uint32_t activeSlot;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t format;
    uint32_t bayerOrder;
    uint32_t blackLevel;
    uint32_t frameBytes;
    uint32_t crcOk;
    uint64_t seq;
    uint64_t sofTicks;
    uint64_t hostNs;
    uint32_t pktCount;
    uint32_t mean[4];
    int32_t  lastErr;
    uint32_t sensorMask;
};

#ifdef __cplusplus
}
#endif
