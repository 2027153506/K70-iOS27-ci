/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * UCSI over Qualcomm PMIC GLINK (owner 32779) for Redmi K70 (vermeer / SM8550).
 * Pure C99/C++ header-only state machine adapted cleanly from QcomUcsi.h (Linux ucsi.c / ucsi_glink.c).
 * No I/O, no waits, no DWC3 register writes: ShengBattery drives the PMIC_RTR_ADSP_APPS GLINK channel. */
#ifndef K70_UCSI_H
#define K70_UCSI_H
#include <stdint.h>
#include <string.h>

#define QCOM_UCSI_OWNER 32779u
#define QCOM_UCSI_V2_BUFFER 528u
#define QCOM_UCSI_MAX_MESSAGE (12u + QCOM_UCSI_V2_BUFFER + 4u)

#define K70_UCSI_OP_READ   0x11u
#define K70_UCSI_OP_WRITE  0x12u
#define K70_UCSI_OP_NOTIFY 0x13u

#define K70_UCSI_OFF_VERSION    0u
#define K70_UCSI_OFF_CCI        4u
#define K70_UCSI_OFF_CONTROL    8u
#define K70_UCSI_OFF_MESSAGE_IN 16u

#define K70_UCSI_CCI_RESET_COMPLETE   (1u << 27)
#define K70_UCSI_CCI_BUSY             (1u << 28)
#define K70_UCSI_CCI_ACK_COMPLETE     (1u << 29)
#define K70_UCSI_CCI_ERROR            (1u << 30)
#define K70_UCSI_CCI_COMMAND_COMPLETE (1u << 31)

static const uint64_t k70UcsiReset      = 0x01ull;
static const uint64_t k70UcsiClearReset = 0x05ull;
static const uint64_t k70UcsiEnableAll  = 0x05ull | 0xdbe70000ull;
static const uint64_t k70UcsiStatus     = 0x12ull | (1ull << 16);
static const uint64_t k70UcsiAckCommand = 0x04ull | (1ull << 17);
static const uint64_t k70UcsiAckChange  = 0x04ull | (1ull << 16);
static const uint64_t k70UcsiDataHost   = 0x09ull | (1ull << 16) | (1ull << 23) | (1ull << 25);

enum K70UcsiState {
    kUcsiIdleOff, kUcsiFirstRead, kUcsiClearing, kUcsiResetting, kUcsiEnabling,
    kUcsiAckEnable, kUcsiAskStatus, kUcsiAckStatus, kUcsiAckChangeSent, kUcsiReady,
    kUcsiSetDataHost, kUcsiAckDataHost, kUcsiFailed
};
enum {kUcsiPartnerDfp = 1, kUcsiPartnerUfp = 2, kUcsiPartnerCableUfp = 4};
enum {kUcsiPollMs = 20, kUcsiPollsPerCommand = 250};

struct K70Ucsi {
    int state;
    uint32_t buffer_bytes, version, cci, status, polls, polling, changes, errors, connection_generation;
    int change_pending, change_read;
    int connected, partner, usb, status_valid;
    int data_host_requested, data_host_error, connect_change_latched;
};

