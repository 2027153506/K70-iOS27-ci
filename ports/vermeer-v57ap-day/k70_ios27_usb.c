// SPDX-License-Identifier: BSD-3-Clause
/* K70 Daytime Bring-Up CDC ACM USB Debug Console + SM8550 SMMU SID 0x40 Identity + PSCI Watchdog.
 *
 * Builds directly on Probe 2 hardware diagnosis (k70_usb_stage == 3):
 *   - Stage 1 (GCC_USB30_PRIM power/clocks) PASSED after ABL fastboot handoff.
 *   - Stage 2 (DWC3 GSNPSID & GCTL Device Mode) PASSED.
 *   - Stage 3 (smmu_identity) refused because OS3.0.0.10 ABL leaves SID 0x40
 *     unmapped or in a non-identity disabled bank on apps-smmu@15000000.
 *
 * Adds the SM8550-verified 4 KiB 1 GiB-block Stage-1 identity context bank
 * setup (matching QcomDwc3.cpp:353-416) for SID 0x40 when not already identity,
 * without ever stomping an actively translating context bank or touching storage.
 */
#include <sys/param.h>
#include <sys/systm.h>
#include <kern/clock.h>
#include <kern/thread.h>
#include <mach/thread_act.h>
#include <kern/sched_prim.h>
#include <machine/machine_routines.h>
#include <arm/caches_internal.h>
#include <vm/pmap.h>
#include <vm/vm_kern.h>
#include <vm/vm_kern_xnu.h>
#include <pexpert/pexpert.h>
#include "k70_usb_protocol.h"

extern uint32_t processor_avail_count;

extern vm_offset_t ml_io_map(vm_offset_t, vm_size_t);
extern ppnum_t pmap_find_phys(pmap_t, addr64_t);
extern unsigned k70_debug_copy(uint64_t *, char *, unsigned);
extern uint64_t k70_debug_total(void);
extern uint64_t k70_debug_dropped(void);

#if DEVELOPMENT
extern volatile uint32_t armcpu_smp_requested, armcpu_smp_running, armcpu_smp_conduit;
extern volatile uint32_t armcpu_smp_step[8], armcpu_smp_mpidr[8], armcpu_smp_seen_mpidr[8], armcpu_smp_fail[8], armcpu_boot_mpidr;
extern volatile int32_t armcpu_smp_psci_rc[8];
#endif

void k70_night_boot_hook(void);
void k70_night_mountroot_reached(int err);
void k70_night_usb_start(void);

#define GCTL       0xc110
#define GEVNTADRLO 0xc400
#define GEVNTADRHI 0xc404
#define GEVNTSIZ   0xc408
#define GEVNTCOUNT 0xc40c
#define DCFG       0xc700
#define DCTL       0xc704
#define DEVTEN     0xc708
#define DSTS       0xc70c
#define DALEPENA   0xc720
#define EPBASE(n)  (0xc800 + 16 * (n))
#define RUN        (1u << 31)
#define RESET      (1u << 30)
#define HALTED     (1u << 22)
#define ACTIVE     (1u << 10)
#define FORCE_REMOVE (1u << 11)
#define SET_CONFIG 1
#define SET_RESOURCE 2
#define STALL      4
#define CLEAR_STALL 5
#define START      6
#define END        8
#define START_CONFIG 9
#define T_NORMAL   (1u << 4)
#define T_SETUP    (2u << 4)
#define T_STATUS2  (3u << 4)
#define T_STATUS3  (4u << 4)
#define T_DATA     (5u << 4)
#define HWO        1u
#define TRB_FLAGS  (HWO | 2u | (1u << 10) | (1u << 11))
#define EVENTS     0
#define EVENT_SIZE 4096
#define SETUP      0x1200
#define DATA       0x1300
#define NOTIFY     0x1500
#define RX         0x1800
#define TX         0x2000
#define RX_SIZE    512
#define TX_SIZE    2048
#define DMA_SIZE   0x4000

static const unsigned trb_off[6] = { 0x1000, 0x1040, 0x1080, 0x10c0, 0x1100, 0x1140 };
static const char *const usb_strings[] = { NULL, "Vermeer Lab", "Vermeer XNU Debug", "K70DBG004" };

static volatile unsigned k70_usb_stage = 0; /* 1=gcc 2=id/gctl 3=smmu 4=dma 5=dwc 6=running */
volatile uint32_t k70_usb_substep = 0; /* 1..11 exact substep inside Stage 5/6 */
static __attribute__((aligned(4096))) uint8_t k70_usb_dma_raw[DMA_SIZE * 2];

static struct {
    vm_offset_t regs, dma, smmu;
    uint64_t pa, cursor, tx_bytes, rx_bytes;
    uint32_t pos, events, setups, mps;
    unsigned smmu_slot, smmu_bank, smmu_pages;
    bool smmu_programmed;
    unsigned resource[6], requested[6];
    bool busy[6], failed, configured, dtr, notify;
    enum { SETUP_PHASE, DATA_PHASE, WAIT2, WAIT3, STATUS_PHASE } phase;
    bool data_in, set_line;
    uint8_t coding[7];
    char command[64];
    unsigned command_n;
    bool command_overflow;
    int sleep_channel;
    int wd_channel;
} u;

