// SPDX-License-Identifier: BSD-3-Clause
// Normal contact format, Berlin D. Only the SPI master touches its register model.
#include "reader_9916r.h"
#include "GeniSpi.h"

#define VERSION_ADDR 0x10014u
#define INFO_ADDR 0x10070u
#define FIRST_READ 26u
#define MAX_HZ 15000000u

static int ready(const struct geni_spi *s) {
    return s && s->se.rd && s->se.wr && s->info.protocol == GENI_PROTO_SPI &&
           s->info.fifo_width_bits == 32 && s->info.tx_fifo_depth >= 4 &&
           !s->info.fifo_disabled && !s->use_dma && !s->last_cs && !s->last_mode &&
           s->cur_speed_hz && s->cur_speed_hz <= MAX_HZ && s->poll_limit;
}

static int read_bytes(struct k70_reader *r, struct geni_spi *s,
                      uint32_t address, uint8_t *out, unsigned n) {
    if (!ready(s) || k70_9916_read_prefix(r->tx, sizeof r->tx, address, n) != K70_GOODIX_PREFIX)
        return K70_BAD;
    for (unsigned i = 0; i < n; ++i) r->tx[K70_GOODIX_PREFIX + i] = 0;
    int err = geni_spi_transfer(s, r->tx, r->rx, K70_GOODIX_PREFIX + n, 0);
    if (err) return err;
    if (out) {
        for (unsigned i = 0; i < n; ++i) out[i] = r->rx[K70_GOODIX_PREFIX + i];
    }
    return K70_OK;
}

int k70_reader_probe(struct k70_reader *r, struct geni_spi *s) {
    if (!r) return K70_BAD;
    r->engine = 0;
    r->sensor.event_address = 0;
    r->sensor.units_per_pixel = 0;
    uint8_t *payload = r->rx + K70_GOODIX_PREFIX;
    int rc = read_bytes(r, s, VERSION_ADDR, 0, 28);
    if (rc != K70_OK) return rc;
    if (k70_9916_version(payload, 28) != K70_OK) return K70_BAD;
    rc = read_bytes(r, s, INFO_ADDR, 0, 2);
    if (rc != K70_OK) return rc;
    unsigned n = payload[0] | ((unsigned)payload[1] << 8);
    if (n < 181 || n > K70_GOODIX_INFO_MAX) return K70_BAD;
    rc = read_bytes(r, s, INFO_ADDR, 0, n);
    if (rc != K70_OK) return rc;
    if (k70_9916_info(payload, n, &r->sensor) != K70_OK) return K70_BAD;
    r->engine = s;
    return K70_OK;
}

int k70_reader_sample(struct k70_reader *r, struct k70_contacts *state,
                      k70_emit_fn emit, void *ctx) {
    if (!r || !r->engine || !state || !emit) return K70_BAD;
    uint8_t frame[K70_GOODIX_PACKET_MAX];
    uint32_t addr = r->sensor.event_address;
    if (addr < 0x10000u || addr > 0x200000u - sizeof frame) return K70_BAD;
    int rc = read_bytes(r, r->engine, addr, frame, FIRST_READ);
    if (rc != K70_OK) return rc;
    int n = k70_9916_event_bytes(frame, FIRST_READ);
    if (n <= 0) return n;
    if ((unsigned)n > sizeof frame) return K70_BAD;
    // Consume only the ordinary contact checksum and points. No THP or FOD extension.
    if ((unsigned)n > FIRST_READ) {
        rc = read_bytes(r, r->engine, addr + FIRST_READ, frame + FIRST_READ, (unsigned)n - FIRST_READ);
        if (rc != K70_OK) return rc;
    }
    return k70_9916_update(&r->sensor, frame, (unsigned)n, state, emit, ctx);
}
