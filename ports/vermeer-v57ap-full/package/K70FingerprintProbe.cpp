// SPDX-License-Identifier: BSD-2-Clause-Patent
// Real hardware probe for Redmi K70 (vermeer / SM8550) Goodix under-display optical fingerprint.
// Live-device verified topology (SOURCE_LIVE_DEVICE + SOURCE_LIVE_DTB):
//   - DT node: /soc/fingerprint_goodix (compatible = "goodix,fingerprint")
//   - Power rail: l11c_vdd-supply = rpmh-regulator-ldob9 (regulator-pm-humu-l9, 3300 mV, boot-on)
//   - GPIOs (TLMM 0x0f100000): goodix,gpio-irq = GPIO 40, goodix,gpio-reset = GPIO 41
//   - FOD geometry: screen region origin (596, 2758), 248x248 on 1440x3200 OLED
//   - Closed-source boundary:
//       (1) SPI data plane is owned by Qualcomm TZ Trusted Application /image/gfvermeer.{mdt,b00..b08}
//       (2) iOS BiometricKit / Touch ID requires cryptographic pairing with Apple SEP (absent on SM8550)
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <kern/debug.h>
#include <pexpert/pexpert.h>
#include <stdint.h>
#include <string.h>
#include "AppsSmmuLock.h"
#include "QcomRpmh.h"
#include "K70GoodixDigest.h"
#include <kern/clock.h>

extern "C" {
int sheng_fw_open(const char *path, void **handle, uint64_t *size);
void sheng_fw_close(void *handle);
int k70_gf_read_parts(void *,int (*)(void *,unsigned,unsigned,const uint8_t *,unsigned));

// [0] state (0 unstarted, 1 disabled, 2 ldob9+gpio ok, 3 full hw probe ok, <0 err)
// [1] ldob9 cmd-db addr, [2] rpmh rc, [3] gpio41 rst_before io, [4] gpio40 irq_before io,
// [5] gpio40 irq_after_rst io, [6] gpio40 irq_latched_edge, [7] gfvermeer TZ fw size KiB
volatile int32_t k70_fp_stats[8];
}

namespace {

constexpr uint64_t kCmdDbPa = 0x81c60000ULL;
constexpr uint32_t kCmdDbSize = 0x20000u;
constexpr uint64_t kAppsRscDrv2 = 0x17a20000ULL;
constexpr uint32_t kTcsOffset = 0xd00u;
constexpr uint64_t kTlmmPa = 0x0f100000ULL;
constexpr uint32_t kTlmmStride = 0x1000u;
constexpr uint32_t kGpioIrq = 40u;
constexpr uint32_t kGpioRst = 41u;
constexpr unsigned kOwnedTcs = 2u;  // Serialized via AppsSmmuLock
constexpr uint32_t kVrmVoltage = 0x0u, kVrmEnable = 0x4u, kVrmMode = 0x8u, kVrmModeHpm = 7u;

struct Map {
    IOMemoryDescriptor *md = nullptr;
    IOMemoryMap *mm = nullptr;
    uintptr_t va = 0;
    bool open(uint64_t pa, uint32_t sz, IOOptionBits opt = kIOMapInhibitCache) {
        md = IOMemoryDescriptor::withPhysicalAddress(pa, sz, kIODirectionInOut);
        mm = md ? md->map(opt) : nullptr;
        if (!mm) { close(); return false; }
        va = mm->getVirtualAddress();
        return true;
    }
    void close() {
        if (mm) { mm->release(); mm = nullptr; }
        if (md) { md->release(); md = nullptr; }
        va = 0;
    }
    ~Map() { close(); }
};

inline uint32_t rd32(uintptr_t base, uint32_t off) {
    const uint32_t v = *reinterpret_cast<volatile uint32_t *>(base + off);
    __asm__ volatile("dsb ld" ::: "memory");
    return v;
}
inline void wr32(uintptr_t base, uint32_t off, uint32_t v) {
    *reinterpret_cast<volatile uint32_t *>(base + off) = v;
    __asm__ volatile("dsb st" ::: "memory");
}

int rpmhVoteLdo(uint32_t addr, uint32_t mv, uint32_t mode, uint32_t en) {
    Map rsc;
    if (!rsc.open(kAppsRscDrv2, 0x10000u)) return -10;
    AppsSmmuLock tcsOwner;
    if (!tcsOwner.ready()) return -16;
    const QcomRscLayout layout = qcom_rsc_layout(rd32(rsc.va, 0x00u));
    const uint32_t base = layout.tcs_stride * kOwnedTcs;
    unsigned i = 0;
    for (; i < 1000 && rd32(rsc.va, kTcsOffset + base + layout.status) == 0; ++i) IODelay(10);
    if (i == 1000) return -16;
    uint32_t addrs[3] = {addr + kVrmVoltage, addr + kVrmMode, addr + kVrmEnable};
    uint32_t vals[3] = {mv, mode, en};
    QcomRpmhWrite writes[24];
    const unsigned n = qcom_rpmh_active_request(&layout, kOwnedTcs, addrs, vals, 3u, writes, 24u);
    if (!n) return -12;
    for (unsigned k = 0; k < n; ++k) wr32(rsc.va, kTcsOffset + writes[k].offset, writes[k].value);
    int rc = -13;
    for (unsigned k = 0; k < 2000; ++k) {
        if (rd32(rsc.va, kTcsOffset + layout.irq_status) & (1u << kOwnedTcs)) { rc = 0; break; }
        IODelay(10);
    }
    const unsigned m = qcom_rpmh_finish(&layout, kOwnedTcs, writes, 24u);
    for (unsigned k = 0; k < m; ++k) wr32(rsc.va, kTcsOffset + writes[k].offset, writes[k].value);
    return rc;
}

struct K70GfCheck {
    K70Goodix::Digest hash;
    unsigned verified;
};
static int gfCheckChunk(void *state,unsigned i,unsigned total,const uint8_t *b,unsigned len) {
    auto &check=*static_cast<K70GfCheck *>(state);
    if(i>=10 || i!=check.verified || total!=K70Goodix::parts[i].bytes)return -22;
    uint8_t result[32]={};
    bool last=check.hash.pos+len==total;
    if(!check.hash.add(b,len,total,last,result))return -22;
    if(last){
        if(memcmp(result,K70Goodix::parts[i].hash,sizeof result))return -74;
        ++check.verified;
        check.hash=K70Goodix::Digest{};
    }
    return 0;
}
}  // namespace

