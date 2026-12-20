// SPDX-License-Identifier: BSD-3-Clause
/* CDC ACM protocol and SM8550 K70 DMA predicates (VID 1209, PID 0001, K70DBG004).
 * Derived from hardware-verified ios-vermeer-lab/xnu/vermeer/vermeer_usb_protocol.h.
 * Expanded high-DRAM bound to K70's verified 6 GiB window [0x8c0000000, 0xa40000000).
 */
#ifndef K70_USB_PROTOCOL_H
#define K70_USB_PROTOCOL_H
#ifdef K70_HOST_TEST
#include <stdint.h>
#else
#include <sys/types.h>
#endif
static const uint8_t k70_usb_device[18] = {
    18, 1, 0, 2, 2, 2, 1, 64, 0x09, 0x12, 1, 0, 0, 4, 1, 2, 3, 1
};
static const uint8_t k70_usb_config[67] = {
    9, 2, 67, 0, 2, 1, 0, 0x80, 250,
    9, 4, 0, 0, 1, 2, 2, 1, 0,
    5, 0x24, 0, 0x10, 1,
    5, 0x24, 1, 0, 1,
    4, 0x24, 2, 2,
    5, 0x24, 6, 0, 1,
    7, 5, 0x82, 3, 16, 0, 9,
    9, 4, 1, 0, 2, 0x0a, 0, 0, 0,
    7, 5, 0x01, 2, 0, 2, 0,
    7, 5, 0x81, 2, 0, 2, 0
};
static const uint8_t k70_usb_qualifier[10] = { 10, 6, 0, 2, 2, 2, 1, 64, 1, 0 };

static inline int k70_usb_dma_allowed(uint64_t pa, unsigned size, unsigned bits)
{
    if (size != 0x4000 || (pa & 0x3fff) || pa < 0x8c0000000ULL ||
        pa >= 0xa40000000ULL || size > 0xa40000000ULL - pa || bits < 36 || bits > 64) {
        return 0;
    }
    return bits == 64 || pa + size - 1 < (1ULL << bits);
}

static inline int k70_usb_stream_match(uint32_t smr)
{
    return (smr >> 31) && !((smr ^ 0x40) & ~((smr >> 16) & 0x7fff) & 0xffff);
}

static inline int k70_usb_route_identity(uint32_t s2cr, uint32_t cbar, uint32_t sctlr)
{
    unsigned type = (s2cr >> 16) & 3;
    return type == 1 || (type == 0 && ((cbar >> 16) & 3) == 1 && !(sctlr & 1));
}

enum {
    K70_VUSB_BAD, K70_VUSB_DESC, K70_VUSB_ADDRESS, K70_VUSB_CONFIG, K70_VUSB_GET_CONFIG,
    K70_VUSB_STATUS, K70_VUSB_INTERFACE, K70_VUSB_GET_INTERFACE, K70_VUSB_SET_LINE,
    K70_VUSB_GET_LINE, K70_VUSB_CONTROL, K70_VUSB_BREAK, K70_VUSB_CLEAR_HALT
};

static inline int k70_usb_request(uint8_t type, uint8_t req, uint16_t value, uint16_t index, uint16_t len)
{
    if (type == 0x80 && req == 6 && ((value >> 8) >= 1 && (value >> 8) <= 7)) return K70_VUSB_DESC;
    if (type == 0 && req == 5 && !index && !len && value < 128) return K70_VUSB_ADDRESS;
    if (type == 0 && req == 9 && !index && !len && value <= 1) return K70_VUSB_CONFIG;
    if (type == 0x80 && req == 8 && !value && !index && len == 1) return K70_VUSB_GET_CONFIG;
    if ((type == 0x80 || type == 0x81 || type == 0x82) && req == 0 && !value && len == 2) return K70_VUSB_STATUS;
    if (type == 1 && req == 11 && index <= 1 && !value && !len) return K70_VUSB_INTERFACE;
    if (type == 0x81 && req == 10 && index <= 1 && !value && len == 1) return K70_VUSB_GET_INTERFACE;
    if (type == 0x21 && req == 0x20 && !index && !value && len == 7) return K70_VUSB_SET_LINE;
    if (type == 0xa1 && req == 0x21 && !index && !value && len == 7) return K70_VUSB_GET_LINE;
    if (type == 0x21 && req == 0x22 && !index && !len && !(value & ~3)) return K70_VUSB_CONTROL;
    if (type == 0x21 && req == 0x23 && !index && !len) return K70_VUSB_BREAK;
    if (type == 2 && req == 1 && !value && !len && (index == 1 || index == 0x81 || index == 0x82)) return K70_VUSB_CLEAR_HALT;
    return K70_VUSB_BAD;
}
#endif