static __attribute__((noreturn)) void
k70_night_psci_reset(void)
{
    register uint64_t x0 __asm__("x0") = 0x84000009ULL;
    register uint64_t x1 __asm__("x1") = 0;
    register uint64_t x2 __asm__("x2") = 0;
    register uint64_t x3 __asm__("x3") = 0;
    __asm__ volatile("msr daifset, #15\n\tdsb sy\n\tsmc #0"
                     : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3) : "memory");
    for (;;) {
        __asm__ volatile("wfe");
    }
}

static void
k70_sleep_ms(unsigned ms)
{
    uint64_t deadline;
    clock_interval_to_deadline(ms, NSEC_PER_MSEC, &deadline);
    (void)assert_wait_deadline(&u.wd_channel, THREAD_UNINT, deadline);
    thread_block(THREAD_CONTINUE_NULL);
}

static void
k70_print_cpu_summary(const char *tag)
{
    printf("K70 CPUS [%s]: processor_avail_count=%u", tag, processor_avail_count);
#if DEVELOPMENT
    printf(" smp_req=%u smp_run=%u conduit=%u boot_mpidr=0x%x\n",
           armcpu_smp_requested, armcpu_smp_running, armcpu_smp_conduit, armcpu_boot_mpidr);
    for (unsigned i = 0; i < 8; i++) {
        printf("K70 CPU[%u]: step=%u mpidr=0x%x seen=0x%x psci_rc=%d fail=%u\n",
               i, armcpu_smp_step[i], armcpu_smp_mpidr[i],
               armcpu_smp_seen_mpidr[i], armcpu_smp_psci_rc[i], armcpu_smp_fail[i]);
    }
#else
    printf("\n");
#endif
}

static uint32_t
read_reg(vm_offset_t base, unsigned off)
{
    uint32_t v = *(volatile uint32_t *)(base + off);
    __asm__ volatile("dmb oshld" ::: "memory");
    return v;
}

static void
write_reg(vm_offset_t base, unsigned off, uint32_t v)
{
    *(volatile uint32_t *)(base + off) = v;
    __asm__ volatile("dsb sy" ::: "memory");
}

static uint32_t rd(unsigned off) { return read_reg(u.regs, off); }

static void
wr(unsigned off, uint32_t v)
{
    write_reg(u.regs, off, v);
}

static void
sync_dma(unsigned off, unsigned size)
{
    uintptr_t a = (uintptr_t)(u.dma + off) & ~(uintptr_t)63u;
    uintptr_t end = (uintptr_t)(u.dma + off + size);
    for (; a < end; a += 64u) {
        __asm__ volatile("dc civac, %0" :: "r"(a) : "memory");
    }
    __asm__ volatile("dsb sy" ::: "memory");
}

static void
fail(const char *why)
{
    if (!u.failed) {
        printf("VERMEER USB: stopped: %s; permanent DMA retained\n", why);
    }
    u.failed = true;
}

static int
epcmd(unsigned ep, unsigned cmd, uint32_t p0, uint32_t p1, uint32_t p2)
{
    if (u.failed || ep >= 6) return -1;
    wr(EPBASE(ep) + 8, p0);
    wr(EPBASE(ep) + 4, p1);
    wr(EPBASE(ep), p2);
    wr(EPBASE(ep) + 12, cmd | ACTIVE);
    for (unsigned n = 0; n < 1000; n++) {
        uint32_t v = rd(EPBASE(ep) + 12);
        if (!(v & ACTIVE)) {
            if ((v >> 12) & 15) {
                fail("endpoint command status");
                return -1;
            }
            if ((cmd & 15) == START) {
                u.resource[ep] = (v >> 16) & 0x7f;
            }
            return 0;
        }
        delay(1);
    }
    fail("endpoint command timeout");
    return -1;
}

static void
transfer(unsigned ep, unsigned buf, unsigned length, unsigned kind)
{
    if (u.failed) return;
    if (ep >= 6 || u.busy[ep] || buf > DMA_SIZE || length > DMA_SIZE - buf) {
        fail("transfer ownership/bounds");
        return;
    }
    unsigned off = trb_off[ep];
    uint64_t p = u.pa + buf, t = u.pa + off;
    volatile uint32_t *trb = (volatile uint32_t *)(u.dma + off);
    trb[0] = (uint32_t)p;
    trb[1] = (uint32_t)(p >> 32);
    trb[2] = length;
    trb[3] = kind | TRB_FLAGS;
    u.requested[ep] = length;
    if (length) sync_dma(buf, length);
    sync_dma(off, 16);
    u.busy[ep] = true;
    (void)epcmd(ep, START, (uint32_t)(t >> 32), (uint32_t)t, 0);
}

static int
complete(unsigned ep)
{
    if (ep >= 6 || !u.busy[ep]) {
        fail("unexpected completion");
        return -1;
    }
    sync_dma(trb_off[ep], 16);
    volatile uint32_t *t = (volatile uint32_t *)(u.dma + trb_off[ep]);
    unsigned left = t[2] & 0xffffff;
    if ((t[3] & HWO) || (t[2] >> 28) || left > u.requested[ep]) {
        fail("invalid DMA completion");
        return -1;
    }
    u.busy[ep] = false;
    return (int)(u.requested[ep] - left);
}

