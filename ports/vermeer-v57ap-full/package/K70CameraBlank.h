// SPDX-License-Identifier: BSD-2-Clause-Patent
// Worker-only. Keep the whole third-slot transaction inside the measured
// blanking interval. No waits or lock handoffs while a transfer is live.
#pragma once
#include <stdint.h>
namespace K70Slot2 {
namespace Blank {
// 36738 clocks at 19.2MHz in the qduo and qvblank runs. Retain margin
// for the interrupt entry, MMIO and dsb. Live bus checks are mandatory.
constexpr unsigned LimitUs=1750;
struct Window {
    uint64_t start;
    unsigned offset,entered,closed;
    bool begin(uint64_t now,unsigned age){
        if(start || offset || entered || closed || !now || !age || age>=LimitUs)return false;
        start=now;offset=age;entered=1;return true;
    }
    bool live(uint64_t now)const{
        return entered==1 && !closed && now>=start && offset<LimitUs && now-start<LimitUs-offset;
    }
    void end(){closed=1;}
};
struct Scope {
    Window &window;
    explicit Scope(Window &w):window(w){}
    ~Scope(){window.end();}
    Scope(const Scope&)=delete;
    Scope& operator=(const Scope&)=delete;
};
}
}
