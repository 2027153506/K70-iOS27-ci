// SPDX-License-Identifier: BSD-3-Clause
/* Nonblocking console ring mirror for K70 night bring-up diagnostics.
 * Captures _cnputs and serial_putc_crlf from boot second 0 without waiting or storage I/O.
 */
#include <sys/types.h>
#include <sys/systm.h>
#include <machine/atomic.h>
#include "k70_log_ring.h"

static struct k70_ring k70_log_ring;
static uint32_t _Atomic k70_log_lock;
static uint64_t _Atomic k70_log_dropped;

void k70_debug_append(const char *data, int size);
unsigned k70_debug_copy(uint64_t *pos, char *out, unsigned max);
uint64_t k70_debug_total(void);
uint64_t k70_debug_dropped(void);

void
k70_debug_append(const char *data, int size)
{
    if (size <= 0 || data == NULL) {
        return;
    }
    if (!os_atomic_cmpxchg(&k70_log_lock, 0, 1, acquire)) {
        os_atomic_add(&k70_log_dropped, (uint64_t)size, relaxed);
        return;
    }
    k70_ring_append(&k70_log_ring, data, (unsigned)size);
    os_atomic_store(&k70_log_lock, 0, release);
}

unsigned
k70_debug_copy(uint64_t *pos, char *out, unsigned max)
{
    if (!os_atomic_cmpxchg(&k70_log_lock, 0, 1, acquire)) {
        return 0;
    }
    unsigned n = k70_ring_copy(&k70_log_ring, pos, out, max);
    os_atomic_store(&k70_log_lock, 0, release);
    return n;
}

uint64_t
k70_debug_total(void)
{
    if (!os_atomic_cmpxchg(&k70_log_lock, 0, 1, acquire)) {
        return 0;
    }
    uint64_t n = k70_log_ring.total;
    os_atomic_store(&k70_log_lock, 0, release);
    return n;
}

uint64_t
k70_debug_dropped(void)
{
    return os_atomic_load(&k70_log_dropped, relaxed);
}