static void
setup_arm(void)
{
    u.phase = SETUP_PHASE;
    transfer(0, SETUP, 8, T_SETUP);
}

static void
stall(void)
{
    (void)epcmd(0, STALL, 0, 0, 0);
    setup_arm();
}

static void receive_arm(void) { transfer(2, RX, RX_SIZE, T_NORMAL); }

static void
stop_data(void)
{
    for (unsigned ep = 2; ep < 6; ep++) {
        if (u.busy[ep]) {
            if (!u.resource[ep] || epcmd(ep, END | FORCE_REMOVE | (u.resource[ep] << 16), 0, 0, 0)) {
                return;
            }
            u.busy[ep] = false;
        }
    }
    wr(DALEPENA, 3);
    u.configured = false;
    u.dtr = false;
    u.notify = false;
}

static void
configure(void)
{
    if (u.configured || u.failed) return;
    if (epcmd(0, START_CONFIG | (2u << 16), 0, 0, 0) ||
        epcmd(2, SET_CONFIG, (2u << 1) | (u.mps << 3), (1u << 8) | (2u << 25), 0) ||
        epcmd(2, SET_RESOURCE, 1, 0, 0) ||
        epcmd(3, SET_CONFIG, (2u << 1) | (u.mps << 3) | (1u << 17), (1u << 8) | (3u << 25), 0) ||
        epcmd(3, SET_RESOURCE, 1, 0, 0) ||
        epcmd(5, SET_CONFIG, (3u << 1) | (16u << 3) | (2u << 17), (1u << 8) | (8u << 16) | (5u << 25), 0) ||
        epcmd(5, SET_RESOURCE, 1, 0, 0)) {
        return;
    }
    wr(DALEPENA, 3 | (1u << 2) | (1u << 3) | (1u << 5));
    u.configured = true;
    receive_arm();
    printf("VERMEER USB: CDC ACM configured, bulk MPS %u\n", u.mps);
}

static unsigned
string_desc(unsigned index, uint8_t *data)
{
    if (!index) {
        data[0] = 4; data[1] = 3; data[2] = 9; data[3] = 4;
        return 4;
    }
    if (index >= sizeof(usb_strings) / sizeof(usb_strings[0])) return 0;
    unsigned n = 2;
    for (const char *s = usb_strings[index]; *s && n < 126; s++) {
        data[n++] = (uint8_t)*s;
        data[n++] = 0;
    }
    data[0] = (uint8_t)n;
    data[1] = 3;
    return n;
}

static void
handle_setup(void)
{
    sync_dma(SETUP, 8);
    const uint8_t *s = (const uint8_t *)(u.dma + SETUP);
    uint8_t *data = (uint8_t *)(u.dma + DATA);
    unsigned value = s[2] | (s[3] << 8), index = s[4] | (s[5] << 8), length = s[6] | (s[7] << 8), n = 0;
    int kind = k70_usb_request(s[0], s[1], value, index, length);
    u.data_in = (s[0] & 0x80) != 0;
    u.set_line = false;
    if (u.setups++ < 40) {
        printf("VERMEER USB: setup %02x %02x %04x %04x len%u\n", s[0], s[1], value, index, length);
    }
    switch (kind) {
    case K70_VUSB_DESC:
        switch (value >> 8) {
        case 1:
            if (value & 255) break;
            memcpy(data, k70_usb_device, sizeof(k70_usb_device));
            n = sizeof(k70_usb_device);
            break;
        case 2:
        case 7:
            if (value & 255) break;
            memcpy(data, k70_usb_config, sizeof(k70_usb_config));
            n = sizeof(k70_usb_config);
            data[1] = (uint8_t)(value >> 8);
            for (unsigned i = 0; i < n; i += data[i]) {
                if (data[i + 1] == 5 && (data[i + 3] & 3) == 2) {
                    unsigned m = (value >> 8) == 7 ? (u.mps == 512 ? 64 : 512) : u.mps;
                    data[i + 4] = (uint8_t)m;
                    data[i + 5] = (uint8_t)(m >> 8);
                }
            }
            break;
        case 3:
            n = string_desc(value & 255, data);
            break;
        case 6:
            if (!(value & 255)) {
                memcpy(data, k70_usb_qualifier, sizeof(k70_usb_qualifier));
                n = sizeof(k70_usb_qualifier);
            }
            break;
        default:
            break;
        }
        if (!n) { stall(); return; }
        break;
    case K70_VUSB_ADDRESS:
        wr(DCFG, (rd(DCFG) & ~(127u << 3)) | (value << 3));
        break;
    case K70_VUSB_CONFIG:
        if (!value && u.configured) {
            fail("host deconfigured; reboot to reconnect");
            return;
        }
        if (value) configure();
        break;
    case K70_VUSB_GET_CONFIG:
        data[0] = u.configured ? 1 : 0;
        n = 1;
        break;
    case K70_VUSB_STATUS:
        data[0] = data[1] = 0;
        n = 2;
        break;
    case K70_VUSB_INTERFACE:
        break;
    case K70_VUSB_GET_INTERFACE:
        data[0] = 0;
        n = 1;
        break;
    case K70_VUSB_SET_LINE:
        u.set_line = true;
        break;
    case K70_VUSB_GET_LINE:
        memcpy(data, u.coding, 7);
        n = 7;
        break;
    case K70_VUSB_CONTROL:
        if (u.configured) {
            bool old = u.dtr;
            u.dtr = (value & 1) != 0;
            u.notify = true;
            if (u.dtr && !old) {
                printf("VERMEER USB: debug connected; help/status/ping/replay/cpus (read only)\n");
            }
        }
        break;
    case K70_VUSB_BREAK:
        break;
    case K70_VUSB_CLEAR_HALT:
        if (u.busy[(index & 15) * 2 + ((index >> 7) & 1)]) {
            fail("clear-halt on active endpoint");
            return;
        }
        (void)epcmd((index & 15) * 2 + ((index >> 7) & 1), CLEAR_STALL, 0, 0, 0);
        break;
    default:
        stall();
        return;
    }
    if (u.failed) return;
    if (!length) { u.phase = WAIT2; return; }
    u.phase = DATA_PHASE;
    if (u.data_in) transfer(1, DATA, n < length ? n : length, T_DATA);
    else if (u.set_line) transfer(0, DATA, 64, T_DATA);
    else stall();
}

