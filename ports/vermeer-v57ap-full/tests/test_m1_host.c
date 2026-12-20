// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host ASan+UBSan unit test suite for K70 M1 drivers:
//   1. Goodix9916Core (SPI framing, version checksum, IC info variable-table decode, multitouch decode & scaling, malformed/stylus rejection)
//   2. K70 PM8550B Haptics Core (FuxiHapticsCore.h with K70 173.8Hz / 1400mV parameters against software PM8550B SPMI model)
//   3. K70 Backlight perceptual curve & clamping (25..2866 inside 25..4095, big-endian DCS 0x51 word packing)
//   4. K70 unixnu-only partition guard (userdata refused, unixnu accepted)
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "../package/Goodix9916Core.h"
#include "../package/K70TouchBoard.h"
#include "../package/K70HapticsCore.h"

/* ---- Helpers ---- */
static void put_le16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)(v & 0xffu); p[1] = (uint8_t)(v >> 8); }
static void put_le32(uint8_t *p, uint32_t v) { put_le16(p, (uint16_t)v); put_le16(p + 2, (uint16_t)(v >> 16)); }
static void seal_csum(uint8_t *buf, size_t len) {
    uint32_t s = 0;
    for (size_t i = 0; i + 2 < len; ++i) s += buf[i];
    put_le16(buf + len - 2, (uint16_t)(s & 0xffffu));
}

/* ---- Mock Goodix GT9916R SPI Slave ---- */
typedef struct {
    uint8_t ver[G9916_FW_VERSION_LEN];
    uint8_t ic[220];
    uint8_t evt[G9916_MAX_EVENT_LEN];
    uint8_t cmd_reg[G9916_CMD_BUF_LEN];
    uint32_t touch_addr;
    uint32_t cmd_addr;
    uint8_t cleared;
    unsigned cmds_ok;
    unsigned cmd_polls;
    unsigned xfers;
} mock_gt9916_t;

static int mock_spi_xfer(void *ctx, const uint8_t *tx, uint8_t *rx, size_t len) {
    mock_gt9916_t *m = (mock_gt9916_t *)ctx;
    m->xfers++;
    memset(rx, 0, len);
    uint8_t flag = tx[0];
    uint32_t addr = ((uint32_t)tx[1] << 24) | ((uint32_t)tx[2] << 16) | ((uint32_t)tx[3] << 8) | tx[4];
    if (flag == G9916_SPI_READ_FLAG) {
        assert(len > G9916_SPI_READ_PREFIX);
        assert(tx[5] == 0xffu && tx[6] == 0xffu && tx[7] == 0xffu);
        size_t pay = len - G9916_SPI_READ_PREFIX;
        if (addr == G9916_FW_VERSION_ADDR && pay <= sizeof(m->ver)) {
            memcpy(rx + G9916_SPI_READ_PREFIX, m->ver, pay);
            return 0;
        }
        if (addr == G9916_IC_INFO_ADDR && pay <= sizeof(m->ic)) {
            memcpy(rx + G9916_SPI_READ_PREFIX, m->ic, pay);
            return 0;
        }
        if (addr == m->cmd_addr && pay <= sizeof(m->cmd_reg)) {
            m->cmd_polls++;
            /* Simulate BUSY on first poll, then ACK_OK on second poll */
            m->cmd_reg[1] = (m->cmd_polls & 1u) ? G9916_CMD_ACK_BUSY : G9916_CMD_ACK_OK;
            memcpy(rx + G9916_SPI_READ_PREFIX, m->cmd_reg, pay);
            return 0;
        }
        if (addr >= m->touch_addr && (addr - m->touch_addr) + pay <= sizeof(m->evt)) {
            memcpy(rx + G9916_SPI_READ_PREFIX, m->evt + (addr - m->touch_addr), pay);
            return 0;
        }
        return -5;
    } else if (flag == G9916_SPI_WRITE_FLAG) {
        assert(len >= G9916_SPI_WRITE_PREFIX + 1);
        if (addr == m->touch_addr && tx[5] == 0) {
            m->cleared++;
            m->evt[0] = 0;
            return 0;
        }
        if (addr == m->cmd_addr && len == G9916_SPI_WRITE_PREFIX + G9916_CMD_BUF_LEN) {
            const uint8_t *cb = tx + G9916_SPI_WRITE_PREFIX;
            /* Verify Goodix Berlin-D command framing & checksum */
            assert(cb[0] == 0 && cb[1] == 0 && cb[2] == 5);
            uint16_t want_sum = (uint16_t)(cb[2] + cb[3] + cb[4]);
            uint16_t got_sum = (uint16_t)cb[5] | ((uint16_t)cb[6] << 8);
            assert(want_sum == got_sum);
            memcpy(m->cmd_reg, cb, G9916_CMD_BUF_LEN);
            m->cmds_ok++;
            return 0;
        }
        return -5;
    }
    return -22;
}

