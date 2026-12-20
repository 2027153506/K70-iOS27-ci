// SPDX-License-Identifier: BSD-2-Clause-Patent
// Freestanding Goodix GT9916R (Berlin-D) SPI protocol & multitouch parser for Redmi K70 (vermeer).
// Framing verified verbatim against src/goodix-vermeer/qcom/opensource/touch-drivers/goodix_berlin_driver_9916/
// (goodix_brl_spi.c & goodix_brl_hw.c):
//   Read:  [0xF1, addr3, addr2, addr1, addr0, 0xFF, 0xFF, 0xFF] + len dummy bytes -> payload at rx[8..8+len-1]
//   Write: [0xF0, addr3, addr2, addr1, addr0] + len payload bytes
//   FW Version @ 0x10014 (28 bytes, U16 LE checksum)
//   IC Info    @ 0x10070 (variable length < 1024 bytes, U16 LE length + U16 LE checksum)
//   Touch Data @ ic_info.touch_data_addr (8-byte header + N*8-byte contacts + 2-byte U16 LE checksum)
// Pure bus-callback design for host ASan+UBSan verification.
#ifndef GOODIX_9916_CORE_H
#define GOODIX_9916_CORE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    G9916_SPI_WRITE_FLAG = 0xF0u,
    G9916_SPI_READ_FLAG = 0xF1u,
    G9916_SPI_READ_PREFIX = 8u,   /* 1 flag + 4 addr + 3 dummy (Berlin-D goodix_spi_read) */
    G9916_SPI_WRITE_PREFIX = 5u,  /* 1 flag + 4 addr */
    G9916_MAX_XFER = 1024u,

    G9916_FW_VERSION_ADDR = 0x10014u,
    G9916_FW_VERSION_LEN = 28u,
    G9916_IC_INFO_ADDR = 0x10070u,
    G9916_IC_INFO_MIN_LEN = 181u,
    G9916_IC_INFO_MAX_LEN = 1023u,

    G9916_MAX_CONTACTS = 10u,
    G9916_EVENT_HEAD_LEN = 8u,
    G9916_BYTES_PER_POINT = 8u,
    G9916_COOR_CHECKSUM_LEN = 2u,
    G9916_MAX_EVENT_LEN = G9916_EVENT_HEAD_LEN + G9916_MAX_CONTACTS * G9916_BYTES_PER_POINT + G9916_COOR_CHECKSUM_LEN,

    G9916_EVT_TOUCH = 0x80u,
    G9916_EVT_REQUEST = 0x40u,
    G9916_EVT_GESTURE = 0x20u,

    G9916_CMD_BUF_LEN = 16u,
    G9916_CMD_MAX_DATA = 10u,
    G9916_CMD_ACK_IDLE = 0x01u,
    G9916_CMD_ACK_BUSY = 0x02u,
    G9916_CMD_ACK_OVERFLOW = 0x03u,
    G9916_CMD_ACK_CSUM_ERR = 0x04u,
    G9916_CMD_ACK_OK = 0x80u,
    G9916_CMD_THP_RAW = 0x90u,
    G9916_CMD_COORD_EN = 0x91u,
};

typedef enum {
    G9916_PARSE_BAD = -1,
    G9916_PARSE_NONE = 0,
    G9916_PARSE_TOUCH = 1,
} g9916_parse_rc_t;

typedef struct {
    int (*xfer)(void *ctx, const uint8_t *tx, uint8_t *rx, size_t len);
    void (*delay_ms)(void *ctx, unsigned ms);
    void (*reset_pin)(void *ctx, int level);
    void *ctx;
} g9916_bus_t;

typedef struct {
    char rom_pid[7];
    uint8_t rom_vid[3];
    char patch_pid[9];
    uint8_t patch_vid[4];
    uint8_t sensor_id;
    int is_9916;
} g9916_version_t;

typedef struct {
    uint16_t length;
    uint32_t cmd_addr;
    uint32_t touch_data_addr;
    uint32_t esd_addr;
    uint16_t max_x;
    uint16_t max_y;
    uint8_t max_touch_num;
} g9916_ic_info_t;

typedef struct {
    uint8_t id;
    uint16_t raw_x;
    uint16_t raw_y;
    uint16_t w;
    int hid_x;
    int hid_y;
} g9916_contact_t;

typedef struct {
    uint8_t status;
    uint8_t count;
    g9916_contact_t contacts[G9916_MAX_CONTACTS];
} g9916_frame_t;

int g9916_checksum_ok(const uint8_t *buf, size_t len);
int g9916_is_risk_data(const uint8_t *buf, size_t len);
int g9916_decode_version(const uint8_t *buf, size_t len, g9916_version_t *out);
int g9916_decode_ic_info(const uint8_t *buf, size_t len, g9916_ic_info_t *out);
g9916_parse_rc_t g9916_parse_event(const uint8_t *buf, size_t len,
                                   uint16_t max_x, uint16_t max_y,
                                   uint32_t hid_x_max, uint32_t hid_y_max,
                                   g9916_frame_t *out);

int g9916_spi_read(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                   uint32_t addr, uint8_t *out, size_t len);
int g9916_spi_write(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                    uint32_t addr, const uint8_t *data, size_t len);
int g9916_read_version(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                       g9916_version_t *out, uint8_t raw_out[G9916_FW_VERSION_LEN]);
int g9916_read_ic_info(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                       g9916_ic_info_t *out);
int g9916_send_cmd(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                   uint32_t cmd_addr, uint8_t cmd_id, const uint8_t *data, size_t data_len);
int g9916_enable_coord_mode(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                            uint32_t cmd_addr);
int g9916_clear_event(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                      uint32_t touch_data_addr);
int g9916_read_frame(const g9916_bus_t *bus, uint8_t *tx_scratch, uint8_t *rx_scratch,
                     const g9916_ic_info_t *info, uint32_t hid_x_max, uint32_t hid_y_max,
                     g9916_frame_t *out, uint8_t *raw_hdr_out);

#ifdef __cplusplus
}
#endif

#endif
