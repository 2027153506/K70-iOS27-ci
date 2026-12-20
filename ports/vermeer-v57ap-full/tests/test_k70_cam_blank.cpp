// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraBlank.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2::Blank;
int main(){
    Window idle{};
    assert(!idle.live(1) && !idle.begin(0,3) && !idle.begin(1,0));
    for(unsigned age=1;age<=2000;age++){
        Window w{};
        if(age>=LimitUs){ assert(!w.begin(4000,age) && !w.live(4000));continue; }
        {
            Scope once(w);
            assert(w.begin(4000,age) && !w.begin(4000,age));
            assert(!w.live(3999) && w.live(4000) && !w.live(UINT64_MAX));
            assert(w.live(4000+LimitUs-age-1) && !w.live(4000+LimitUs-age));
        }
        assert(w.closed && !w.live(4000) && !w.begin(4000,age));
    }
    Window high{};
    assert(high.begin(UINT64_MAX-1,10) && high.live(UINT64_MAX) && !high.live(1));
    std::puts("host handoff: 2000 IRQ ages, expiry, reuse and overflow rejected");
}