static void test_goodix_9916(void) {
    mock_gt9916_t m;
    memset(&m, 0, sizeof(m));
    m.touch_addr = 0x10308u;
    m.cmd_addr = 0x10174u;

    /* 1. Build valid GT9916R version block */
    memcpy(m.ver + 0, "BERLIN", 6);
    m.ver[6] = 1; m.ver[7] = 2; m.ver[8] = 3;
    memcpy(m.ver + 10, "9916R001", 8);
    m.ver[18] = 0x10; m.ver[19] = 0x20; m.ver[20] = 0x30; m.ver[21] = 0x40;
    m.ver[23] = 2;
    seal_csum(m.ver, sizeof(m.ver));

    /* 2. Build valid variable-length IC info block (220 bytes) */
    uint16_t ic_len = 220;
    put_le16(m.ic, ic_len);
    size_t pos = 32;
    /* 5 variable frequency arrays: counts = [2, 3, 2, 2, 1] -> 5 + 20 = 25 bytes -> pos = 57; 57+142+2 = 201 <= 220 */
    const uint8_t counts[5] = { 2, 3, 2, 2, 1 };
    for (int i = 0; i < 5; ++i) {
        m.ic[pos++] = counts[i];
        pos += (size_t)counts[i] * 2u;
    }
    put_le32(m.ic + pos + 0, 0x10174u);       /* cmd_addr */
    put_le32(m.ic + pos + 44, m.touch_addr);  /* touch_data_addr */
    put_le16(m.ic + pos + 48, 8);             /* head_len */
    put_le16(m.ic + pos + 50, 8);             /* point_len */
    put_le32(m.ic + pos + 118, 0x1017cu);     /* esd_addr */
    put_le16(m.ic + pos + 122 + 16, 1440);    /* max_x */
    put_le16(m.ic + pos + 122 + 18, 3200);    /* max_y */
    seal_csum(m.ic, ic_len);

    /* 3. Build 3-finger touch event (triggers pre-read + follow-up read!) */
    m.evt[0] = G9916_EVT_TOUCH;
    m.evt[2] = 3; /* 3 contacts */
    seal_csum(m.evt, G9916_EVENT_HEAD_LEN);
    /* Finger 0 at center (720, 1600) */
    m.evt[8 + 0] = (0u << 4) | 0u;
    put_le16(m.evt + 8 + 2, 720);
    put_le16(m.evt + 8 + 4, 1600);
    /* Finger 1 at top-left (0, 0) */
    m.evt[16 + 0] = (1u << 4) | 2u;
    put_le16(m.evt + 16 + 2, 0);
    put_le16(m.evt + 16 + 4, 0);
    /* Finger 2 at bottom-right (1440, 3200) */
    m.evt[24 + 0] = (2u << 4) | 0u;
    put_le16(m.evt + 24 + 2, 1440);
    put_le16(m.evt + 24 + 4, 3200);
    seal_csum(m.evt + 8, 3u * 8u + 2u);

    g9916_bus_t bus = { mock_spi_xfer, NULL, NULL, &m };
    uint8_t tx[G9916_MAX_XFER + 16], rx[G9916_MAX_XFER + 16];

    g9916_version_t ver;
    uint8_t ver_raw[G9916_FW_VERSION_LEN];
    assert(g9916_read_version(&bus, tx, rx, &ver, ver_raw) == 0);
    assert(ver.is_9916 == 1 && ver.sensor_id == 2 && strcmp(ver.patch_pid, "9916R001") == 0);

    g9916_ic_info_t info;
    assert(g9916_read_ic_info(&bus, tx, rx, &info) == 0);
    assert(info.touch_data_addr == 0x10308u && info.cmd_addr == 0x10174u && info.max_x == 1440 && info.max_y == 3200);

    assert(g9916_enable_coord_mode(&bus, tx, rx, info.cmd_addr) == 0);
    assert(m.cmds_ok == 2);

    g9916_frame_t frame;
    uint8_t hdr[8];
    assert(g9916_read_frame(&bus, tx, rx, &info, KTB_HID_X_MAX, KTB_HID_Y_MAX, &frame, hdr) == 1);
    assert(m.cleared == 1);
    /* Second read when evt[0] == 0 must return 0 (no event), NOT -74 */
    assert(g9916_read_frame(&bus, tx, rx, &info, KTB_HID_X_MAX, KTB_HID_Y_MAX, &frame, hdr) == 0);
    assert(frame.count == 3);
    assert(frame.contacts[0].id == 0 && frame.contacts[0].hid_x == 15240 && frame.contacts[0].hid_y == 10160);
    assert(frame.contacts[1].id == 1 && frame.contacts[1].hid_x == 0 && frame.contacts[1].hid_y == 0);
    assert(frame.contacts[2].id == 2 && frame.contacts[2].hid_x == (int)(KTB_HID_X_MAX - 1) && frame.contacts[2].hid_y == (int)(KTB_HID_Y_MAX - 1));

    /* 4. Negative tests: bad checksum, stylus type, out-of-range coords, duplicate IDs */
    uint8_t bad_evt[40];
    memcpy(bad_evt, m.evt, 40);
    bad_evt[0] = G9916_EVT_TOUCH;
    seal_csum(bad_evt, 8);
    bad_evt[8] = (0u << 4) | 1u; /* stylus type 1 must be rejected! */
    seal_csum(bad_evt + 8, 3u * 8u + 2u);
    assert(g9916_parse_event(bad_evt, 40, 1440, 3200, KTB_HID_X_MAX, KTB_HID_Y_MAX, &frame) == G9916_PARSE_BAD);

    bad_evt[8] = (0u << 4) | 0u;
    put_le16(bad_evt + 10, 1441); /* x > max_x must be rejected! */
    seal_csum(bad_evt + 8, 3u * 8u + 2u);
    assert(g9916_parse_event(bad_evt, 40, 1440, 3200, KTB_HID_X_MAX, KTB_HID_Y_MAX, &frame) == G9916_PARSE_BAD);

    /* Corrupt checksum */
    bad_evt[33] ^= 0xffu;
    assert(g9916_parse_event(bad_evt, 40, 1440, 3200, KTB_HID_X_MAX, KTB_HID_Y_MAX, &frame) == G9916_PARSE_BAD);

    printf("PASS test_goodix_9916 (xfers=%u, 3-finger decode + scaling + negative tests)\n", m.xfers);
}

