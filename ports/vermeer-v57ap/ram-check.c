// SPDX-License-Identifier: BSD-3-Clause
// A one-shot kernel checkpoint, called after the real XNU console comes up.
// No persistent log, storage, USB, device registers or writable boot settings.
#include <stdint.h>
extern void vcputc(char);

static void line(const char *s) {
    while (*s) vcputc(*s++);
    vcputc('\r');
    vcputc('\n');
}

#if defined(K70_TEST_ON_MAC)
extern void k70_wait(void);
extern void k70_reset(void) __attribute__((noreturn));
#else
// The architectural virtual counter is accessible at EL1 and independent of
// the scheduler. Use its actual frequency rather than assuming Android timing.
static inline uint64_t ticks(void) {
    uint64_t n;
    __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(n));
    return n;
}
static void k70_wait(void) {
    uint64_t hz;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    if (hz < 1000000 || hz > 1000000000) return;
    const uint64_t start=ticks();
    while (ticks()-start < hz*12) __asm__ volatile("yield");
}
static __attribute__((noreturn)) void k70_reset(void) {
    // The same PSCI system reset conduit used by ArmDTPlatform on this board.
    register uint64_t x0 __asm__("x0") = 0x84000009;
    register uint64_t x1 __asm__("x1") = 0;
    register uint64_t x2 __asm__("x2") = 0;
    register uint64_t x3 __asm__("x3") = 0;
    __asm__ volatile("dsb sy\n\tsmc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3) : "memory");
    for (;;) __asm__ volatile("wfe");
}
#endif

__attribute__((noreturn,noinline)) void k70_xnu_console_checkpoint(void);
__attribute__((noreturn,noinline)) void k70_xnu_console_checkpoint(void) {
    line("");
    line("   ##   ##  #######    #####       ##   ##  ##    ##  ##    ##");
    line("   ##  ##        ##   ##   ##       ## ##   ###   ##  ##    ##");
    line("   #####        ##    ##   ##        ###    ####  ##  ##    ##");
    line("   ####        ##     ##   ##         #     ## ## ##  ##    ##");
    line("   #####      ##      ##   ##        ###    ##  ####  ##    ##");
    line("   ##  ##    ##       ##   ##       ## ##   ##   ###  ##    ##");
    line("   ##   ##   ##        #####       ##   ##  ##    ##   ######");
    line("");
    line("   VERMEER  /  XNU 12377.121.6  /  24A446  /  V57AP");
    line("   XNU CONSOLE REACHED   [K70-C12]");
    line("   RAM TEST   |   INTERNAL STORAGE OFF   |   RESET IN 12s");
    line("");
    k70_wait();
    k70_reset();
}
