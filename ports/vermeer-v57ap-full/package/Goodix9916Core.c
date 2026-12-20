// SPDX-License-Identifier: BSD-2-Clause-Patent
// Freestanding Goodix GT9916R (Berlin-D) SPI protocol & multitouch parser for Redmi K70 (vermeer).
#include "Goodix9916Core.h"
#include <string.h>

static uint16_t rd_le16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t rd_le32(const uint8_t *p) {
    return (uint32_t)rd_le16(p) | ((uint32_t)rd_le16(p + 2) << 16);
}

int g9916_checksum_ok(const uint8_t *buf, size_t len) {
    if (!buf || len < 2u) return 0;
    uint32_t sum = 0;
    for (size_t i = 0; i + 2u < len; ++i) sum += buf[i];
    return (sum & 0xffffu) == rd_le16(buf + len - 2u);
}

int g9916_is_risk_data(const uint8_t *buf, size_t len) {
    if (!buf || len == 0u) return 1;
    uint8_t first = buf[0];
    if (first != 0x00u && first != 0xffu) return 0;
    for (size_t i = 1u; i < len; ++i) {
        if (buf[i] != first) return 0;
    }
    return 1;
}

int g9916_decode_version(const uint8_t *buf, size_t len, g9916_version_t *out) {
    if (!buf || !out || len < G9916_FW_VERSION_LEN) return -22;
    if (g9916_is_risk_data(buf, G9916_FW_VERSION_LEN)) return -5;
    if (!g9916_checksum_ok(buf, G9916_FW_VERSION_LEN)) return -74;
    memset(out, 0, sizeof(*out));
    memcpy(out->rom_pid, buf + 0, 6);
    out->rom_pid[6] = '\0';
    memcpy(out->rom_vid, buf + 6, 3);
    memcpy(out->patch_pid, buf + 10, 8);
    out->patch_pid[8] = '\0';
    memcpy(out->patch_vid, buf + 18, 4);
    out->sensor_id = buf[23];
    out->is_9916 = (buf[10] == '9' && buf[11] == '9' && buf[12] == '1' && buf[13] == '6') ? 1 : 0;
    return 0;
}

int g9916_decode_ic_info(const uint8_t *buf, size_t len, g9916_ic_info_t *out) {
    if (!buf || !out || len < G9916_IC_INFO_MIN_LEN || len > G9916_IC_INFO_MAX_LEN) return -22;
    uint16_t decl_len = rd_le16(buf);
    if (decl_len != len) return -22;
    if (g9916_is_risk_data(buf, len)) return -5;
    if (!g9916_checksum_ok(buf, len)) return -74;

    /* Layout verified against goodix_brl_hw.c convert_ic_info() & vermeer_goodix_info.h:
     *   [0..1]   length (2B)
     *   [2..17]  ic_info_version (16B)
     *   [18..27] ic_info_feature (10B)
     *   [28..31] ic_info_param fixed prefix: drv_num, sen_num, button_num, force_num (4B)
     *   Then 5 variable-length u16 arrays: active_scan_rate, mutual_freq, self_tx_freq, self_rx_freq, stylus_freq.
     *   Then 122-byte misc block + 20-byte other block. */
    size_t pos = 2u + 16u + 10u + 4u;
    static const unsigned kLimits[5] = { 5u, 10u, 10u, 10u, 8u };
    for (unsigned i = 0; i < 5u; ++i) {
        if (pos >= len - 2u) return -22;
        unsigned count = buf[pos++];
        if (count > kLimits[i] || count > (len - 2u - pos) / 2u) return -22;
        pos += (size_t)count * 2u;
    }
    if (pos > len - 2u || (len - 2u - pos) < 142u) return -22;

    /* Inside misc block (offset from pos):
     *   +0   cmd_addr (u32)
     *   +44  touch_data_addr (u32)
     *   +48  touch_data_head_len (u16, expected 8)
     *   +50  point_struct_len (u16, expected 8)
     *   +118 esd_addr (u32)
     * Inside other block (offset from pos + 122):
     *   +16  screen_max_x (u16)
     *   +18  screen_max_y (u16)
     *   +12  touch_num (u8, optional — clamp to G9916_MAX_CONTACTS) */
    uint32_t cmd_addr = rd_le32(buf + pos + 0u);
    uint32_t touch_addr = rd_le32(buf + pos + 44u);
    uint16_t head_len = rd_le16(buf + pos + 48u);
    uint16_t point_len = rd_le16(buf + pos + 50u);
    uint32_t esd_addr = rd_le32(buf + pos + 118u);
    uint16_t max_x = rd_le16(buf + pos + 122u + 16u);
    uint16_t max_y = rd_le16(buf + pos + 122u + 18u);

    if (head_len != G9916_EVENT_HEAD_LEN || point_len != G9916_BYTES_PER_POINT) return -71;
    if (touch_addr < 0x10000u || touch_addr > 0x1fffffu - G9916_MAX_EVENT_LEN) return -71;
    if (max_x == 0u || max_y == 0u) return -71;

    memset(out, 0, sizeof(*out));
    out->length = decl_len;
    out->cmd_addr = cmd_addr;
    out->touch_data_addr = touch_addr;
    out->esd_addr = esd_addr;
    out->max_x = max_x;
    out->max_y = max_y;
    out->max_touch_num = G9916_MAX_CONTACTS;
    return 0;
}