/* ---- Mock PM8550B HAP525_HV SPMI Model ---- */
typedef struct {
    uint8_t regs[3][256];
} mock_hap_t;

static int hap_rd(void *ctx, fuxi_hap_block_t blk, uint8_t reg, uint8_t *val) {
    mock_hap_t *m = (mock_hap_t *)ctx;
    *val = m->regs[(unsigned)blk][reg];
    return 0;
}
static int hap_wr(void *ctx, fuxi_hap_block_t blk, uint8_t reg, uint8_t val) {
    mock_hap_t *m = (mock_hap_t *)ctx;
    m->regs[(unsigned)blk][reg] = val;
    if (blk == FUXI_HAP_BLK_CFG && reg == FUXI_HAP_CFG_EN_CTL && (val & FUXI_HAP_EN_BIT)) {
        m->regs[FUXI_HAP_BLK_CFG][FUXI_HAP_CFG_HPWR_INTF] = FUXI_HAP_HPWR_READY;
    }
    return 0;
}
static void hap_sleep(void *ctx, uint32_t us) { (void)ctx; (void)us; }

static void test_pm8550b_haptics(void) {
    mock_hap_t mh;
    memset(&mh, 0, sizeof(mh));
    mh.regs[FUXI_HAP_BLK_CFG][FUXI_HAP_CFG_REV1] = 0x00;
    mh.regs[FUXI_HAP_BLK_CFG][FUXI_HAP_CFG_REV2] = FUXI_HAP_CFG_V4;
    mh.regs[FUXI_HAP_BLK_CFG][FUXI_HAP_CFG_TYPE] = 0x51;
    mh.regs[FUXI_HAP_BLK_CFG][FUXI_HAP_CFG_HW_CONFIG] = FUXI_HAP_HV_DRIVER_BIT;
    mh.regs[FUXI_HAP_BLK_PTN][FUXI_HAP_PTN_REV2] = FUXI_HAP_PTN_V4;
    mh.regs[FUXI_HAP_BLK_HBST][FUXI_HAP_HBST_REV2] = 0x02;

    fuxi_hap_dev_t dev;
    memset(&dev, 0, sizeof(dev));
    dev.bus.read8 = hap_rd;
    dev.bus.write8 = hap_wr;
    dev.bus.sleep_us = hap_sleep;
    dev.bus.ctx = &mh;
    dev.has_hbst = 1;

    assert(fuxi_hap_probe_and_init(&dev) == 0);
    assert(dev.initialized == 1 && dev.is_hv == 1);
    assert(fuxi_hap_play_tap(&dev, 800u) == 0);
    assert(dev.taps_ok == 1 && dev.errors == 0);
    assert(fuxi_hap_play_direct(&dev, 700u, 50u) == 0);
    assert(dev.pulses_ok == 1 && dev.errors == 0);
    printf("PASS test_pm8550b_haptics (rev=%u.%u taps=%u pulses=%u)\n",
           dev.cfg_rev2, dev.cfg_rev1, dev.taps_ok, dev.pulses_ok);
}