static void
command_line(void)
{
    u.command[u.command_n] = 0;
    if (u.command_overflow) {
        printf("VERMEER DEBUG: command too long\n");
    } else if (!strcmp(u.command, "ping")) {
        printf("VERMEER DEBUG: pong K70DBG004\n");
    } else if (!strcmp(u.command, "status")) {
        uint32_t fsr = 0;
        if (u.smmu_programmed && u.smmu) {
            fsr = read_reg(u.smmu, (u.smmu_pages + u.smmu_bank) * 0x1000u + 0x58u);
        }
        printf("VERMEER DEBUG: K70DBG004 events=%u tx=%llu rx=%llu log=%llu dropped=%llu dsts=%08x smmu_prog=%u bank=%u fsr=%08x\n",
               u.events, u.tx_bytes, u.rx_bytes, k70_debug_total(), k70_debug_dropped(),
               rd(DSTS), u.smmu_programmed ? 1u : 0u, u.smmu_bank, fsr);
    } else if (!strcmp(u.command, "replay")) {
        u.cursor = 0;
        printf("VERMEER DEBUG: replay retained RAM log\n");
    } else if (!strcmp(u.command, "cpus")) {
        k70_print_cpu_summary("query");
    } else if (!strcmp(u.command, "reboot")) {
        printf("VERMEER DEBUG: reboot requested -> issuing PSCI SYSTEM_RESET\n");
        k70_sleep_ms(300);
        k70_night_psci_reset();
    } else if (u.command_n) {
        printf("VERMEER DEBUG: commands help status ping replay cpus reboot\n");
    }
    u.command_n = 0;
    u.command_overflow = false;
}

static void
receive_done(unsigned length)
{
    sync_dma(RX, RX_SIZE);
    u.rx_bytes += length;
    const uint8_t *p = (const uint8_t *)(u.dma + RX);
    for (unsigned i = 0; i < length; i++) {
        if (p[i] == '\r' || p[i] == '\n') {
            command_line();
        } else if (p[i] >= 32 && p[i] <= 126) {
            if (u.command_n < sizeof(u.command) - 1) u.command[u.command_n++] = (char)p[i];
            else u.command_overflow = true;
        }
    }
    receive_arm();
}

static void
transmit(void)
{
    if (!u.configured || !u.dtr || u.failed) return;
    if (u.notify && !u.busy[5]) {
        const uint8_t msg[10] = { 0xa1, 0x20, 0, 0, 0, 0, 2, 0, 3, 0 };
        memcpy((void *)(u.dma + NOTIFY), msg, sizeof(msg));
        u.notify = false;
        transfer(5, NOTIFY, sizeof(msg), T_NORMAL);
    }
    if (u.busy[3]) return;
    unsigned n = k70_debug_copy(&u.cursor, (char *)(u.dma + TX), TX_SIZE);
    if (n && !(n % u.mps)) {
        n--;
        u.cursor--;
    }
    if (n) {
        transfer(3, TX, n, T_NORMAL);
        u.tx_bytes += n;
    }
}

