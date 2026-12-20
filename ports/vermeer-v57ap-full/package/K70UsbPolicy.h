// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace K70Usb {
enum Mode : unsigned { Off, Check, Device };
constexpr unsigned resetSeconds = 205;
constexpr unsigned extendedSeconds = 360;
// Arm SMMUv2 CB_FSR[10:9] describes the fault format. It can be set when
// the context switches to AArch64 even without a fault. Reject every other
// nonzero bit (including MULTI, SS and unrecognised bits). Never clear FSR.
// See drivers/iommu/arm/arm-smmu/arm-smmu.h, ARM_SMMU_CB_FSR_FORMAT.
constexpr bool contextReady(uint32_t fsr, uint32_t tlbStatus) {
    return !(fsr & ~0x600u) && !(tlbStatus & 1u);
}
inline bool changeCable(int applied,int observed) {
    return (applied==0 && observed==1) || (applied==1 && observed==0);
}
// A PMIC event can precede the native controller. Readiness never implies
// cable present, and an old observation must not reach the controller.
constexpr bool canNotifyController(bool ready,int observed,int current) {
    return ready && (observed==0 || observed==1) && observed==current;
}
// PMIC connection and successful IOPM requests are separate states. Retry
// only an explicitly uninitialised manager. Always notice a physical detach
// on the next poll, even during retry back-off.
struct CableRequests {
    int announced=0, applied=0;
    unsigned waitTicks=0, retries=0, successes=0, deferred=0;
    bool stopped=false;
    bool shouldRequest(int observed) {
        if (stopped || (observed!=0 && observed!=1)) return false;
        if (announced!=observed) {
            announced=observed; retries=0; waitTicks=0;
        }
        if (!changeCable(applied,observed)) return false;
        if (waitTicks) { --waitTicks; return false; }
        return true;
    }
    void result(bool ok,bool notReady) {
        if (ok) { applied=announced; successes++; retries=0; waitTicks=0; }
        else if (notReady && retries<100) { ++retries; ++deferred; waitTicks=9; }
        else stopped=true;
    }
    uint32_t counters() const {
        return (successes&65535u)|((uint32_t)applied<<16)|((deferred&0x7fffu)<<17);
    }
};
// Do not confuse process presence with a usable connection. This is only
// a bounded startup ordering test following one or two diagnostic samples.
constexpr bool sampleWindowReady(unsigned seen,unsigned minimum) {
    return (minimum==1 || minimum==2) && seen>=minimum && seen<=3;
}
struct ServiceWindow {
    unsigned ticks=0;
    bool observe(bool firstSample,int connected,unsigned services) {
        constexpr unsigned required=(1u<<16)|(1u<<17)|(1u<<19);
        if (!firstSample || connected!=1 || (services&required)!=required) {
            ticks=0;
            return false;
        }
        if (ticks<3) ++ticks;
        return ticks==3;
    }
};
inline Mode selectMode(unsigned test, unsigned cdc, unsigned other, unsigned timer, bool armed) {
    if (!armed || other) return Off;
    if (timer != resetSeconds && !(timer==extendedSeconds && test==Device && cdc==0)) return Off;
    if (test == Check && cdc == 1) return Check;
    if (test == Device && cdc == 0) return Device;
    return Off;
}
inline bool initialized(unsigned power, unsigned master, unsigned cfg, unsigned aggre,
                        unsigned id, unsigned gctl, unsigned dctl, unsigned dsts) {
    // Firmware has already initialized the HS PHY, device role and clocks on this board.
    return (power >> 31) && !((master | cfg | aggre) >> 31) &&
           id == 0x33313130 && ((gctl >> 12) & 3) == 2 &&
           !(dctl & (3u << 30)) && (dsts & (1u << 22));
}
constexpr uint64_t page = 4096, span = 0x200000000ULL, base = 0x8c0000000ULL;
constexpr unsigned tableBytes = 5 * page;
inline bool validWindow(uint64_t start, uint64_t size) {
    return (start == base || start == base + 0x4000) && size == span;
}
// Map exactly [gPhysBase, gPhysBase + gPhysSize) for this controller. One L1 and
// at most two partial L2/L3 tables. Never grant low memory, MMIO or another VM.
inline bool makeTables(uint64_t *out, uint64_t pa, uint64_t start, uint64_t size) {
    if (!out || !validWindow(start,size) || (pa & (page - 1)) ||
        pa < start || pa > start + size - tableBytes) return false;
    for (unsigned i=0; i<tableBytes/8; ++i) out[i]=0;
    const uint64_t end=start+size;
    constexpr uint64_t gib=1ULL<<30, chunk=1ULL<<21;
    constexpr uint64_t attrs=(1ULL<<10)|(3ULL<<8)|(1ULL<<6);
    unsigned next=1;
    for (uint64_t p=start&~(gib-1); p<end; p+=gib) {
        if (p>=start && p+gib<=end) { out[p>>30]=p|attrs|1; continue; }
        if (next>=5) return false;
        out[p>>30]=(pa+page*next)|3;
        uint64_t *l2=out+512*next++;
        for (unsigned i=0; i<512; ++i) {
            const uint64_t q=p+chunk*i;
            if (q+chunk<=start || q>=end) continue;
            if (q>=start && q+chunk<=end) { l2[i]=q|attrs|1; continue; }
            if (next>=5) return false;
            l2[i]=(pa+page*next)|3;
            uint64_t *l3=out+512*next++;
            for (unsigned j=0; j<512; ++j) {
                const uint64_t a=q+page*j;
                if (a>=start && a<end) l3[j]=a|attrs|3;
            }
        }
    }
    return true;
}
}
