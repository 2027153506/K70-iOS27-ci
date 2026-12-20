// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only bus trace and failure injection. No optical input or frame generator.
#include "K70CameraDphyActive.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
struct Bus {
    unsigned a[0x1100/4]={},issued=0,drop=0,delays=0,paused=0;
    bool live=true;
    bool owned(){return live;}
    unsigned &at(unsigned r){assert(!(r&3) && r<0x1100);return a[r/4];}
    unsigned read(unsigned r){return at(r);}
    void delay(unsigned us){assert(us==1 || us==20);if(us==1)++delays;else ++paused;}
    bool replace(unsigned r,unsigned from,unsigned to){
        assert(live && at(r)==from && Dphy::transition(r,from,to));
        if(r!=Rx::Common)assert(at(Rx::Common)==1);
        if(to==2 && r==Rx::Common){
            assert(at(Rx::Lane)==0xd5 && at(Rx::Ctrl)==1 && at(0x101c)==0x7a);
            for(auto t:Settle::reg)assert(at(t)==28);
        }
        if(++issued==drop)return false;
        at(r)=to;return true;
    }
};
static void run(unsigned drop){
    Bus b;b.drop=drop;
    Dphy::Activation s={};Dphy::Session<Bus> h{b,s};
    s.rc=h.start();
    if(drop && drop<=94)assert(s.rc<0 && !h.live());
    else assert(!s.rc && s.stable==2 && s.checked==87 && s.commands==6 && b.issued==94 && h.live() && b.delays==7);
    auto n=b.issued;assert(h.start()<0 && b.issued==n);
    s.close=h.stop();
    if(drop>94){
        assert(s.close<0 && !s.restored);
        return;
    }
    assert(!s.close && !s.dirty && s.restored && !h.live());
    for(auto v:b.a)assert(!v);
    if(!drop)assert(s.cleared==71 && s.reset==1 && b.issued==166 && b.delays==8);
}
int main(){
    run(0);
    for(unsigned n=1;n<=166;n++)run(n);
    assert(!Dphy::transition(0x102c,0,0xff) && !Dphy::transition(0x1090,0,1) &&
           !Dphy::transition(Rx::Lane,0,0x55) && !Dphy::transition(Rx::Common,0,2) &&
           !Dphy::transition(0x94,0,0xd7) && !Dphy::transition(8,0,0x10));
    for(unsigned i=0;i<Dphy::WithSkew;i++){
        Bus b;Dphy::Activation s={};Dphy::Session<Bus> h{b,s};
        b.at(Dphy::lane(i).reg)=1;
        assert(h.start()<0 && !b.issued && !h.stop());
    }
    for(unsigned n=0;n<3;n++){
        Bus b;Dphy::Activation s={};Dphy::Session<Bus> h{b,s};
        assert(!h.start());
        if(!n)b.live=false;
        if(n==1)b.at(8)=0x81;
        if(n==2)b.at(Rx::Lane)=0x80;
        assert(h.stop()<0 && !s.restored);
        if(n==0)assert(b.issued==94);
        if(n==1)assert(b.at(8)==0x81 && s.dirty==1);
        if(n==2)assert(b.at(Rx::Lane)==0x80 && s.dirty==1);
    }
    std::puts("HOST ONLY: DPHY2 reset / four lanes / clock, 166 failed writes and 103 occupied fields rejected");
}