static void
event(uint32_t e)
{
    if (e & 1) {
        if ((e & 0xfe) != 0) { fail("unexpected device event format"); return; }
        unsigned type = (e >> 8) & 15;
        if (type == 1) {
            if (u.configured) { stop_data(); fail("bus reset after configuration"); return; }
            wr(DCFG, rd(DCFG) & ~(127u << 3));
            printf("VERMEER USB: bus reset\n");
        } else if (type == 2) {
            unsigned speed = rd(DSTS) & 7;
            if (speed != 0 && speed != 1 && speed != 3) { fail("unexpected non-USB2 speed"); return; }
            u.mps = speed == 0 ? 512 : 64;
            (void)epcmd(0, SET_CONFIG, (64u << 3) | (2u << 30), (1u << 8) | (1u << 10), 0);
            (void)epcmd(1, SET_CONFIG, (64u << 3) | (2u << 30), (1u << 8) | (1u << 10) | (1u << 25), 0);
            printf("VERMEER USB: connected speed=%u\n", speed);
        } else if (!type && u.configured) {
            fail("cable disconnect");
        } else if (type == 9 || type == 11) {
            fail("controller/event overflow");
        }
        return;
    }
    unsigned ep = (e >> 1) & 31, type = (e >> 6) & 15, status = (e >> 12) & 15;
    if (type == 1) {
        int n = complete(ep);
        if (n < 0) return;
        if (status & 1) { fail("USB transfer bus error"); return; }
        if (ep == 2) { receive_done((unsigned)n); return; }
        if (ep > 1) return;
        switch (u.phase) {
        case SETUP_PHASE:
            if (ep != 0 || n != 8) fail("setup length");
            else handle_setup();
            break;
        case DATA_PHASE:
            if (u.set_line) {
                if (ep != 0 || n != 7) { fail("line coding length"); break; }
                sync_dma(DATA, 64);
                memcpy(u.coding, (void *)(u.dma + DATA), 7);
            }
            u.phase = WAIT3;
            break;
        case STATUS_PHASE:
            setup_arm();
            break;
        default:
            fail("control completion order");
            break;
        }
    } else if (ep <= 1 && type == 3 && status == 2 && (u.phase == WAIT2 || u.phase == WAIT3)) {
        unsigned direction = u.phase == WAIT2 ? 1 : (u.data_in ? 0 : 1);
        if (ep != direction) { fail("control status direction"); return; }
        unsigned kind = u.phase == WAIT3 ? T_STATUS3 : T_STATUS2;
        u.phase = STATUS_PHASE;
        transfer(ep, DATA, 0, kind);
    }
}

static void
usb_thread(void *arg __unused, wait_result_t result __unused)
{
    k70_usb_substep = 10;
    while (!u.failed) {
        unsigned count = rd(GEVNTCOUNT) & 0xffff;
        if (count > EVENT_SIZE || (count & 3)) { fail("event ring size/alignment"); break; }
        if (count) {
            sync_dma(EVENTS, EVENT_SIZE);
            for (unsigned i = 0; i < count && !u.failed; i += 4) {
                uint32_t e = *(volatile uint32_t *)(u.dma + u.pos);
                u.pos = (u.pos + 4) % EVENT_SIZE;
                u.events++;
                event(e);
            }
            wr(GEVNTCOUNT, count);
        }
        transmit();
        uint64_t deadline;
        clock_interval_to_deadline(1, NSEC_PER_MSEC, &deadline);
        (void)assert_wait_deadline(&u.sleep_channel, THREAD_UNINT, deadline);
        thread_block(THREAD_CONTINUE_NULL);
    }
    wr(DEVTEN, 0);
    wr(DCTL, rd(DCTL) & ~RUN);
    thread_terminate(current_thread());
}

