// SPDX-License-Identifier: BSD-3-Clause
// Vermeer SPI contact frames only. No bus I/O, controller reset or firmware download.
#ifndef K70_GOODIX_9916R_H
#define K70_GOODIX_9916R_H
#include <stdint.h>
#define K70_CONTACTS 10u
#define K70_GOODIX_INFO_MAX 1023u
#define K70_GOODIX_PACKET_MAX 90u
#define K70_GOODIX_PREFIX 8u
enum k70_result { K70_BAD=-1, K70_IGNORED=0, K70_OK=1 };
enum k70_phase { K70_LIFT=0, K70_DOWN=1, K70_MOVE=2 };
struct k70_sensor {
    uint32_t event_address;
    uint16_t units_per_pixel;
};
struct k70_contact { uint16_t x, y, width; };
struct k70_contacts {
    uint16_t mask;
    struct k70_contact point[K70_CONTACTS];
};
typedef void (*k70_emit_fn)(void *, unsigned, enum k70_phase, const struct k70_contact *);
int k70_9916_version(const uint8_t *, unsigned);
int k70_9916_info(const uint8_t *, unsigned, struct k70_sensor *);
int k70_9916_event_bytes(const uint8_t *, unsigned);
int k70_9916_read_prefix(uint8_t *, unsigned, uint32_t, unsigned);
int k70_9916_update(const struct k70_sensor *, const uint8_t *, unsigned, struct k70_contacts *, k70_emit_fn, void *);
void k70_9916_release(struct k70_contacts *, k70_emit_fn, void *);
#endif
