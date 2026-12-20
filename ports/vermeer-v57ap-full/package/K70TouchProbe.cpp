// SPDX-License-Identifier: BSD-2-Clause-Patent
// Redmi K70 (vermeer / SM8550) Goodix GT9916R SPI touch bring-up & runtime driver.
// Verified M0 hardware facts:
//   - QUP1 SE4 @ 0xa90000 (wrapper @ 0xac0000, SMMU SID 0xa3, GENI DMA required since FIFO disabled)
//   - TLMM SPI GPIO 44..47, Reset GPIO 24, IRQ GPIO 25 (TLMM summary GIC SPI 32+208)
//   - RPMh rails: VDD = ldob12 (1800 mV, HPM) + AVDD = ldob2 (3000 mV, HPM) via cmd-db @ 0x81c60000 (NEVER ldom6!)
// Boot argument `k70-touch=<n>`:
//   1  read-only snapshot (GCC, DFS, TLMM, cmd-db ldob12/ldob2 lookup)
//   2  vote ldob12+ldob2 through RPMh, enable QUP1 SE4 clocks, configure pins, read GENI SPI info
//   3  GENI DMA + SMMU SID 0xa3 bypass + Goodix GT9916R version (0x10014) + IC info (0x10070) verification
//   4  arm GPIO 25 falling-edge IRQ + drain events + publish multi-touch contacts to NativeHidInput
#include <IOKit/IOService.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <string.h>
#include <libkern/libkern.h>
#include <libkern/c++/OSSharedPtr.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <mach/mach_time.h>
#include <pexpert/pexpert.h>
extern "C" {
#include "GeniSpi.h"
#include "Goodix9916Core.h"
#include "TouchBoard.h"
#include "K70TouchBoard.h"
#include "QcomRpmh.h"
#include "SmmuBypass.h"
}
#include "AppsSmmuLock.h"
#include "K70FodContact.h"
#include "K70TouchLatency.h"

constexpr unsigned kPublishSlots = 12;

extern "C" {
char native_touch_rows[4][120];
volatile uint32_t native_touch_loop_step;
volatile uint32_t native_touch_stage_req, native_touch_stage_done, native_touch_step, native_touch_frames,
    native_touch_valid, native_touch_contacts, native_touch_hid_reports;
volatile int native_touch_error;
volatile int native_touch_last_x = -1, native_touch_last_y = -1;
volatile uint32_t native_touch_seq;
volatile uint32_t native_touch_count;
volatile int native_touch_xs[kPublishSlots], native_touch_ys[kPublishSlots], native_touch_ids[kPublishSlots];
volatile uint32_t native_touch_irq_stats[4];
extern volatile uint32_t native_touch_hid_multi[3];
extern volatile uint32_t native_touch_edge_install[3];
extern volatile uint32_t native_touch_edge_stats[4];
extern IOReturn armcpu_spi_attach(uint32_t intid, bool edge, void (*handler)(void *), void *context,
                                  uint32_t *readback, uint64_t *router);
extern void k70_backlight_wake_if_off(void);
}

