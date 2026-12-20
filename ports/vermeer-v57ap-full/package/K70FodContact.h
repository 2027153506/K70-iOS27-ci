// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
// Screen contact only. No trusted matching, HBM, raw fingerprint data, or
// authentication signal. Keep this diagnostic off outside an owner test.
namespace K70Fod {
enum Contact {None,Down,Up,Cancel};
struct Gate {
    static constexpr uint64_t maxDurationNs=10000000000ULL;
    uint64_t start,last;
    unsigned id;
    bool active,blocked;
    static bool region(unsigned x,unsigned y,unsigned width,unsigned height) {
        return width==1440 && height==3200 && x>=596 && x<844 && y>=2758 && y<3006;
    }
    Contact finish(Contact why,bool waitForRelease,uint64_t ns,uint64_t &elapsed) {
        elapsed=active && ns>start ? ns-start : 0;
        active=false;blocked=waitForRelease;start=0;last=0;id=0;
        return why;
    }
    // The worker polls this even without a new coordinate frame. An IRQ
    // gap or a read error must never turn a stale press into a clean Up.
    Contact poll(uint64_t ns,bool readError,uint64_t &elapsed) {
        elapsed=0;
        if(!active) {
            if(readError)blocked=true;
            return None;
        }
        if(readError || ns<last || ns-start>=maxDurationNs)
            return finish(Cancel,true,ns,elapsed);
        return None;
    }
    Contact accept(unsigned n,unsigned key,unsigned x,unsigned y,unsigned w,unsigned h,uint64_t ns,uint64_t &elapsed) {
        elapsed=0;
        if(!active){
            if(!n){blocked=false;return None;}
            if(blocked || n!=1 || !ns || !region(x,y,w,h)){blocked=true;return None;}
            active=true;id=key;start=last=ns;return Down;
        }
        bool bad=ns<=last || ns-start>=maxDurationNs || n>1 || w!=1440 || h!=3200 ||
                 (n && (id!=key || !region(x,y,w,h)));
        if(n && !bad){last=ns;return None;}
        return finish(bad?Cancel:Up,n>0,ns,elapsed);
    }
};
}