extern "C" void k70_fingerprint_hw_probe(void) {
    unsigned enabled = 0;
    PE_parse_boot_argn("fingerprint", &enabled, sizeof(enabled));
    if (enabled != 1) {
        k70_fp_stats[0] = 1;
        printf("[k70-fp] disabled via fingerprint=0\n");
        return;
    }

    // 1. Verify and vote RPMh ldob9 (pm_humu_l9, 3300 mV, HPM) via SM8550 cmd-db.
    uint32_t ldob9Addr = 0;
    int rpmhRc = -1;
    {
        Map dbMap;
        if (dbMap.open(kCmdDbPa, kCmdDbSize)) {
            uint8_t *db = static_cast<uint8_t *>(IOMalloc(kCmdDbSize));
            if (db) {
                for (uint32_t off = 0; off < kCmdDbSize; off += 4u) {
                    const uint32_t w = rd32(dbMap.va, off);
                    memcpy(db + off, &w, 4u);
                }
                QcomRpmhResource res = {};
                if (!qcom_cmd_db_find(db, kCmdDbSize, "ldob9", &res)) {
                    ldob9Addr = res.address;
                    rpmhRc = rpmhVoteLdo(ldob9Addr, 3300u, kVrmModeHpm, 1u);
                }
                IOFree(db, kCmdDbSize);
            }
        }
    }
    k70_fp_stats[1] = (int32_t)ldob9Addr;
    k70_fp_stats[2] = (int32_t)rpmhRc;

    if (!ldob9Addr || rpmhRc) {
        k70_fp_stats[0]=-1;
        printf("[k70-fp] power_rc=%d reset=0 edge=unknown fw_open_rc=none\n",rpmhRc);
        return;
    }
    // 2. Inspect TLMM GPIO 40 (IRQ) & GPIO 41 (RESET), execute Goodix reset pulse, check IRQ edge.
    Map irqPin, rstPin;
    if (!irqPin.open(kTlmmPa + kGpioIrq * kTlmmStride, 0x1000u) ||
        !rstPin.open(kTlmmPa + kGpioRst * kTlmmStride, 0x1000u)) {
        k70_fp_stats[0] = -2;
        printf("[k70-fp] TLMM map failed\n");
        return;
    }
    const uint32_t irqCtlBefore = rd32(irqPin.va, 0x00u);
    const uint32_t irqIoBefore  = rd32(irqPin.va, 0x04u);
    const uint32_t rstCtlBefore = rd32(rstPin.va, 0x00u);
    const uint32_t rstIoBefore  = rd32(rstPin.va, 0x04u);
    k70_fp_stats[3] = (int32_t)(rstIoBefore & 3u);
    k70_fp_stats[4] = (int32_t)(irqIoBefore & 1u);

    uint32_t irqConfig=rd32(irqPin.va,8);
    if ((irqConfig&1) || (rd32(irqPin.va,12)&1) || (irqCtlBefore&0x23c) || (rstCtlBefore&0x3c)) {
        k70_fp_stats[0]=-3;printf("[k70-fp] gpio_busy=1\n");return;
    }
    // Configure GPIO 40 as input (no-pull / pull-down, func 0) with rising+falling raw status capture.
    wr32(irqPin.va, 0x00u, 0x001u);  // GPIO input, pull-down, 2mA
    wr32(irqPin.va, 0x0cu, 0x000u);  // clear INTR_STATUS
    // INTR_CFG (+0x08): RAW_STATUS_EN(bit4)=1 | DETECT_CTL(bits3:2)=0b11(dual-edge) | POL(bit1)=1 | EN(bit0)=0
    wr32(irqPin.va, 0x08u, 0x01eu);
    wr32(irqPin.va, 0x0cu, 0x000u);

    // Configure GPIO 41 (RESET) as output, pulse LOW 10 ms -> HIGH 25 ms.
    wr32(rstPin.va, 0x00u, 0x200u);  // GPIO output-enable (bit9), 2mA, no-pull
    wr32(rstPin.va, 0x04u, 0x000u);  // RESET = LOW
    IOSleep(10);
    bool resetLow=(rd32(rstPin.va,4)&2)==0;
    wr32(rstPin.va, 0x04u, 0x002u);  // RESET = HIGH (bit1 = OUT)
    IOSleep(25);

    const uint32_t irqIoAfter = rd32(irqPin.va, 0x04u);
    const uint32_t irqStatus  = rd32(irqPin.va, 0x0cu);
    wr32(irqPin.va, 0x0cu, 0x000u);  // clear latched edge
    k70_fp_stats[5] = (int32_t)(irqIoAfter & 1u);
    k70_fp_stats[6] = (int32_t)(irqStatus & 1u);

    bool reset=resetLow && (rd32(rstPin.va,4)&2) && ((rd32(rstPin.va,0)&0x23cu)==0x200);
    wr32(rstPin.va,4,rstIoBefore&2);wr32(rstPin.va,0,rstCtlBefore);
    wr32(irqPin.va,8,irqConfig);wr32(irqPin.va,0,irqCtlBefore);
    bool restore=rd32(irqPin.va,8)==irqConfig && rd32(irqPin.va,0)==irqCtlBefore &&
        rd32(rstPin.va,0)==rstCtlBefore && !((rd32(rstPin.va,4)^rstIoBefore)&2);
    // Verify every signed-package segment digest separately. No biometric data, firmware export or authentication.

    void *fwHandle = nullptr;
    uint64_t fwSize = 0;
    const int fwRc = sheng_fw_open("modem:gfvermeer", &fwHandle, &fwSize);
    const bool valid=fwRc==0 && fwHandle;
    if (valid) sheng_fw_close(fwHandle);
    K70GfCheck check={};
    uint64_t t0=0,t1=0,ns=0;
    clock_get_uptime(&t0);
    int digestRc=valid && fwSize==15372376 ? k70_gf_read_parts(&check,gfCheckChunk):-19;
    clock_get_uptime(&t1);absolutetime_to_nanoseconds(t1-t0,&ns);
    const char *digest=(!digestRc && check.verified==10)?"ok":digestRc==-74?"failed":"unknown";
    printf("[k70-gf-verify] source=modem_b verified=%u expected=10 rc=%d ms=%llu\n",check.verified,digestRc,ns/1000000ull);
    if(!valid)fwSize=0;
    k70_fp_stats[7]=(int32_t)(fwSize/1024u);
    k70_fp_stats[0]=reset && restore?2:-4;
    printf("[k70-fp] power_rc=%d reset=%d edge=%d restore=%d fw_open_rc=%d handle_valid=%d fw_bytes=%llu digest=%s press=unknown ta=none match=unknown\n",
           rpmhRc,reset,k70_fp_stats[6],restore,fwRc,valid,fwSize,digest);
}

extern "C" void k70_fp_dump_status(void) {
    printf("[k70-m6] fp(st=%d ldob9=0x%x rpmh=%d rst_pre=%d irq_io=%d->%d irq_edge=%d tz_fw=%dKiB auth=untested)\n",
           k70_fp_stats[0], k70_fp_stats[1], k70_fp_stats[2], k70_fp_stats[3],
           k70_fp_stats[4], k70_fp_stats[5], k70_fp_stats[6], k70_fp_stats[7]);
}