g9916_parse_rc_t g9916_parse_event(const uint8_t *buf, size_t len,
                                   uint16_t max_x, uint16_t max_y,
                                   uint32_t hid_x_max, uint32_t hid_y_max,
                                   g9916_frame_t *out) {
    if (!buf || !out || len < G9916_EVENT_HEAD_LEN || max_x == 0u || max_y == 0u ||
        hid_x_max < 2u || hid_y_max < 2u) {
        return G9916_PARSE_BAD;
    }
    if (!g9916_checksum_ok(buf, G9916_EVENT_HEAD_LEN)) {
        return G9916_PARSE_BAD;
    }
    memset(out, 0, sizeof(*out));
    out->status = buf[0];
    if (!(buf[0] & G9916_EVT_TOUCH)) {
        return G9916_PARSE_NONE;
    }
    unsigned count = buf[2] & 0x0fu;
    if (count > G9916_MAX_CONTACTS) {
        return G9916_PARSE_BAD;
    }
    if (count == 0u) {
        out->count = 0u;
        return G9916_PARSE_TOUCH;
    }
    size_t body_len = (size_t)count * G9916_BYTES_PER_POINT + G9916_COOR_CHECKSUM_LEN;
    if (len < G9916_EVENT_HEAD_LEN + body_len) {
        return G9916_PARSE_BAD;
    }
    if (!g9916_checksum_ok(buf + G9916_EVENT_HEAD_LEN, body_len)) {
        return G9916_PARSE_BAD;
    }

    uint16_t seen_mask = 0;
    unsigned valid = 0;
    for (unsigned i = 0; i < count; ++i) {
        const uint8_t *r = buf + G9916_EVENT_HEAD_LEN + (size_t)i * G9916_BYTES_PER_POINT;
        uint8_t id = (uint8_t)((r[0] >> 4) & 0x0fu);
        uint8_t type = (uint8_t)(r[0] & 0x0fu);
        uint16_t x = rd_le16(r + 2);
        uint16_t y = rd_le16(r + 4);
        uint16_t w = rd_le16(r + 6);
        /* Reject stylus/hover/malformed records rather than publishing corrupt fingers. */
        if (id >= G9916_MAX_CONTACTS || (type != 0u && type != 2u) || (seen_mask & (1u << id))) {
            return G9916_PARSE_BAD;
        }
        if (x > max_x || y > max_y) {
            return G9916_PARSE_BAD;
        }
        seen_mask |= (uint16_t)(1u << id);
        g9916_contact_t *c = &out->contacts[valid++];
        c->id = id;
        c->raw_x = x;
        c->raw_y = y;
        c->w = w;
        /* Linearly scale wire [0..max_x] -> [0..hid_x_max-1], [0..max_y] -> [0..hid_y_max-1] */
        c->hid_x = (int)(((uint64_t)x * (hid_x_max - 1u) + (max_x / 2u)) / max_x);
        c->hid_y = (int)(((uint64_t)y * (hid_y_max - 1u) + (max_y / 2u)) / max_y);
    }
    out->count = (uint8_t)valid;
    return G9916_PARSE_TOUCH;
}

int g9916_spi_read(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                   uint32_t addr, uint8_t *out, size_t len) {
    if (!bus || !bus->xfer || !tx_scratch || !rx_scratch || !out || len == 0u || len > G9916_MAX_XFER) {
        return -22;
    }
    size_t total = G9916_SPI_READ_PREFIX + len;
    memset(tx_scratch, 0, total);
    tx_scratch[0] = (uint8_t)G9916_SPI_READ_FLAG;
    tx_scratch[1] = (uint8_t)((addr >> 24) & 0xffu);
    tx_scratch[2] = (uint8_t)((addr >> 16) & 0xffu);
    tx_scratch[3] = (uint8_t)((addr >> 8) & 0xffu);
    tx_scratch[4] = (uint8_t)(addr & 0xffu);
    tx_scratch[5] = 0xffu;
    tx_scratch[6] = 0xffu;
    tx_scratch[7] = 0xffu;
    int rc = bus->xfer(bus->ctx, tx_scratch, rx_scratch, total);
    if (rc) return rc;
    memcpy(out, rx_scratch + G9916_SPI_READ_PREFIX, len);
    return 0;
}