namespace {
struct Region { OSSharedPtr<IOMemoryMap> keep; uintptr_t va = 0; };

bool mapRegion(uint64_t phys, uint64_t length, Region &region) {
    IODeviceMemory *memory = IODeviceMemory::withRange(phys, length);
    if (!memory) return false;
    region.keep = OSSharedPtr<IOMemoryMap>(memory->map(kIOMapAnywhere | kIOMapInhibitCache), OSNoRetain);
    memory->release();
    region.va = region.keep ? static_cast<uintptr_t>(region.keep->getVirtualAddress()) : 0;
    return region.va != 0;
}
uint32_t rd32(uintptr_t base, uint32_t reg) { return *reinterpret_cast<volatile uint32_t *>(base + reg); }
void wr32(uintptr_t base, uint32_t reg, uint32_t value) {
    *reinterpret_cast<volatile uint32_t *>(base + reg) = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

constexpr size_t kDmaBytes = 64 * 1024;
void cacheRange(void *p, size_t len, int op) {
    uint64_t ctr;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    size_t line = 4u << ((ctr >> 16) & 15);
    uintptr_t a = reinterpret_cast<uintptr_t>(p) & ~(line - 1), end = reinterpret_cast<uintptr_t>(p) + len;
    for (; a < end; a += line) {
        if (op == 0) __asm__ volatile("dc cvac, %0" :: "r"(a) : "memory");
        else if (op == 1) __asm__ volatile("dc civac, %0" :: "r"(a) : "memory");
        else __asm__ volatile("dc ivac, %0" :: "r"(a) : "memory");
    }
    __asm__ volatile("dsb sy" ::: "memory");
}
void dmaClean(void *, void *p, size_t len) { cacheRange(p, len, 0); }
void dmaCleanInval(void *, void *p, size_t len) { cacheRange(p, len, 1); }
void dmaInval(void *, void *p, size_t len) { cacheRange(p, len, 2); }
uint32_t smmuRd(void *ctx, unsigned o) { return rd32(reinterpret_cast<uintptr_t>(ctx), o); }
void smmuWr(void *ctx, unsigned o, uint32_t v) { wr32(reinterpret_cast<uintptr_t>(ctx), o, v); }
uint32_t ioRd(void *ctx, uint32_t reg) { return rd32(reinterpret_cast<uintptr_t>(ctx), reg); }
void ioWr(void *ctx, uint32_t reg, uint32_t value) { wr32(reinterpret_cast<uintptr_t>(ctx), reg, value); }
void ioDelayUs(void *, unsigned us) {
    if (us > 50) { IODelay(us); return; }
    uint64_t frequency = 0, start = 0, now = 0;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(frequency));
    __asm__ volatile("isb\n\tmrs %0, cntpct_el0" : "=r"(start));
    const uint64_t ticks = (frequency ? frequency : 19200000) * us / 1000000 + 1;
    do { __asm__ volatile("isb\n\tmrs %0, cntpct_el0" : "=r"(now)); } while (now - start < ticks);
}

constexpr uint32_t kPullDown = 1, kPullUp = 3, kOutputEnable = 1u << 9, kOutHigh = 1u << 1;
constexpr uint32_t pinCfg(unsigned func, unsigned ma, uint32_t pull) {
    return pull | (func & 15u) << 2 | ((ma / 2 - 1) & 7u) << 6;
}
constexpr uint64_t kCmdDbBase = 0x81c60000ULL, kCmdDbSize = 0x20000;
constexpr uint64_t kAppsRscDrv2 = 0x17a20000ULL;
constexpr uint32_t kTcsOffset = 0xd00;
constexpr unsigned kActiveTcs = 3;

struct Session {
    Region gccLow, gccS4, gccHalt, gccVote, tlmmIrq, tlmmReset, tlmmSpi, wrapper, se, smmu, rsc;
    IOBufferMemoryDescriptor *dmaMem;
    uint64_t dmaPhys;
    int smmuSlot, smmuBank, smmuErr;
    struct geni_spi spi;
    uint8_t *tx, *rx;
    g9916_bus_t bus;
    g9916_version_t ver;
    g9916_ic_info_t info;
    g9916_frame_t lastFrame;
    uint8_t verRaw[G9916_FW_VERSION_LEN];
    uint32_t vals[32];
    uint32_t vddAddr, avddAddr;
    int rpmhRc, rpmhWait;
    unsigned tcs;
    int lastRc, verRc, infoRc, didReset;
    uint64_t levelHz[TB_DFS_LEVELS];
    unsigned level, div;
    uint64_t actualHz;
    uint32_t reads, validFrames, badFrames, loggedEvents, keepalives;
    uint64_t lastPublishAbs, keepaliveIntervalAbs;
    uint64_t irqAbs,readAbs;
};

int busXfer(void *ctx, const uint8_t *tx, uint8_t *rx, size_t len) {
    Session *s = static_cast<Session *>(ctx);
    int rc = geni_spi_transfer(&s->spi, tx, rx, len, 0);
    if (rc && !s->lastRc) s->lastRc = rc;
    return rc;
}
void busDelayMs(void *, unsigned ms) { IOSleep(ms); }
void busReset(void *ctx, int level) {
    Session *s = static_cast<Session *>(ctx);
    wr32(s->tlmmReset.va, 4, level ? kOutHigh : 0);
}

void fail(unsigned step, int code) {
    if (!native_touch_error) { native_touch_step = step; native_touch_error = code ? code : -1; }
}

void rows(const Session &s) {
    snprintf(native_touch_rows[0], sizeof native_touch_rows[0],
        "GT9916 s%u/%u st%u e%d vdd=%#x avdd=%#x rpmh=%d/%d dma=%d(%d/%d) %uHz",
        native_touch_stage_done, native_touch_stage_req, native_touch_step, native_touch_error,
        s.vddAddr, s.avddAddr, s.rpmhRc, s.rpmhWait, s.spi.use_dma, s.smmuSlot, s.smmuBank, (unsigned)s.actualHz);
    snprintf(native_touch_rows[1], sizeof native_touch_rows[1],
        "GT9916 verRc=%d pid=%.8s sid=%u infoRc=%d td=%#x max=%ux%u rst=%d",
        s.verRc, s.ver.patch_pid, s.ver.sensor_id, s.infoRc, s.info.touch_data_addr,
        s.info.max_x, s.info.max_y, s.didReset);
    snprintf(native_touch_rows[2], sizeof native_touch_rows[2],
        "GT9916 rd=%u ok=%u bad=%u c=%u hid=%u irq=%u/%u xf=%d",
        s.reads, s.validFrames, s.badFrames, native_touch_contacts,
        native_touch_hid_reports,
        native_touch_irq_stats[1], native_touch_irq_stats[2], s.lastRc);
    native_touch_rows[3][0] = '\0';
}
void mark(const Session &s, unsigned step) { native_touch_step = step; rows(s); }

static void (*gTouchSink)(void *);
static void *gTouchSinkContext;

static uint64_t gTouchIrqTime[4];
static K70TouchTiming::Durations gReadTime,gIrqTime;
static K70TouchTiming::Record gLatency[64];
static unsigned gRealSent,gHoldSent,gSkipped,gHidFailed;
void publishFrame(Session &s, const g9916_frame_t &f, bool repeat) {
    native_touch_seq = native_touch_seq + 1;
    __asm__ volatile("dmb ish" ::: "memory");
    native_touch_count = f.count;
    for (unsigned i = 0; i < f.count && i < kPublishSlots; ++i) {
        int x = f.contacts[i].hid_x;
        int y = f.contacts[i].hid_y;
        if (x >= (int)KTB_HID_X_MAX) x = (int)KTB_HID_X_MAX - 1;
        if (y >= (int)KTB_HID_Y_MAX) y = (int)KTB_HID_Y_MAX - 1;
        native_touch_xs[i] = x;
        native_touch_ys[i] = y;
        native_touch_ids[i] = (int)f.contacts[i].id + 1;
    }
    unsigned seq=native_touch_seq+1;
    auto &entry=gLatency[(seq>>1)&63];
    __atomic_store_n(&entry.seq,0u,__ATOMIC_RELEASE);
    __atomic_store_n(&entry.irq,repeat?0:s.irqAbs,__ATOMIC_RELEASE);
    __atomic_store_n(&entry.read,repeat?0:s.readAbs,__ATOMIC_RELEASE);
    __atomic_store_n(&entry.repeated,repeat,__ATOMIC_RELEASE);
    __atomic_store_n(&entry.seq,seq,__ATOMIC_RELEASE);
    __asm__ volatile("dmb ish" ::: "memory");
    native_touch_seq = native_touch_seq + 1;
    s.lastPublishAbs = mach_absolute_time();
    if (void (*sink)(void *) = __atomic_load_n(&gTouchSink, __ATOMIC_ACQUIRE)) sink(gTouchSinkContext);
}

void maybeKeepalive(Session &s) {
    if (!native_touch_contacts || !s.keepaliveIntervalAbs) return;
    if (mach_absolute_time() - s.lastPublishAbs < s.keepaliveIntervalAbs) return;
    if (s.lastFrame.count == 0) return;
    ++s.keepalives;
    publishFrame(s, s.lastFrame, true);
}

bool snapshot(Session &s) {
    mark(s, 1);
    if (!mapRegion(TB_GCC_BASE + 0x0000, 0x1000, s.gccLow) || !mapRegion(TB_GCC_BASE + 0x18000, 0x1000, s.gccS4) ||
        !mapRegion(TB_GCC_BASE + 0x23000, 0x1000, s.gccHalt) || !mapRegion(TB_GCC_BASE + 0x52000, 0x1000, s.gccVote) ||
        !mapRegion(ktb_tlmm_ctl(KTB_GPIO_IRQ), 0x1000, s.tlmmIrq) || !mapRegion(ktb_tlmm_ctl(KTB_GPIO_RESET), 0x1000, s.tlmmReset) ||
        !mapRegion(ktb_tlmm_ctl(KTB_GPIO_SPI_MISO), 4 * KTB_GPIO_STRIDE, s.tlmmSpi)) {
        fail(1, -12);
        return false;
    }
    for (unsigned l = 0; l < TB_DFS_LEVELS; ++l) {
        uint32_t cfg = rd32(s.gccS4.va, (TB_S4_RCG + TB_RCG_PERF_CFG(l)) & 0xfff);
        uint32_t m = rd32(s.gccS4.va, (TB_S4_RCG + TB_RCG_PERF_M(l)) & 0xfff);
        uint32_t n = rd32(s.gccS4.va, (TB_S4_RCG + TB_RCG_PERF_N(l)) & 0xfff);
        s.levelHz[l] = tb_dfs_level_hz(cfg, m, n);
    }
    s.vddAddr = s.avddAddr = 0;
    Region dbw;
    if (mapRegion(kCmdDbBase, kCmdDbSize, dbw)) {
        uint8_t *db = static_cast<uint8_t *>(IOMalloc(kCmdDbSize));
        if (db) {
            for (size_t i = 0; i < kCmdDbSize; i += 4) {
                const uint32_t w = rd32(dbw.va, static_cast<uint32_t>(i));
                memcpy(db + i, &w, 4);
            }
            QcomRpmhResource res;
            if (!qcom_cmd_db_find(db, kCmdDbSize, KTB_VDD_RPMH_RESOURCE, &res)) s.vddAddr = res.address;
            if (!qcom_cmd_db_find(db, kCmdDbSize, KTB_AVDD_RPMH_RESOURCE, &res)) s.avddAddr = res.address;
            IOFree(db, kCmdDbSize);
        }
    }
    printf("[k70-touch] snapshot: cmd-db %s=%#x %s=%#x\n",
           KTB_VDD_RPMH_RESOURCE, s.vddAddr, KTB_AVDD_RPMH_RESOURCE, s.avddAddr);
    return true;
}

int rpmhSend(Session &s, const QcomRscLayout &layout, const uint32_t *addresses, const uint32_t *values, unsigned count) {
    AppsSmmuLock tcsOwner;
    if (!tcsOwner.ready()) return -16;
    QcomRpmhWrite writes[24];
    const uint32_t base = layout.tcs_stride * s.tcs;
    unsigned i = 0;
    for (; i < 1000 && rd32(s.rsc.va, kTcsOffset + base + layout.status) == 0; ++i) IODelay(10);
    if (i == 1000) return -16;
    const unsigned n = qcom_rpmh_active_request(&layout, s.tcs, addresses, values, count, writes, 24);
    if (!n) return -22;
    for (unsigned k = 0; k < n; ++k) wr32(s.rsc.va, kTcsOffset + writes[k].offset, writes[k].value);
    for (i = 0; i < 1000 && !(rd32(s.rsc.va, kTcsOffset + layout.irq_status) & (1u << s.tcs)); ++i) IODelay(10);
    if (i == 1000) s.rpmhWait = -1;
    else if (s.rpmhWait >= 0 && s.rpmhWait < static_cast<int>(i)) s.rpmhWait = static_cast<int>(i);
    const unsigned m = qcom_rpmh_finish(&layout, s.tcs, writes, 24);
    for (unsigned k = 0; k < m; ++k) wr32(s.rsc.va, kTcsOffset + writes[k].offset, writes[k].value);
    return 0;
}

bool powerOn(Session &s) {
    mark(s, 20);
    if (!s.vddAddr || !s.avddAddr) {
        printf("[k70-touch] REFUSED power-on: missing cmd-db rail (vdd=%#x avdd=%#x)\n", s.vddAddr, s.avddAddr);
        fail(20, -2);
        return false;
    }
    if (!mapRegion(kAppsRscDrv2, 0x10000, s.rsc)) { fail(20, -12); return false; }
    const QcomRscLayout layout = qcom_rsc_layout(rd32(s.rsc.va, 0));
    /* Power order: VDD (ldob12, 1.8V HPM) first, then AVDD (ldob2, 3.0V HPM). */
    const uint32_t vdd_addrs[3] = { s.vddAddr + KTB_VRM_REG_VOLTAGE, s.vddAddr + KTB_VRM_REG_MODE, s.vddAddr + KTB_VRM_REG_ENABLE };
    const uint32_t vdd_vals[3]  = { KTB_VDD_MV, KTB_VRM_MODE_HPM, 1u };
    s.rpmhRc = rpmhSend(s, layout, vdd_addrs, vdd_vals, 3u);
    if (!s.rpmhRc) {
        IOSleep(2);
        const uint32_t avdd_addrs[3] = { s.avddAddr + KTB_VRM_REG_VOLTAGE, s.avddAddr + KTB_VRM_REG_MODE, s.avddAddr + KTB_VRM_REG_ENABLE };
        const uint32_t avdd_vals[3]  = { KTB_AVDD_MV, KTB_VRM_MODE_HPM, 1u };
        s.rpmhRc = rpmhSend(s, layout, avdd_addrs, avdd_vals, 3u);
    }
    if (s.rpmhRc) { fail(21, s.rpmhRc); return false; }
    IOSleep(KTB_POWER_SETTLE_MS);
    printf("[k70-touch] RPMh rails enabled: %s(%#x)=%umV, %s(%#x)=%umV (wait=%d)\n",
           KTB_VDD_RPMH_RESOURCE, s.vddAddr, KTB_VDD_MV,
           KTB_AVDD_RPMH_RESOURCE, s.avddAddr, KTB_AVDD_MV, s.rpmhWait);
    return true;
}

bool enable(Session &s, bool power) {
    mark(s, 2);
    if (power && !powerOn(s)) return false;
    wr32(s.gccVote.va, TB_GCC_GPLL0_ENABLE & 0xfff, rd32(s.gccVote.va, TB_GCC_GPLL0_ENABLE & 0xfff) | 1u);
    for (unsigned i = 0; i < 10000 && !(rd32(s.gccLow.va, TB_GCC_GPLL0_MODE) & (1u << 31)); ++i) IODelay(10);
    wr32(s.gccVote.va, TB_GCC_VOTE_ENABLE & 0xfff, rd32(s.gccVote.va, TB_GCC_VOTE_ENABLE & 0xfff) | TB_VOTE_ALL);
    auto running = [](uint32_t cbcr) { return !(cbcr & TB_CBCR_CLK_OFF) || (cbcr & 2u); };
    bool ok = false;
    for (unsigned i = 0; i < 2000 && !ok; ++i) {
        ok = running(rd32(s.gccHalt.va, TB_HALT_M_AHB & 0xfff)) && running(rd32(s.gccHalt.va, TB_HALT_S_AHB & 0xfff)) &&
             !(rd32(s.gccHalt.va, TB_HALT_CORE & 0xfff) & TB_CBCR_CLK_OFF) &&
             !(rd32(s.gccHalt.va, TB_HALT_CORE_2X & 0xfff) & TB_CBCR_CLK_OFF) &&
             !(rd32(s.gccS4.va, TB_HALT_S4 & 0xfff) & TB_CBCR_CLK_OFF);
        if (!ok) IODelay(10);
    }
    if (!ok) { fail(2, -110); return false; }

    /* Configure SPI pins 44..47 (ALT1, 6mA; pull-down MISO/MOSI/CLK, pull-up CS), Reset=GPIO24, IRQ=GPIO25. */
    for (unsigned i = 0; i < 3; ++i) wr32(s.tlmmSpi.va, i * KTB_GPIO_STRIDE, pinCfg(TB_FUNC_QUP1_SE4, 6, kPullDown));
    wr32(s.tlmmSpi.va, 3 * KTB_GPIO_STRIDE, pinCfg(TB_FUNC_QUP1_SE4, 6, kPullUp));
    wr32(s.tlmmReset.va, 4, kOutHigh);
    wr32(s.tlmmReset.va, 0, pinCfg(0, 8, kPullUp) | kOutputEnable);
    wr32(s.tlmmIrq.va, 0, pinCfg(0, 8, kPullUp));

    mark(s, 3);
    if (!mapRegion(KTB_QUP_WRAPPER_BASE, 0x2000, s.wrapper) || !mapRegion(KTB_SE_BASE, KTB_SE_SIZE, s.se)) {
        fail(3, -12); return false;
    }
    s.spi.se = (struct geni_io){ reinterpret_cast<void *>(s.se.va), ioRd, ioWr, ioDelayUs };
    s.spi.wrapper = (struct geni_io){ reinterpret_cast<void *>(s.wrapper.va), ioRd, ioWr, ioDelayUs };
    int r = geni_spi_read_info(&s.spi);
    printf("[k70-touch] GENI SE4 info: rc=%d qup=%#x fw=%#x proto=%u fifo_dis=%d depth=%u width=%u\n",
           r, s.spi.info.qup_hw_version, s.spi.info.fw_revision, s.spi.info.protocol,
           s.spi.info.fifo_disabled, s.spi.info.tx_fifo_depth, s.spi.info.fifo_width_bits);
    if (r) { fail(3, r); return false; }
    return true;
}

bool prepareDma(Session &s) {
    mark(s, 41);
    s.dmaMem = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,
        static_cast<IOOptionBits>(kIODirectionInOut) | static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous),
        2 * kDmaBytes, 0xfffffff000ULL);
    if (!s.dmaMem || s.dmaMem->prepare() != kIOReturnSuccess) { fail(41, -12); return false; }
    addr64_t seg_len = 0;
    s.dmaPhys = s.dmaMem->getPhysicalSegment(0, &seg_len);
    uint8_t *virt = static_cast<uint8_t *>(s.dmaMem->getBytesNoCopy());
    if (!virt || !s.dmaPhys || seg_len < 2 * kDmaBytes) { fail(42, -14); return false; }
    memset(virt, 0, 2 * kDmaBytes);
    cacheRange(virt, 2 * kDmaBytes, 1);
    if (!mapRegion(TB_APPS_SMMU_BASE, TB_APPS_SMMU_SIZE, s.smmu)) { fail(43, -12); return false; }
    AppsSmmuLock smmuGuard;
    if (!smmuGuard.ready()) { fail(43, -16); return false; }
    struct smmu_io io = { reinterpret_cast<void *>(s.smmu.va), smmuRd, smmuWr };
    struct smmu_plan plan = smmu_plan_bypass(&io, KTB_QUP_SMMU_SID, s.dmaPhys, 2 * kDmaBytes);
    s.smmuSlot = static_cast<int>(plan.slot);
    s.smmuBank = static_cast<int>(plan.bank);
    if (plan.error) { s.smmuErr = 1; fail(43, -101); return false; }
    if (smmu_configure_bypass(&io, &plan, KTB_QUP_SMMU_SID)) { s.smmuErr = 2; fail(44, -102); return false; }
    s.spi.use_dma = 1;
    s.spi.dma.ctx = nullptr;
    s.spi.dma.clean = dmaClean;
    s.spi.dma.clean_inval = dmaCleanInval;
    s.spi.dma.inval = dmaInval;
    s.spi.dma.tx_virt = virt;
    s.spi.dma.rx_virt = virt + kDmaBytes;
    s.spi.dma.tx_phys = s.dmaPhys;
    s.spi.dma.rx_phys = s.dmaPhys + kDmaBytes;
    s.spi.dma.size = kDmaBytes;
    printf("[k70-touch] GENI DMA ready: pa=%#llx smmu_sid=%#x slot=%d bank=%d\n",
           (unsigned long long)s.dmaPhys, KTB_QUP_SMMU_SID, s.smmuSlot, s.smmuBank);
    return true;
}