static inline void k70_ucsi_put32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}
static inline uint32_t k70_ucsi_get32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline uint32_t k70_ucsi_read_request(uint8_t *out) {
    k70_ucsi_put32(out, QCOM_UCSI_OWNER);
    k70_ucsi_put32(out + 4, 1u);
    k70_ucsi_put32(out + 8, K70_UCSI_OP_READ);
    return 12u;
}
static inline uint32_t k70_ucsi_write_request(const struct K70Ucsi *u, uint8_t *out, uint64_t control) {
    memset(out, 0, 12u + u->buffer_bytes + 4u);
    k70_ucsi_put32(out, QCOM_UCSI_OWNER);
    k70_ucsi_put32(out + 4, 1u);
    k70_ucsi_put32(out + 8, K70_UCSI_OP_WRITE);
    k70_ucsi_put32(out + 12u + K70_UCSI_OFF_CONTROL, (uint32_t)control);
    k70_ucsi_put32(out + 12u + K70_UCSI_OFF_CONTROL + 4u, (uint32_t)(control >> 32));
    return 12u + u->buffer_bytes + 4u;
}
static inline uint32_t k70_ucsi_start(struct K70Ucsi *u, uint8_t *out) {
    memset(u, 0, sizeof *u);
    u->state = kUcsiFirstRead;
    return k70_ucsi_read_request(out);
}
static inline uint32_t k70_ucsi_command(struct K70Ucsi *u, int state, uint8_t *out, uint64_t control) {
    u->state = state; u->polls = 0; u->polling = 0;
    return k70_ucsi_write_request(u, out, control);
}
static inline uint32_t k70_ucsi_advance(struct K70Ucsi *u, uint8_t *out, const uint8_t *buffer) {
    const uint32_t cci = k70_ucsi_get32(buffer + K70_UCSI_OFF_CCI);
    u->cci = cci;
    if (!u->version) u->version = k70_ucsi_get32(buffer + K70_UCSI_OFF_VERSION) & 0xffffu;
    if (cci & K70_UCSI_CCI_BUSY) {u->polling = u->state != kUcsiReady; return 0u;}
    if (((cci >> 1) & 0x7fu) && !u->change_read && u->state >= kUcsiAskStatus) u->change_pending = 1;
    switch (u->state) {
    case kUcsiFirstRead:
        if (cci & K70_UCSI_CCI_RESET_COMPLETE) return k70_ucsi_command(u, kUcsiClearing, out, k70UcsiClearReset);
        return k70_ucsi_command(u, kUcsiResetting, out, k70UcsiReset);
    case kUcsiClearing:
        if (cci & K70_UCSI_CCI_COMMAND_COMPLETE) return k70_ucsi_command(u, kUcsiResetting, out, k70UcsiReset);
        break;
    case kUcsiResetting:
        if (cci & K70_UCSI_CCI_RESET_COMPLETE) return k70_ucsi_command(u, kUcsiEnabling, out, k70UcsiEnableAll);
        break;
    case kUcsiEnabling:
        if (cci & (K70_UCSI_CCI_COMMAND_COMPLETE | K70_UCSI_CCI_ERROR)) return k70_ucsi_command(u, kUcsiAckEnable, out, k70UcsiAckCommand);
        break;
    case kUcsiAckEnable:
        if (cci & K70_UCSI_CCI_ACK_COMPLETE) return k70_ucsi_command(u, kUcsiAskStatus, out, k70UcsiStatus);
        break;
    case kUcsiAskStatus:
        if (cci & K70_UCSI_CCI_ERROR) {u->errors++; return k70_ucsi_command(u, kUcsiAckStatus, out, k70UcsiAckCommand);}
        if (cci & K70_UCSI_CCI_COMMAND_COMPLETE) {
            const uint32_t status = k70_ucsi_get32(buffer + K70_UCSI_OFF_MESSAGE_IN);
            const int connected = (int)((status >> 19) & 1u);
            const int connect_change = (int)((status >> 14) & 1u);
            if (!u->status_valid || connected != u->connected || (connect_change && !u->connect_change_latched)) {
                u->connection_generation++;
                u->data_host_requested = u->data_host_error = 0;
            }
            if (connect_change) u->connect_change_latched = 1;
            u->status = status;
            u->connected = connected;
            u->usb = (int)((status >> 21) & 1u);
            u->partner = (int)(status >> 29);
            u->status_valid = 1;
            if (!u->connected) {u->data_host_requested = 0; u->data_host_error = 0;}
            return k70_ucsi_command(u, kUcsiAckStatus, out, k70UcsiAckCommand);
        }
        break;
    case kUcsiAckStatus:
        if (cci & K70_UCSI_CCI_ACK_COMPLETE) {
            if (u->change_read) {u->change_read = 0; u->changes++; return k70_ucsi_command(u, kUcsiAckChangeSent, out, k70UcsiAckChange);}
            if (u->change_pending) {u->change_pending = 0; u->change_read = 1; return k70_ucsi_command(u, kUcsiAskStatus, out, k70UcsiStatus);}
            u->state = kUcsiReady; u->polling = 0;
            return 0u;
        }
        break;
    case kUcsiAckChangeSent:
        if (cci & K70_UCSI_CCI_ACK_COMPLETE) {
            u->connect_change_latched = 0;
            if (u->change_pending) {u->change_pending = 0; u->change_read = 1; return k70_ucsi_command(u, kUcsiAskStatus, out, k70UcsiStatus);}
            u->state = kUcsiReady; u->polling = 0;
            return 0u;
        }
        break;
    case kUcsiReady:
        if (u->change_pending) {u->change_pending = 0; u->change_read = 1; return k70_ucsi_command(u, kUcsiAskStatus, out, k70UcsiStatus);}
        return 0u;
    case kUcsiSetDataHost:
        if (cci & (K70_UCSI_CCI_COMMAND_COMPLETE | K70_UCSI_CCI_ERROR)) {
            if (cci & K70_UCSI_CCI_ERROR) {u->errors++; u->data_host_error = 1;}
            return k70_ucsi_command(u, kUcsiAckDataHost, out, k70UcsiAckCommand);
        }
        break;
    case kUcsiAckDataHost:
        if (cci & K70_UCSI_CCI_ACK_COMPLETE) return k70_ucsi_command(u, kUcsiAskStatus, out, k70UcsiStatus);
        break;
    default:
        return 0u;
    }
    u->polling = 1;
    return 0u;
}
static inline uint32_t k70_ucsi_receive(struct K70Ucsi *u, const uint8_t *data, uint32_t length, uint8_t *out) {
    if (length < 12u || k70_ucsi_get32(data) != QCOM_UCSI_OWNER || u->state == kUcsiIdleOff || u->state == kUcsiFailed) return 0u;
    const uint32_t opcode = k70_ucsi_get32(data + 8);
    if (opcode == K70_UCSI_OP_NOTIFY) return k70_ucsi_read_request(out);
    if (opcode == K70_UCSI_OP_WRITE) return k70_ucsi_read_request(out);
    if (opcode != K70_UCSI_OP_READ || length < 16u + 48u) return 0u;
    const uint32_t bytes = length - 16u;
    if (bytes != 48u && bytes != QCOM_UCSI_V2_BUFFER) return 0u;
    u->buffer_bytes = bytes;
    return k70_ucsi_advance(u, out, data + 12);
}
static inline uint32_t k70_ucsi_tick(struct K70Ucsi *u, uint8_t *out) {
    if (!u->polling) return 0u;
    if (++u->polls > kUcsiPollsPerCommand) {u->state = kUcsiFailed; u->polling = 0; return 0u;}
    u->polling = 0;
    return k70_ucsi_read_request(out);
}
static inline uint32_t k70_ucsi_request_data_host(struct K70Ucsi *u, uint8_t *out) {
    if (u->state != kUcsiReady || !u->connected || u->data_host_requested || u->data_host_error ||
        ((u->status >> 16) & 7u) != 3u || u->partner != kUcsiPartnerDfp) return 0u;
    u->data_host_requested = 1;
    return k70_ucsi_command(u, kUcsiSetDataHost, out, k70UcsiDataHost);
}
static inline int k70_ucsi_data_host(const struct K70Ucsi *u) {
    if (u->state == kUcsiFailed || u->data_host_error) return -95;
    if (!u->status_valid || u->state != kUcsiReady) return 0;
    if (!u->connected) return -107;
    return u->partner == kUcsiPartnerUfp ? 1 : 0;
}
#endif