int g9916_spi_write(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                    uint32_t addr, const uint8_t *data, size_t len) {
    if (!bus || !bus->xfer || !tx_scratch || !rx_scratch || !data || len == 0u || len > G9916_MAX_XFER) {
        return -22;
    }
    size_t total = G9916_SPI_WRITE_PREFIX + len;
    tx_scratch[0] = (uint8_t)G9916_SPI_WRITE_FLAG;
    tx_scratch[1] = (uint8_t)((addr >> 24) & 0xffu);
    tx_scratch[2] = (uint8_t)((addr >> 16) & 0xffu);
    tx_scratch[3] = (uint8_t)((addr >> 8) & 0xffu);
    tx_scratch[4] = (uint8_t)(addr & 0xffu);
    memcpy(tx_scratch + G9916_SPI_WRITE_PREFIX, data, len);
    return bus->xfer(bus->ctx, tx_scratch, rx_scratch, total);
}

int g9916_read_version(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                       g9916_version_t *out, uint8_t raw_out[G9916_FW_VERSION_LEN]) {
    uint8_t buf[G9916_FW_VERSION_LEN];
    int last_rc = -5;
    for (unsigned attempt = 0; attempt < 5u; ++attempt) {
        int rc = g9916_spi_read(bus, tx_scratch, rx_scratch, G9916_FW_VERSION_ADDR, buf, sizeof(buf));
        if (raw_out) memcpy(raw_out, buf, sizeof(buf));
        if (!rc) {
            rc = g9916_decode_version(buf, sizeof(buf), out);
            if (!rc) return 0;
        }
        last_rc = rc;
        if (bus->delay_ms) bus->delay_ms(bus->ctx, 10u);
    }
    return last_rc;
}

int g9916_read_ic_info(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                       g9916_ic_info_t *out) {
    uint8_t buf[G9916_IC_INFO_MAX_LEN];
    int last_rc = -5;
    for (unsigned attempt = 0; attempt < 5u; ++attempt) {
        uint8_t len_raw[2] = { 0, 0 };
        int rc = g9916_spi_read(bus, tx_scratch, rx_scratch, G9916_IC_INFO_ADDR, len_raw, 2u);
        if (!rc) {
            uint16_t length = rd_le16(len_raw);
            if (length >= G9916_IC_INFO_MIN_LEN && length <= G9916_IC_INFO_MAX_LEN) {
                rc = g9916_spi_read(bus, tx_scratch, rx_scratch, G9916_IC_INFO_ADDR, buf, length);
                if (!rc) {
                    rc = g9916_decode_ic_info(buf, length, out);
                    if (!rc) return 0;
                }
            } else {
                rc = -22;
            }
        }
        last_rc = rc;
        if (bus->delay_ms) bus->delay_ms(bus->ctx, 10u);
    }
    return last_rc;
}

int g9916_send_cmd(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                   uint32_t cmd_addr, uint8_t cmd_id, const uint8_t *data, size_t data_len) {
    if (!bus || !cmd_addr || data_len > G9916_CMD_MAX_DATA) return -22;
    /* Format matching goodix_brl_hw.c brl_send_cmd():
     *   buf[0] = state (0), buf[1] = ack (0), buf[2] = len (4 + data_len),
     *   buf[3] = cmd_id, buf[4..4+data_len-1] = data,
     *   buf[4+data_len..5+data_len] = u16 LE byte-sum checksum of buf[2..3+data_len]. */
    uint8_t cmd_buf[G9916_CMD_BUF_LEN];
    memset(cmd_buf, 0, sizeof(cmd_buf));
    const size_t cmd_len = 4u + data_len;
    if (2u + cmd_len > sizeof(cmd_buf)) return -22;
    cmd_buf[0] = 0u;
    cmd_buf[1] = 0u;
    cmd_buf[2] = (uint8_t)cmd_len;
    cmd_buf[3] = cmd_id;
    for (size_t i = 0; i < data_len; ++i) cmd_buf[4u + i] = data[i];
    uint32_t sum = 0;
    for (size_t i = 2u; i < cmd_len; ++i) sum += cmd_buf[i];
    cmd_buf[cmd_len] = (uint8_t)(sum & 0xffu);
    cmd_buf[cmd_len + 1u] = (uint8_t)((sum >> 8) & 0xffu);

    uint8_t ack_buf[G9916_CMD_BUF_LEN];
    for (unsigned retry = 0; retry < 6u; ++retry) {
        int rc = g9916_spi_write(bus, tx_scratch, rx_scratch, cmd_addr, cmd_buf, sizeof(cmd_buf));
        if (rc) return rc;
        for (unsigned poll = 0; poll < 10u; ++poll) {
            if (bus->delay_ms) bus->delay_ms(bus->ctx, 2u);
            rc = g9916_spi_read(bus, tx_scratch, rx_scratch, cmd_addr, ack_buf, sizeof(ack_buf));
            if (rc) return rc;
            if (ack_buf[1] == G9916_CMD_ACK_OK) {
                if (bus->delay_ms) bus->delay_ms(bus->ctx, 3u);
                return 0;
            }
            if (ack_buf[1] == G9916_CMD_ACK_BUSY || ack_buf[1] == 0x00u) {
                continue;
            }
            if (ack_buf[1] == G9916_CMD_ACK_OVERFLOW && bus->delay_ms) {
                bus->delay_ms(bus->ctx, 10u);
            }
            break;
        }
    }
    return -5;
}

