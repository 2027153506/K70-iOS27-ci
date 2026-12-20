// SPDX-License-Identifier: BSD-3-Clause
#ifndef K70_READER_9916R_H
#define K70_READER_9916R_H
#include "goodix_9916r.h"
struct geni_spi;

// Caller owns one zeroed reader per SPI engine and serializes all calls.
// No hardware binding, power sequencing, IRQ acknowledgement or sensor writes.
struct k70_reader {
    struct k70_sensor sensor;
    struct geni_spi *engine;
    uint8_t tx[K70_GOODIX_PREFIX + K70_GOODIX_INFO_MAX];
    uint8_t rx[K70_GOODIX_PREFIX + K70_GOODIX_INFO_MAX];
};
int k70_reader_probe(struct k70_reader *, struct geni_spi *);
int k70_reader_sample(struct k70_reader *, struct k70_contacts *, k70_emit_fn, void *);
#endif
