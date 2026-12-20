// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraDeferred.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2::Deferred;
struct Port {
    int bad;
    bool on=false;
    unsigned enables=0,masks=0,checks=0,visits=0,passes=0;
    bool ready(){return bad!=1 && (!masks || bad!=10);}
    bool disabled(){return !on && bad!=2 && (!masks || bad!=11);}
    bool quiet(){++visits;return bad!=3 && !(bad==6 && visits==3) && !(bad==9 && masks);}
    int enable(){++enables;on=true;return bad==4?-1:0;}
    void pause(){}
    bool active(){++passes;return on && !(bad==5 && passes==2);}
    int mask(){++masks;if(bad!=8)on=false;return bad==7?-1:0;}
    int check(){++checks;return on || checks<3?-1:0;}
};
int main(){
    for(int i=0;i<12;i++){
        Port p{i};Log s{};Standby<Port> d{p,s};
        s.rc=d.run();
        if(!i)assert(!s.rc && s.attempt && s.restored && s.active==2 && s.quiet==2 &&
            s.polls==3 && s.disabled && !s.enable && !s.mask && !s.verify);
        else assert(s.rc);
        if(i>=1 && i<=3)assert(!p.enables && !p.masks);
        else assert(p.enables==1 && p.masks==1 && s.polls==(i==8?40:3));
        assert((i==8)==p.on);
        assert((i==0 || (i>=4 && i<=6))==(s.restored==1));
        assert(d.run() && p.enables<=1 && p.masks<=1);
    }
    std::puts("host deferred CSID: two live checks and 11 rejected sequences");
}