int g9916_enable_coord_mode(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                            uint32_t cmd_addr) {
    /* Verified from goodix_ts_core.c goodix_htc_enable(0):
     * K70 GT9916R boots in 240 Hz THP rawdata mode; send 0x90/0x00 (disable THP raw)
     * followed by 0x91/0x81 (enable on-chip touch coordinate reporting, fallback 0x91/0x01). */
    const uint8_t raw_off = 0x00u;
    int rc = g9916_send_cmd(bus, tx_scratch, rx_scratch, cmd_addr, G9916_CMD_THP_RAW, &raw_off, 1u);
    if (rc) return rc;
    const uint8_t coord_81 = 0x81u;
    rc = g9916_send_cmd(bus, tx_scratch, rx_scratch, cmd_addr, G9916_CMD_COORD_EN, &coord_81, 1u);
    if (rc) {
        const uint8_t coord_01 = 0x01u;
        rc = g9916_send_cmd(bus, tx_scratch, rx_scratch, cmd_addr, G9916_CMD_COORD_EN, &coord_01, 1u);
    }
    return rc;
}

int g9916_clear_event(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                      uint32_t touch_data_addr) {
    uint8_t zero = 0;
    return g9916_spi_write(bus, tx_scratch, rx_scratch, touch_data_addr, &zero, 1u);
}

int g9916_read_frame(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                     const g9916_ic_info_t *info, uint32_t hid_x_max, uint32_t hid_y_max,
                     g9916_frame_t *out, uint8_t *raw_hdr_out) {
    if (!info) return -22;
    uint8_t buf[G9916_MAX_EVENT_LEN];
    const size_t pre_len = G9916_EVENT_HEAD_LEN + 2u * G9916_BYTES_PER_POINT + G9916_COOR_CHECKSUM_LEN;
    int rc = g9916_spi_read(bus, tx_scratch, rx_scratch, info->touch_data_addr, buf, pre_len);
    if (rc) return rc;
    if (raw_hdr_out) memcpy(raw_hdr_out, buf, G9916_EVENT_HEAD_LEN);
    /* Byte 0 == 0x00 means no event ready (already cleared); not an error. */
    if (buf[0] == 0x00u) return 0;
    if (!g9916_checksum_ok(buf, G9916_EVENT_HEAD_LEN)) {
        (void)g9916_clear_event(bus, tx_scratch, rx_scratch, info->touch_data_addr);
        return -74;
    }

    size_t total_len = pre_len;
    if (buf[0] & G9916_EVT_TOUCH) {
        unsigned count = buf[2] & 0x0fu;
        if (count > G9916_MAX_CONTACTS) {
            (void)g9916_clear_event(bus, tx_scratch, rx_scratch, info->touch_data_addr);
            return -71;
        }
        size_t needed = count ? (G9916_EVENT_HEAD_LEN + (size_t)count * G9916_BYTES_PER_POINT + G9916_COOR_CHECKSUM_LEN)
                              : G9916_EVENT_HEAD_LEN;
        if (needed > pre_len) {
            rc = g9916_spi_read(bus, tx_scratch, rx_scratch,
                                info->touch_data_addr + (uint32_t)pre_len,
                                buf + pre_len, needed - pre_len);
            if (rc) return rc;
            total_len = needed;
        }
    }
    g9916_parse_rc_t prc = g9916_parse_event(buf, total_len, info->max_x, info->max_y,
                                             hid_x_max, hid_y_max, out);
    (void)g9916_clear_event(bus, tx_scratch, rx_scratch, info->touch_data_addr);
    if (prc == G9916_PARSE_BAD) return -74;
    return (prc == G9916_PARSE_TOUCH) ? 1 : 0;
}
