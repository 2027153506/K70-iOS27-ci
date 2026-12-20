// SPDX-License-Identifier: BSD-3-Clause
/* Interrupt-safe, general-regs-only console ring mirror for K70 full bring-up USB debug.
 * Captures console_write / console_write_unbuffered / serial_putc_crlf from boot second 0
 * without waiting, without NEON/SIMD instructions inside the lock, and without storage I/O.
 */
#ifndef K70_DEBUG_HOST_TEST
#include <sys/types.h>
#include <sys/systm.h>
#include <machine/atomic.h>
#include <machine/machine_routines.h>
#endif
#ifndef K70_RING_SIZE
#define K70_RING_SIZE (1u << 16)
#endif
#include "k70_log_ring.h"

static struct k70_ring k70_log_ring;
static uint32_t _Atomic k70_log_lock;
static uint64_t _Atomic k70_log_dropped;
static uint64_t _Atomic k70_log_calls;
#ifdef K70_DEBUG_ASYNC_READER
// Writers still serialize and have a bounded abort path. A CDC reader
// never takes the writer's IRQ-disabled lock. The reservation protects
// against wrap during a copy, even before the writer publishes total.
static uint64_t k70_reserved_end;
_Static_assert(K70_RING_SIZE > 0, "empty ring");
_Static_assert((K70_RING_SIZE & (K70_RING_SIZE - 1u)) == 0, "ring size");
#endif

void k70_debug_append(const char *data, int size);
unsigned k70_debug_copy(uint64_t *pos, char *out, unsigned max);
uint64_t k70_debug_total(void);
uint64_t k70_debug_dropped(void);
uint32_t k70_debug_lock_val(void);
uint64_t k70_debug_total_raw(void);
uint64_t k70_debug_calls_raw(void);

static inline bool
k70_lock_try_spin(void)
{
    for (unsigned i = 0; i < 64u; i++) {
        if (os_atomic_cmpxchg(&k70_log_lock, 0, 1, acquire)) {
            return true;
        }
        __asm__ volatile("yield" ::: "memory");
    }
    return false;
}

static void __attribute__((noinline))
k70_ring_append_scalar(struct k70_ring *r, const char *s, unsigned n)
{
#ifdef K70_DEBUG_ASYNC_READER
    uint64_t at = __atomic_load_n(&r->total, __ATOMIC_RELAXED);
    const uint64_t end = at + n;
    __atomic_store_n(&k70_reserved_end, end, __ATOMIC_RELAXED);
    // Pairs with the fence after the reader's byte loads. A reader that
    // sees a replacement byte must also observe the new reservation.
    __atomic_thread_fence(__ATOMIC_RELEASE);
#else
    uint64_t at = r->total;
    r->total = at + n;
#endif
    if (n > K70_RING_SIZE) {
        unsigned skip = n - K70_RING_SIZE;
        s += skip;
        at += skip;
        n = K70_RING_SIZE;
    }
#ifdef K70_DEBUG_ASYNC_READER
    for (unsigned i = 0; i < n; i++) {
        __atomic_store_n(&r->bytes[(at + i) & (K70_RING_SIZE - 1u)], s[i], __ATOMIC_RELAXED);
    }
    __atomic_store_n(&r->total, end, __ATOMIC_RELEASE);
#else
    volatile char *dst = r->bytes;
    for (unsigned i = 0; i < n; i++) {
        dst[(at + i) & (K70_RING_SIZE - 1u)] = s[i];
    }
#endif
}

void
k70_debug_append(const char *data, int size)
{
    if (size <= 0 || data == NULL) {
        return;
    }
    os_atomic_add(&k70_log_calls, 1ULL, relaxed);
    boolean_t prev = ml_set_interrupts_enabled(FALSE);
    if (!k70_lock_try_spin()) {
        ml_set_interrupts_enabled(prev);
        os_atomic_add(&k70_log_dropped, (uint64_t)size, relaxed);
        return;
    }
    k70_ring_append_scalar(&k70_log_ring, data, (unsigned)size);
    os_atomic_store(&k70_log_lock, 0, release);
    ml_set_interrupts_enabled(prev);
}

unsigned
k70_debug_copy(uint64_t *pos, char *out, unsigned max)
{
#ifdef K70_DEBUG_ASYNC_READER
    if (!pos || !out || !max) return 0;
    const uint64_t end = __atomic_load_n(&k70_log_ring.total, __ATOMIC_ACQUIRE);
    uint64_t start = *pos;
    if (start > end) return 0;
    if (end - start > K70_RING_SIZE) start = end - K70_RING_SIZE;
    const uint64_t left = end - start;
    const unsigned n = left < max ? (unsigned)left : max;
    for (unsigned i = 0; i < n; i++) {
        out[i] = __atomic_load_n(&k70_log_ring.bytes[(start + i) & (K70_RING_SIZE - 1u)], __ATOMIC_RELAXED);
    }
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    const uint64_t reserved = __atomic_load_n(&k70_reserved_end, __ATOMIC_RELAXED);
    // Do not submit a mixed snapshot or advance the cursor on loss.
    if (reserved < end || reserved - start > K70_RING_SIZE) return 0;
    *pos = start + n;
    return n;
#else
    boolean_t prev = ml_set_interrupts_enabled(FALSE);
    if (!k70_lock_try_spin()) {
        ml_set_interrupts_enabled(prev);
        return 0;
    }
    unsigned n = k70_ring_copy(&k70_log_ring, pos, out, max);
    os_atomic_store(&k70_log_lock, 0, release);
    ml_set_interrupts_enabled(prev);
    return n;
#endif
}

uint64_t
k70_debug_total(void)
{
#ifdef K70_DEBUG_ASYNC_READER
    return __atomic_load_n(&k70_log_ring.total, __ATOMIC_ACQUIRE);
#else
    boolean_t prev = ml_set_interrupts_enabled(FALSE);
    if (!k70_lock_try_spin()) {
        ml_set_interrupts_enabled(prev);
        return k70_log_ring.total;
    }
    uint64_t n = k70_log_ring.total;
    os_atomic_store(&k70_log_lock, 0, release);
    ml_set_interrupts_enabled(prev);
    return n;
#endif
}

uint64_t
k70_debug_dropped(void)
{
    return os_atomic_load(&k70_log_dropped, relaxed);
}

uint32_t
k70_debug_lock_val(void)
{
    return os_atomic_load(&k70_log_lock, relaxed);
}

uint64_t
k70_debug_total_raw(void)
{
#ifdef K70_DEBUG_ASYNC_READER
    return __atomic_load_n(&k70_log_ring.total, __ATOMIC_ACQUIRE);
#else
    return k70_log_ring.total;
#endif
}

uint64_t
k70_debug_calls_raw(void)
{
    return os_atomic_load(&k70_log_calls, relaxed);
}