bool openBus(Session &s, unsigned hz) {
    mark(s, 4);
    s.spi.poll_limit = 400000;
    s.spi.poll_only = 2;
    if (s.spi.info.fifo_disabled && !prepareDma(s)) return false;
    int r = geni_spi_init(&s.spi);
    if (r) { fail(4, r); return false; }
    struct tb_clock_choice choice = {};
    if (tb_choose_clock(s.levelHz, TB_DFS_LEVELS, s.spi.oversampling, hz, &choice)) { fail(5, -22); return false; }
    s.level = choice.level;
    s.div = choice.div;
    s.actualHz = choice.actual_hz;
    r = geni_spi_set_clock(&s.spi, hz, static_cast<unsigned>(choice.sclk_hz), choice.level);
    if (r) { fail(5, r); return false; }
    r = geni_spi_setup(&s.spi, KTB_SPI_MODE, 0);
    if (r) { fail(5, r); return false; }
    return true;
}

static volatile uint32_t gTouchIrqEvents;
static volatile uint32_t *gTouchPin;
static void touchIrq(void *) {
    if (!(gTouchPin[KTB_TLMM_INTR_STATUS_OFF / 4] & 1u)) {
        native_touch_irq_stats[2] = native_touch_irq_stats[2] + 1;
        return;
    }
    gTouchPin[KTB_TLMM_INTR_STATUS_OFF / 4] = 0;
    native_touch_irq_stats[1] = native_touch_irq_stats[1] + 1;
    unsigned seq=__atomic_load_n(&gTouchIrqEvents,__ATOMIC_RELAXED)+1;
    __atomic_store_n(&gTouchIrqTime[seq&3],mach_absolute_time(),__ATOMIC_RELEASE);
    __atomic_fetch_add(&gTouchIrqEvents, 1, __ATOMIC_RELEASE);
    thread_wakeup((event_t)&gTouchIrqEvents);
}

