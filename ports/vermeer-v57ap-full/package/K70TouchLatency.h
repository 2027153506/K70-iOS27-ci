// SPDX-License-Identifier: BSD-2-Clause-Patent
// One GT9916 reader, one HID work loop. Only aggregate durations leave the device.
#pragma once
#include <stdint.h>
namespace K70TouchTiming {
// k70-touch-hz was also used to control contact refresh. Preserve the
// legacy 0/60/120 selectors without interpreting an SPI clock as a refresh.
struct Rates {
    unsigned spi,hold;
    static Rates select(unsigned legacy,unsigned hold,bool explicitHold,
                        unsigned defaultSpi,unsigned maxSpi) {
        const unsigned spi=legacy>=1000000u && legacy<=maxSpi?legacy:defaultSpi;
        const unsigned v=explicitHold?hold:legacy;
        return {spi,v==0 || v==60 || v==120?v:120u};
    }
};
struct Durations {
    uint64_t sum;
    unsigned n,peak,bins[9];
    static unsigned bucket(uint64_t us) {
        const unsigned edges[]={500,1000,2000,4000,8000,12500,16667,25000};
        unsigned i=0;while(i<8 && us>edges[i])++i;return i;
    }
    void add(uint64_t ns) {
        uint64_t us=ns/1000;
        if(!ns || us>0xffffffffu)return;
        __atomic_fetch_add(&sum,us,__ATOMIC_RELAXED);
        if(us>__atomic_load_n(&peak,__ATOMIC_RELAXED))__atomic_store_n(&peak,(unsigned)us,__ATOMIC_RELAXED);
        __atomic_fetch_add(&bins[bucket(us)],1u,__ATOMIC_RELAXED);
        __atomic_fetch_add(&n,1u,__ATOMIC_RELEASE);
    }
};
struct Record {
    uint64_t irq,read;
    uint32_t seq;
    bool repeated;
};
inline bool accept(const Record &r,uint32_t seq,uint64_t end) {
    return !(seq&1u) && seq && r.seq==seq && !r.repeated && r.read && end>r.read && r.irq<=r.read;
}
}
