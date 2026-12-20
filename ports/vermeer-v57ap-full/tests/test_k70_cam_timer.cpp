// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host only: test both dedicated roots independently. Reject busy peers.
#include "K70CameraTimer.h"
#include <cstdio>
#include <initializer_list>
#include <cassert>
using namespace K70Slot2;
using namespace K70Slot2::Rate;
template<bool receiver> struct Port {
    static constexpr unsigned cmd=receiver?0x13ca8:0x15bec;
    static constexpr unsigned gate=receiver?0x13dd4:0x15d18;
    static constexpr unsigned config=receiver?0x100105:0x100202;
    unsigned idx=0;
    unsigned v[0x20000/4]={},writes=0,drop=0;
    bool locked=true;
    Port(){
        v[Top/4]=0xf822f800;v[TopCfg/4]=0x4070000;
        v[Front::bank/4]=0x22f801;v[Front::bank/4+1]=0x4088000;
        for(auto x:Rx::peer)v[x/4]=ClkOff;
        for(auto x:Front::gate)v[x/4]=ClkOff;
        v[cmd/4]=ClkOff;v[Branch[2]/4]=1;v[0x3000/4]=0x100;
        if(receiver){
            v[Front::bank/4]=0xf822f800;v[Front::bank/4+1]=0x4070000;
            v[Front::root[3]/4+1]=1;
            for(unsigned i=4;i<7;i++)v[Front::gate[i]/4]=1;
        }
    }
    unsigned cc(unsigned x)const{assert(!(x&3) && x<sizeof v);return v[x/4];}
    void wait(){}
    bool stable()const{return locked;}
    void set(unsigned x,unsigned y){
        assert(x==gate || x==cmd || x==cmd+4);
        if(++writes==drop){
            if(x==cmd)v[x/4]=ClkOff|1;
            return;
        }
        if(x==gate){
            assert(cc(cmd+4)==config);
            v[x/4]=y&1?1:ClkOff;v[cmd/4]=y&1?0:ClkOff;return;
        }
        assert(cc(gate)==ClkOff);
        if(x==cmd+4){assert(!y || y==config);v[x/4]=y;return;}
        assert(x==cmd && y==(1u|ClkOff));
    }
};
template<bool receiver> struct Unit {
    using Port=::Port<receiver>;
    Port io;ClockLog common={};ClockSet<Port> g={io,common};
    Log s={};Dedicated<Port,Port,receiver> t={io,g,io,s};
    Unit(){g.opened=true;}
};
template<bool receiver> void exercise(){
    using Fixture=Unit<receiver>;
    constexpr unsigned cmd=Port<receiver>::cmd,gate=Port<receiver>::gate;
    for(unsigned i=0;i<=6;i++){
        Fixture f;f.io.drop=i;
        int rc=f.t.start();int end=f.t.stop();
        if(!i){
            assert(!rc && !end && f.s.phase==4 && f.s.cfg==Port<receiver>::config && !f.s.command && f.s.active==1);
            assert(f.s.restored && f.s.ended==ClkOff && !f.s.final && f.s.stopped==ClkOff && f.io.writes==6);
            assert(f.t.start() && !f.t.stop());
        }else assert(rc || end);
        if(i>=4)assert(end && !f.s.restored);
    }
    for(auto x:Rx::peer){
        Fixture f;f.io.v[x/4]|=1;
        assert(f.t.start() && !f.io.writes && !f.t.stop());
    }
    for(auto x:Front::gate){
        Fixture f;f.io.v[x/4]^=1;
        assert(f.t.start() && !f.io.writes && !f.t.stop());
    }
    {Fixture f;f.io.locked=false;assert(f.t.start() && !f.io.writes);}
    {Fixture f;assert(!f.t.start());f.io.locked=false;assert(!f.t.stable() && !f.t.stop() && f.s.restored);}
    {Fixture f;assert(!f.t.start());f.io.v[cmd/4+1]^=0x200;
        // No overwrite when the parent changed.
        f.io.v[gate/4]=ClkOff;f.io.v[cmd/4]=ClkOff;
        assert(f.t.stop() && f.io.cc(cmd+4)!=0 && !f.s.restored);}
    {Fixture f;f.io.idx=1;assert(f.t.start() && !f.io.writes);}
    {Fixture f;f.io.v[Front::bank/4]^=1u;assert(f.t.start() && !f.io.writes);}
    if(receiver){
        Fixture f;f.io.v[Front::root[3]/4+1]=0x100601;assert(f.t.start() && !f.io.writes);
    }
    for(unsigned field:{cmd,cmd+4,gate}){
        for(unsigned j=0;j<32;j++){
            Fixture f;f.io.v[field/4]^=1u<<j;
            assert(f.t.start() && !f.io.writes);
        }
    }
}
int main(){
    exercise<false>();exercise<true>();
    puts("HOST ONLY: CSID0 PLL0 main divider, require IFE0, reject 96 altered initial bits");
    puts("HOST ONLY: CSI2 timer PLL0 even divider, all six writes, peer conflicts, lost owner and unwind");
}