static bool
smmu_ensure_identity(void)
{
    vm_offset_t s = u.smmu;
    uint32_t cr0 = read_reg(s, 0), id0 = read_reg(s, 0x20), id1 = read_reg(s, 0x24), id2 = read_reg(s, 0x28);
    unsigned groups = id0 & 255u;
    if (groups > 128u) groups = 128u;
    unsigned banks = id1 & 255u;
    unsigned pages = 1u << (((id1 >> 28) & 7u) + 1u);
    printf("VERMEER USB: SMMU cr0=%08x id0=%08x id1=%08x id2=%08x groups=%u banks=%u pages=%u\n",
           cr0, id0, id1, id2, groups, banks, pages);
    if ((id1 >> 31) || !groups || banks < 2u || banks > 128u || pages > 128u ||
        (pages + banks) * 4096u > 0xd0000u) {
        printf("VERMEER USB: unexpected SMMU geometry\n");
        return false;
    }
    if (cr0 & 1u) {
        printf("VERMEER USB: SMMU global bypass cr0=%08x\n", cr0);
        return true;
    }
    unsigned free_slot = 0xffffffffu;
    unsigned matched_slot = 0xffffffffu;
    unsigned matches = 0;
    uint32_t matched_smr = 0, route = 0;
    for (unsigned i = 0; i < groups; i++) {
        uint32_t smr = read_reg(s, 0x800u + 4u * i);
        if (!(smr & 0x80000000u)) {
            if (free_slot == 0xffffffffu) free_slot = i;
            continue;
        }
        uint32_t s2cr = read_reg(s, 0xc00u + 4u * i);
        if (k70_usb_stream_match(smr)) {
            matches++;
            matched_slot = i;
            matched_smr = smr;
            route = s2cr;
        }
    }
    printf("VERMEER USB: SID40 scan matches=%u slot=%u smr=%08x s2cr=%08x free_slot=%u\n",
           matches, matched_slot, matched_smr, route, free_slot);

    unsigned slot = 0xffffffffu;
    if (matches == 1u) {
        unsigned type = (route >> 16) & 3u;
        unsigned cb = route & 255u;
        uint32_t cbar = 0, cba2r = 0, sctlr = 0;
        if (type == 0) {
            if (cb >= banks) return false;
            cbar = read_reg(s, 0x1000u + 4u * cb);
            cba2r = read_reg(s, 0x1800u + 4u * cb);
            sctlr = read_reg(s, (pages + cb) * 0x1000u);
        }
        printf("VERMEER USB: existing SID40 route=%08x cb=%u cbar=%08x cba2r=%08x sctlr=%08x\n",
               route, cb, cbar, cba2r, sctlr);
        if (k70_usb_route_identity(route, cbar, sctlr) && (type == 1u || (cba2r & 1u))) {
            return true;
        }
        if (type == 0 && (sctlr & 1u)) {
            printf("VERMEER USB: refusing to override actively translating SID40 bank %u\n", cb);
            return false;
        }
        /* Existing SID40 slot points to fault or 32-bit/disabled bank: safely reclaim slot. */
        slot = matched_slot;
    } else if (matches == 0) {
        if (free_slot == 0xffffffffu) {
            printf("VERMEER USB: no free SMR slot for SID40\n");
            return false;
        }
        slot = free_slot;
    } else {
        printf("VERMEER USB: ambiguous SID40 multi-match (%u)\n", matches);
        return false;
    }

    /* Program SM8550 shared VA64 bypass bank (banks - 1), exact sequence from SmmuBypass.h. */
    unsigned bank = banks - 1u;
    unsigned cb_off = (pages + bank) * 0x1000u;
    uint32_t b_sctlr = read_reg(s, cb_off);
    uint32_t b_cbar = read_reg(s, 0x1000u + 4u * bank);
    uint32_t b_cba2r = read_reg(s, 0x1800u + 4u * bank);
    bool bank_ready = (b_sctlr == 0u && b_cbar == 0x10000u && b_cba2r == 1u);
    printf("VERMEER USB: bypass bank=%u cb_off=0x%x sctlr=%08x cbar=%08x cba2r=%08x ready=%u\n",
           bank, cb_off, b_sctlr, b_cbar, b_cba2r, bank_ready ? 1u : 0u);
    if (b_sctlr & 1u) {
        printf("VERMEER USB: reserved bypass bank %u has translation enabled\n", bank);
        return false;
    }
    if (!bank_ready) {
        write_reg(s, cb_off, 0u);
        write_reg(s, 0x1800u + 4u * bank, 1u);
        write_reg(s, 0x1000u + 4u * bank, 0x10000u);
    }
    b_sctlr = read_reg(s, cb_off);
    b_cba2r = read_reg(s, 0x1800u + 4u * bank);
    b_cbar = read_reg(s, 0x1000u + 4u * bank);
    if (b_sctlr != 0u || b_cba2r != 1u || b_cbar != 0x10000u) {
        printf("VERMEER USB: bypass bank readback mismatch (%08x,%08x,%08x)\n", b_sctlr, b_cba2r, b_cbar);
        return false;
    }
    write_reg(s, 0xc00u + 4u * slot, bank);
    uint32_t rb_s2cr = read_reg(s, 0xc00u + 4u * slot);
    if (rb_s2cr != bank) {
        printf("VERMEER USB: S2CR readback mismatch slot=%u got=%08x want=%08x\n", slot, rb_s2cr, bank);
        return false;
    }
    write_reg(s, 0x800u + 4u * slot, 0x80000000u | 0x40u);
    uint32_t rb_smr = read_reg(s, 0x800u + 4u * slot);
    bool ok = (rb_smr == (0x80000000u | 0x40u)) && (read_reg(s, 0xc00u + 4u * slot) == bank);
    printf("VERMEER USB: programmed SMMU SID40 bypass ok=%u slot=%u bank=%u rb=(%08x,%08x)\n",
           ok ? 1u : 0u, slot, bank, rb_s2cr, rb_smr);
    if (ok) {
        u.smmu_programmed = true;
        u.smmu_slot = slot;
        u.smmu_bank = bank;
        u.smmu_pages = pages;
    }
    return ok;
}

