// SPDX-License-Identifier: BSD-3-Clause
/* Lock-free RAM console ring buffer for K70 night bring-up USB debug.
 * Sized to 256 KiB (1 << 18) to stay comfortably within V57AP fileset __DATA budget.
 */
#ifndef K70_LOG_RING_H
#define K70_LOG_RING_H
#ifdef K70_HOST_TEST
#include <stdint.h>
#else
#include <sys/types.h>
#endif
#ifndef K70_RING_SIZE
#define K70_RING_SIZE (1u << 18)
#endif
struct k70_ring { uint64_t total; char bytes[K70_RING_SIZE]; };
static inline void k70_ring_append(struct k70_ring *r, const char *s, unsigned n)
{
    uint64_t at = r->total;
    r->total += n;
    if (n > K70_RING_SIZE) {
        unsigned skip = n - K70_RING_SIZE;
        s += skip;
        at += skip;
        n = K70_RING_SIZE;
    }
    for (unsigned i = 0; i < n; i++) {
        r->bytes[(at + i) % K70_RING_SIZE] = s[i];
    }
}
static inline unsigned k70_ring_copy(const struct k70_ring *r, uint64_t *pos, char *out, unsigned max)
{
    if (*pos > r->total) *pos = 0;
    if (r->total - *pos > K70_RING_SIZE) *pos = r->total - K70_RING_SIZE;
    uint64_t left = r->total - *pos;
    unsigned n = left < max ? (unsigned)left : max;
    for (unsigned i = 0; i < n; i++) {
        out[i] = r->bytes[(*pos + i) % K70_RING_SIZE];
    }
    *pos += n;
    return n;
}
#endif