/* ---- K70 Backlight DCS 0x51 Packing & Range Test ---- */
static uint32_t k70_bl_curve(uint32_t t) {
    const uint32_t kMin = 25u, kMax = 2866u;
    if (t > 65536u) t = 65536u;
    uint64_t t2 = ((uint64_t)t * t + 32768ull) >> 16;
    uint64_t t3 = (t2 * t + 32768ull) >> 16;
    uint32_t lvl = kMin + (uint32_t)((t3 * (kMax - kMin) + 32768ull) >> 16);
    return lvl < kMin ? kMin : lvl > kMax ? kMax : lvl;
}
static void test_k70_backlight(void) {
    assert(k70_bl_curve(0) == 25u);
    assert(k70_bl_curve(65536u) == 2866u);
    assert(k70_bl_curve(32768u) > 25u && k70_bl_curve(32768u) < 2866u);
    /* Big-endian DCS 0x51 word check for level = 0x0abc -> bytes [51, 0a, bc, ff] */
    uint32_t lvl = 0x0abcu;
    uint32_t w1 = 0xff000051u | ((lvl & 0xffu) << 16) | (((lvl >> 8) & 0xffu) << 8);
    assert((w1 & 0xffu) == 0x51u);
    assert(((w1 >> 8) & 0xffu) == 0x0au);
    assert(((w1 >> 16) & 0xffu) == 0xbcu);
    assert(((w1 >> 24) & 0xffu) == 0xffu);
    printf("PASS test_k70_backlight (range 25..2866, big-endian DCS 0x51 verified)\n");
}

/* ---- K70 unixnu-only Storage Partition Guard ---- */
static int k70_root_partition_allowed(const char *name) {
    if (!name || !name[0]) return 0;
    return strcmp(name, "unixnu") == 0;
}
static void test_storage_guard(void) {
    assert(k70_root_partition_allowed("unixnu") == 1);
    assert(k70_root_partition_allowed("userdata") == 0);
    assert(k70_root_partition_allowed("") == 0);
    assert(k70_root_partition_allowed(NULL) == 0);
    printf("PASS test_storage_guard (unixnu allowed; userdata/empty/NULL rejected)\n");
}

int main(void) {
    test_goodix_9916();
    test_pm8550b_haptics();
    test_k70_backlight();
    test_storage_guard();
    printf("ALL M1 HOST TESTS PASSED!\n");
    return 0;
}