void
k70_night_usb_start(void)
{
    static bool attempted;
    int enabled = 0;
    PE_parse_boot_argn("vermeer_usb", &enabled, sizeof(enabled));
    if (enabled != 1 || attempted) return;
    attempted = true;
    u.mps = 512;
    u.coding[0] = 0; u.coding[1] = 0xc2; u.coding[2] = 1; u.coding[6] = 8;
    printf("VERMEER USB: CDC ACM debug004 + SM8550 SMMU bypass (static 16K DMA)\n");
    k70_usb_stage = 1; /* GCC clocks/power check */
    vm_offset_t gcc = ml_io_map(0x139000, 0x1000);
    if (!gcc) return;
    uint32_t power = read_reg(gcc, 4), master = read_reg(gcc, 0x18), cfg = read_reg(gcc, 0x88), aggre = read_reg(gcc, 0x8c);
    printf("VERMEER USB: GCC power=%08x master=%08x cfg=%08x aggre=%08x\n", power, master, cfg, aggre);
    if (!(power & (1u << 31)) || ((master | cfg | aggre) & (1u << 31))) {
        printf("VERMEER USB: clocks/power unavailable; controller untouched\n");
        return;
    }
    k70_usb_stage = 2; /* DWC3 ID / GCTL mode check */
    u.regs = ml_io_map(0xa600000, 0xe000);
    u.smmu = ml_io_map(0x15000000, 0xd0000);
    if (!u.regs || !u.smmu) return;
    uint32_t id = rd(0xc120), hw = rd(0xc140);
    unsigned width = hw >> 24;
    printf("VERMEER USB: id=%08x hwparams0=%08x awidth=%u gctl=%08x gusb2phycfg=%08x dctl=%08x dsts=%08x\n",
           id, hw, width, rd(GCTL), rd(0xc200), rd(DCTL), rd(DSTS));
    if ((id >> 16) != 0x5533 && (id >> 16) != 0x3331 && (id >> 16) != 0x3332) return;
    if (((rd(GCTL) >> 12) & 3) != 2) {
        printf("VERMEER USB: GCTL mode != device; controller untouched\n");
        return;
    }
    k70_usb_stage = 3; /* SMMU bypass check/program */
    if (!smmu_ensure_identity()) {
        printf("VERMEER USB: SMMU bypass setup failed; controller untouched\n");
        return;
    }
    k70_usb_stage = 4; /* Static 16K DMA address/contiguity check */
    uintptr_t raw_va = (uintptr_t)k70_usb_dma_raw;
    ppnum_t pn0 = pmap_find_phys(kernel_pmap, (addr64_t)raw_va);
    if (!pn0) {
        printf("VERMEER USB: pmap_find_phys(dma_raw) returned 0\n");
        return;
    }
    uint64_t pa0 = ptoa_64(pn0);
    uintptr_t adj = (uintptr_t)((0x4000ULL - (pa0 & 0x3fffULL)) & 0x3fffULL);
    u.dma = (vm_offset_t)(raw_va + adj);
    bzero((void *)u.dma, DMA_SIZE);
    ppnum_t pn = pmap_find_phys(kernel_pmap, (addr64_t)u.dma);
    if (!pn) {
        printf("VERMEER USB: pmap_find_phys(dma) returned 0\n");
        return;
    }
    u.pa = ptoa_64(pn);
    if (!k70_usb_dma_allowed(u.pa, DMA_SIZE, width)) {
        printf("VERMEER USB: DMA range/align guard refused pa=0x%llx width=%u\n", u.pa, width);
        return;
    }
    for (unsigned off = 0; off < DMA_SIZE; off += PAGE_SIZE) {
        ppnum_t page = pmap_find_phys(kernel_pmap, (addr64_t)(u.dma + off));
        if (!page || ptoa_64(page) != u.pa + off) {
            printf("VERMEER USB: DMA non-contiguous at +0x%x\n", off);
            return;
        }
    }
    k70_usb_stage = 5; /* DWC3 reset / epcmd / run */
    k70_usb_substep = 1;
    vm_offset_t qs_page = ml_io_map(0xa6f8000, 0x1000);
    if (!qs_page) return;
    vm_offset_t qs = qs_page + 0x800;
    k70_usb_substep = 2;
    wr(DEVTEN, 0);
    wr(DCTL, rd(DCTL) & ~RUN);
    unsigned i;
    for (i = 0; i < 500 && !(rd(DSTS) & HALTED); i++) delay(1000);
    if (!(rd(DSTS) & HALTED)) { fail("controller halt timeout"); return; }
    k70_usb_substep = 3;
    wr(DCTL, RESET);
    for (i = 0; i < 500 && (rd(DCTL) & RESET); i++) delay(1000);
    if (rd(DCTL) & RESET) { fail("controller reset timeout"); return; }
    k70_usb_substep = 4;
    sync_dma(0, DMA_SIZE);
    wr(GEVNTADRLO, (uint32_t)u.pa);
    wr(GEVNTADRHI, (uint32_t)(u.pa >> 32));
    if (rd(GEVNTADRHI) != (uint32_t)(u.pa >> 32)) { fail("event address readback"); return; }
    wr(GEVNTSIZ, (1u << 31) | EVENT_SIZE);
    wr(GEVNTCOUNT, rd(GEVNTCOUNT) & 0xffff);
    wr(DCFG, rd(DCFG) & ~(7u | (127u << 3)));
    k70_usb_substep = 5;
    if (epcmd(0, START_CONFIG, 0, 0, 0) ||
        epcmd(0, SET_CONFIG, 64u << 3, (1u << 8) | (1u << 10), 0) ||
        epcmd(0, SET_RESOURCE, 1, 0, 0) ||
        epcmd(1, SET_CONFIG, 64u << 3, (1u << 8) | (1u << 10) | (1u << 25), 0) ||
        epcmd(1, SET_RESOURCE, 1, 0, 0)) {
        return;
    }
    wr(DALEPENA, 3);
    k70_usb_substep = 6;
    setup_arm();
    if (u.failed) return;
    k70_usb_substep = 7;
    uint32_t hs = read_reg(qs, 0x10), ss = read_reg(qs, 0x30);
    *(volatile uint32_t *)(qs + 0x10) = hs | (1u << 20) | (1u << 28);
    *(volatile uint32_t *)(qs + 0x30) = ss | (1u << 24);
    __asm__ volatile("dsb sy" ::: "memory");
    k70_usb_substep = 8;
    wr(DEVTEN, 7 | (1u << 9) | (1u << 11));
    wr(DCTL, rd(DCTL) | RUN);
    for (i = 0; i < 500 && (rd(DSTS) & HALTED); i++) delay(1000);
    if (rd(DSTS) & HALTED) { fail("controller run timeout"); return; }
    k70_usb_substep = 9;
    thread_t thread;
    if (kernel_thread_start(usb_thread, NULL, &thread) != KERN_SUCCESS) {
        fail("poll thread creation");
        wr(DCTL, rd(DCTL) & ~RUN);
        return;
    }
    thread_deallocate(thread);
    k70_usb_stage = 6; /* Running, awaiting host enumeration */
    printf("VERMEER USB: running; DMA=0x%llx; serial K70DBG004; awaiting host enumeration\n", u.pa);
    k70_usb_substep = 11;
}

