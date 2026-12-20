// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70Imx355Survey.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
int main(){
    static_assert(VioPpid==0x1c8,"DT OCP phandle");
    Survey s={};assert(!noChange(s,s));
    s.rsc=1;s.ldob8=1;s.apid=1;assert(noChange(s,s));
    s.db=-1;assert(!noChange(s,s));s.db=0;
    s.vio={4,1,0,0,8,7,7};
    assert(s.vio.mv()==1800 && s.vio.off() && !s.vio.active());
    auto other=s;other.vio.status=0x80;
    assert(!other.vio.active()&&!other.vio.off()&&!noChange(s,other));
    other.vio.enable=0x80;assert(other.vio.active()&&!noChange(s,other));
    other.vio.lo=0;assert(!other.vio.active());
    for(auto &p:s.pin){
        assert(s.pinsIdle());p.ctl=0x200;assert(!s.pinsIdle());
        p.ctl=0x4;assert(!s.pinsIdle());p.ctl=0x1000;assert(!s.pinsIdle());
        p.ctl=0;p.irq=1;assert(!s.pinsIdle());p.irq=0;
    }
    for(unsigned i=0;i<6;i++){other=s;other.gcc[i]=1;assert(!noChange(s,other));}
    other=s;other.pin[3].out=2;assert(!noChange(s,other));
    other=s;other.rc=-1;assert(!noChange(s,other));
    puts("PASS: offline-only GPIO and regulator status guards");
}