static bool armTouchIrq(Session &s) {
    gTouchPin = reinterpret_cast<volatile uint32_t *>(s.tlmmIrq.va);
    /* Falling-edge / low-active interrupt routed to APPS TLMM summary IRQ (GIC SPI 32+208). */
    uint32_t cfg = gTouchPin[0x8 / 4];
    cfg &= ~((7u << 5) | (3u << 2) | (1u << 1) | 1u);
    cfg |= (3u << 5) | (2u << 2) | (1u << 1) | (1u << 4);
    gTouchPin[0x8 / 4] = cfg;
    gTouchPin[KTB_TLMM_INTR_STATUS_OFF / 4] = 0;
    __asm__ volatile("dsb sy" ::: "memory");
    const IOReturn rc = armcpu_spi_attach(32 + KTB_TLMM_SUMMARY_GIC_SPI, false, touchIrq, nullptr, nullptr, nullptr);
    native_touch_irq_stats[3] = static_cast<uint32_t>(rc);
    if (rc) { native_touch_irq_stats[0] = 2; return false; }
    gTouchPin[0x8 / 4] = cfg | 1u;
    __asm__ volatile("dsb sy" ::: "memory");
    native_touch_irq_stats[0] = 1;
    return true;
}

void touchThread(void *arg, wait_result_t) {
    thread_set_thread_name(current_thread(), "k70-goodix-touch");
    const unsigned stage = static_cast<unsigned>(reinterpret_cast<uintptr_t>(arg));
    native_touch_stage_req = stage;
    Session *sp = static_cast<Session *>(IOMalloc(sizeof(Session)));
    if (!sp) { fail(1, -12); return; }
    memset(sp, 0, sizeof(Session));
    Session &s = *sp;
    s.tcs = kActiveTcs;
    s.tx = static_cast<uint8_t *>(IOMalloc(G9916_MAX_XFER + 16u));
    s.rx = static_cast<uint8_t *>(IOMalloc(G9916_MAX_XFER + 16u));
    if (!s.tx || !s.rx) { fail(1, -12); return; }
    s.bus = { busXfer, busDelayMs, busReset, &s };

    if (!snapshot(s)) { rows(s); return; }
    native_touch_stage_done = 1;
    rows(s);
    if (stage < 2) return;

    if (!enable(s, true)) { rows(s); return; }
    native_touch_stage_done = 2;
    rows(s);
    if (stage < 3) return;

    unsigned legacyHz = KTB_SPI_HZ, holdHz=120;
    PE_parse_boot_argn("k70-touch-hz", &legacyHz, sizeof(legacyHz));
    const bool explicitHold=PE_parse_boot_argn("k70-hold-hz",&holdHz,sizeof holdHz);
    const auto rates=K70TouchTiming::Rates::select(legacyHz,holdHz,explicitHold,KTB_SPI_HZ,KTB_SPI_MAX_HZ);
    printf("[k70-touch-rate] spi_hz=%u hold_hz=%u explicit_hold=%u\n",
           rates.spi,rates.hold,explicitHold?1u:0u);
    if (!openBus(s, rates.spi)) { rows(s); return; }

    /* Hardware reset pulse (GPIO 24 LOW 5 ms -> HIGH -> 100 ms firmware boot) as in goodix_brl_hw.c brl_reset(). */
    mark(s, 6);
    busReset(&s, 0);
    IOSleep(5);
    busReset(&s, 1);
    s.didReset = 1;
    IOSleep(100);

    s.verRc = g9916_read_version(&s.bus, s.tx, s.rx, &s.ver, s.verRaw);
    printf("[k70-touch] Goodix version rc=%d rom_pid=%.6s patch_pid=%.8s vid=%02x%02x%02x%02x sid=%u is9916=%d\n",
           s.verRc, s.ver.rom_pid, s.ver.patch_pid,
           s.ver.patch_vid[0], s.ver.patch_vid[1], s.ver.patch_vid[2], s.ver.patch_vid[3],
           s.ver.sensor_id, s.ver.is_9916);
    if (s.verRc) {
        printf("[k70-touch] raw version bytes: %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x\n",
               s.verRaw[0], s.verRaw[1], s.verRaw[2], s.verRaw[3], s.verRaw[4], s.verRaw[5], s.verRaw[6],
               s.verRaw[7], s.verRaw[8], s.verRaw[9], s.verRaw[10], s.verRaw[11], s.verRaw[12], s.verRaw[13]);
        fail(6, s.verRc);
        rows(s);
        return;
    }

    mark(s, 7);
    s.infoRc = g9916_read_ic_info(&s.bus, s.tx, s.rx, &s.info);
    printf("[k70-touch] Goodix IC info rc=%d len=%u touch_data=%#x cmd=%#x esd=%#x max=(%u,%u)\n",
           s.infoRc, s.info.length, s.info.touch_data_addr, s.info.cmd_addr, s.info.esd_addr,
           s.info.max_x, s.info.max_y);
    if (s.infoRc) { fail(7, s.infoRc); rows(s); return; }

    /* Switch K70 GT9916R from default 240 Hz THP rawdata mode into on-chip coordinate mode
     * (goodix_htc_enable(0): cmd 0x90/0x00 + cmd 0x91/0x81). */
    const int coordRc = g9916_enable_coord_mode(&s.bus, s.tx, s.rx, s.info.cmd_addr);
    IOSleep(20);
    /* Clear any stale boot-time event status byte before arming IRQ. */
    (void)g9916_clear_event(&s.bus, s.tx, s.rx, s.info.touch_data_addr);
    IOSleep(5);
    const unsigned irqIdleLevel = rd32(s.tlmmIrq.va, 4) & 1u;
    printf("[k70-touch] Goodix coord mode rc=%d (0x90/0x00 + 0x91/0x81) irq_gpio_idle=%u\n",
           coordRc, irqIdleLevel);
    native_touch_stage_done = 3;
    rows(s);
    if (stage < 4) return;

    mark(s, 8);
    const bool irqArmed = armTouchIrq(s);
    printf("[k70-touch] IRQ arm=%d (GIC SPI %u, GPIO %u, idle=%u) — entering touch loop\n",
           irqArmed ? 1 : 0, 32 + KTB_TLMM_SUMMARY_GIC_SPI, KTB_GPIO_IRQ, irqIdleLevel);
    native_touch_stage_done = 4;
    const unsigned keepHz=rates.hold;
    s.keepaliveIntervalAbs=0;
    if(keepHz==60 || keepHz==120)nanoseconds_to_absolutetime(keepHz==60?16666667ULL:8333333ULL, &s.keepaliveIntervalAbs);
    rows(s);

    unsigned contactTest=0,fp=0;
    PE_parse_boot_argn("k70-fod-contact",&contactTest,sizeof contactTest);
    PE_parse_boot_argn("fingerprint",&fp,sizeof fp);
    K70Fod::Gate gate={};
    const bool contactOnly=contactTest==1 && fp==1;
    if(contactOnly)printf("[k70-fod-contact] mode=contact-only capture=0 auth=0 timeout_ms=10000\n");
    uint32_t seenIrq = __atomic_load_n(&gTouchIrqEvents, __ATOMIC_ACQUIRE);
    for (;;) {
        native_touch_loop_step = 1;
        bool badContactFrame=false;
        const bool lineLow = irqIdleLevel ? ((rd32(s.tlmmIrq.va, 4) & 1u) == 0) : false;
        const uint32_t curIrq = __atomic_load_n(&gTouchIrqEvents, __ATOMIC_ACQUIRE);
        if (curIrq != seenIrq || lineLow || !irqArmed) {
            s.irqAbs=(irqArmed && curIrq-seenIrq==1) ?
                __atomic_load_n(&gTouchIrqTime[curIrq&3],__ATOMIC_ACQUIRE):0;
            seenIrq = curIrq;
            uint8_t hdr[G9916_EVENT_HEAD_LEN] = {};
            g9916_frame_t frame = {};
            s.reads++;
            s.readAbs=mach_absolute_time();
            int frc = g9916_read_frame(&s.bus, s.tx, s.rx, &s.info, KTB_HID_X_MAX, KTB_HID_Y_MAX, &frame, hdr);
            if (frc == 1) {
                if(__atomic_load_n(&gTouchIrqEvents,__ATOMIC_ACQUIRE)!=curIrq)s.irqAbs=0;
                s.validFrames++;
                native_touch_frames = s.reads;
                native_touch_valid = s.validFrames;
                native_touch_contacts = frame.count;
                if (frame.count > 0) {
                    native_touch_last_x = frame.contacts[0].raw_x;
                    native_touch_last_y = frame.contacts[0].raw_y;
                    k70_backlight_wake_if_off();
                }
                s.lastFrame = frame;
                publishFrame(s, frame, false);
                if(contactOnly) {
                    uint64_t ns,interval;
                    absolutetime_to_nanoseconds(mach_absolute_time(),&ns);
                    const auto &c=frame.contacts[0];
                    auto result=gate.accept(frame.count,c.id,c.raw_x,c.raw_y,s.info.max_x,s.info.max_y,ns,interval);
                    if(result!=K70Fod::None)
                        printf("[k70-fod-contact] code=%u elapsed_ms=%llu\n",(unsigned)result,interval/1000000ull);
                }
            } else if (frc < 0) {
                badContactFrame=true;
                s.badFrames++;
                if (s.badFrames <= 8u) {
                    printf("[k70-touch] frame err=%d hdr=%02x %02x %02x %02x %02x %02x %02x %02x\n",
                           frc, hdr[0], hdr[1], hdr[2], hdr[3], hdr[4], hdr[5], hdr[6], hdr[7]);
                }
            }
            rows(s);
        } else {
            maybeKeepalive(s);
        }

        if(contactOnly && (gate.active || badContactFrame)) {
            uint64_t ns,interval;
            absolutetime_to_nanoseconds(mach_absolute_time(),&ns);
            auto result=gate.poll(ns,badContactFrame,interval);
            if(result==K70Fod::Cancel)
                printf("[k70-fod-contact] code=%u elapsed_ms=%llu\n",(unsigned)result,interval/1000000ull);
        }
        native_touch_loop_step = 2;
        uint64_t deadline = 0;
        const unsigned waitMs = irqArmed ? (native_touch_contacts ? 16u : 100u) : 8u;
        clock_interval_to_deadline(waitMs, NSEC_PER_MSEC, &deadline);
        if (irqArmed) {
            assert_wait_deadline((event_t)&gTouchIrqEvents, THREAD_UNINT, deadline);
            if (__atomic_load_n(&gTouchIrqEvents, __ATOMIC_ACQUIRE) != seenIrq)
                clear_wait(current_thread(), THREAD_AWAKENED);
            else
                thread_block(THREAD_CONTINUE_NULL);
        } else {
            IOSleep(waitMs);
        }
    }
}
}  // namespace