static unsigned k70_oracle_mode = 0;

static void
k70_watchdog_thread(void *arg, wait_result_t result __unused)
{
    unsigned secs = (unsigned)(uintptr_t)arg;
    for (unsigned s = 0; secs == 0 || s < secs; s++) {
        k70_sleep_ms(1000);
        if (s == 1) {
            /* Start USB after machine_lockdown() & PE_lockdown_iokit() have completed. */
            k70_night_usb_start();
        }
        if (s == 3 || s == 14 || s == 29 || ((s + 1) % 30 == 0 && s >= 59)) {
            printf("K70 IOS27 HEARTBEAT: t+%us cpus=%u usb_stage=%u sub=%u log=%llu tx=%llu dropped=%llu\n",
                   s + 1, processor_avail_count, k70_usb_stage, k70_usb_substep,
                   k70_debug_total(), u.tx_bytes, k70_debug_dropped());
        }
    }
    printf("K70 IOS27 WATCHDOG: %us limit reached (cpus=%u usb_stage=%u), clean PSCI SYSTEM_RESET\n",
           secs, processor_avail_count, k70_usb_stage);
    k70_sleep_ms(500);
    k70_night_psci_reset();
}

void k70_panic_drain_and_reset(void);
void
k70_panic_drain_and_reset(void)
{
    uint64_t frq = 19200000ULL, t0 = 0, now = 0;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(frq));
    if (!frq) frq = 19200000ULL;
    __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(t0));

    if (k70_usb_stage == 6 && !u.failed && u.regs && u.dma) {
        /* Poll DWC3 events & drain the entire panic backtrace over USB CDC ACM for 6s (lock-free). */
        uint64_t limit = t0 + frq * 6ULL;
        while (1) {
            unsigned count = rd(GEVNTCOUNT) & 0xffff;
            if (count > 0 && count <= EVENT_SIZE && !(count & 3)) {
                sync_dma(EVENTS, EVENT_SIZE);
                for (unsigned i = 0; i < count && !u.failed; i += 4) {
                    uint32_t e = *(volatile uint32_t *)(u.dma + u.pos);
                    u.pos = (u.pos + 4) % EVENT_SIZE;
                    u.events++;
                    event(e);
                }
                wr(GEVNTCOUNT, count);
            }
            if (!u.failed) {
                transmit();
            }
            __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(now));
            if (now >= limit) {
                break;
            }
        }
    } else {
        uint64_t limit = t0 + frq * 2ULL;
        do {
            __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(now));
        } while (now < limit);
    }
    k70_night_psci_reset();
}

void
k70_night_boot_hook(void)
{
    unsigned secs = 0;
    PE_parse_boot_argn("k70_reset_s", &secs, sizeof(secs));
    PE_parse_boot_argn("k70_oracle", &k70_oracle_mode, sizeof(k70_oracle_mode));
    if (secs > 0 && secs < 30) secs = 30;
    if (secs > 600) secs = 600;
    printf("\n=== K70 NATIVE iOS 27.0.1 BRINGUP (v57ap / 24A446, watchdog=%us) ===\n", secs);
    k70_print_cpu_summary("console-init");
    thread_t wd;
    if (kernel_thread_start(k70_watchdog_thread, (void *)(uintptr_t)secs, &wd) == KERN_SUCCESS) {
        thread_deallocate(wd);
    }
}

void
k70_night_mountroot_reached(int err)
{
    printf("\n=== K70 DAY MILESTONE: bsd_init & vfs_mountroot reached (errno=%d) ===\n", err);
    k70_print_cpu_summary("mountroot");
    if (k70_oracle_mode && !u.dtr) {
        printf("K70 ORACLE: holding mountroot so watchdog owns exact telemetry reset\n");
        for (;;) {
            k70_sleep_ms(1000);
        }
    }
    printf("K70 DAY: draining USB console for 10s before clean PSCI SYSTEM_RESET...\n");
    for (unsigned s = 0; s < 10; s++) {
        k70_sleep_ms(1000);
    }
    printf("K70 DAY MILESTONE: USB drain finished (tx=%llu log=%llu), issuing PSCI SYSTEM_RESET\n",
           u.tx_bytes, k70_debug_total());
    k70_sleep_ms(500);
    k70_night_psci_reset();
}