extern "C" void k70_hid_timing(uint32_t seq,int rc) {
    const uint64_t end=mach_absolute_time();
    auto &e=gLatency[(seq>>1)&63];
    unsigned first=__atomic_load_n(&e.seq,__ATOMIC_ACQUIRE);
    K70TouchTiming::Record r={__atomic_load_n(&e.irq,__ATOMIC_ACQUIRE),
        __atomic_load_n(&e.read,__ATOMIC_ACQUIRE),__atomic_load_n(&e.seq,__ATOMIC_ACQUIRE),
        __atomic_load_n(&e.repeated,__ATOMIC_ACQUIRE)};
    if(rc){__atomic_fetch_add(&gHidFailed,1u,__ATOMIC_RELAXED);return;}
    if(!seq || first!=seq || r.seq!=seq || __atomic_load_n(&e.seq,__ATOMIC_ACQUIRE)!=seq){
        __atomic_fetch_add(&gSkipped,1u,__ATOMIC_RELAXED);return;
    }
    if(r.repeated){__atomic_fetch_add(&gHoldSent,1u,__ATOMIC_RELAXED);return;}
    if(!K70TouchTiming::accept(r,seq,end)){__atomic_fetch_add(&gSkipped,1u,__ATOMIC_RELAXED);return;}
    __atomic_fetch_add(&gRealSent,1u,__ATOMIC_RELAXED);
    uint64_t ns=0;
    absolutetime_to_nanoseconds(end-r.read,&ns);gReadTime.add(ns);
    if(r.irq){absolutetime_to_nanoseconds(end-r.irq,&ns);gIrqTime.add(ns);}
}
extern "C" void k70_input_stats(void) {
    auto get=[](unsigned &v){return __atomic_load_n(&v,__ATOMIC_ACQUIRE);};
    printf("[k70-input] real=%u hold=%u unpaired=%u failed=%u\n",
        get(gRealSent),get(gHoldSent),get(gSkipped),get(gHidFailed));
    for(unsigned j=0;j<2;++j) {
        auto &d=j?gIrqTime:gReadTime;
        unsigned n=get(d.n),values[9]={},count=0;
        for(unsigned i=0;i<9;++i){values[i]=get(d.bins[i]);count+=values[i];}
        auto us=__atomic_load_n(&d.sum,__ATOMIC_ACQUIRE);unsigned hi=get(d.peak);
        printf("[k70-input-us] path=%u n=%u sum=%llu peak=%u bins=%u,%u,%u,%u,%u,%u,%u,%u,%u consistent=%u\n",
            j,n,us,hi,values[0],values[1],values[2],values[3],values[4],values[5],values[6],values[7],values[8],
            n==get(d.n) && n==count);
    }
}

extern "C" void native_touch_set_sink(void (*sink)(void *), void *context) {
    gTouchSinkContext = context;
    __atomic_store_n(&gTouchSink, sink, __ATOMIC_RELEASE);
}

extern "C" void native_touch_probe(void) {
    unsigned stage = 4;
    PE_parse_boot_argn("k70-touch", &stage, sizeof(stage));
    if (!stage || native_touch_stage_req) return;
    if (stage > 4u) stage = 4u;
    thread_t thread = nullptr;
    if (kernel_thread_start(touchThread, reinterpret_cast<void *>(static_cast<uintptr_t>(stage)), &thread) == KERN_SUCCESS && thread) {
        thread_deallocate(thread);
    } else {
        fail(1, -12);
    }
}
