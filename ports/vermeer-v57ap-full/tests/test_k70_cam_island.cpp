// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host only. No image memory, peripheral register or sensor access.
#include "K70Imx355Island.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2;
struct Shadow {
    unsigned fail=0,step=0;
    uint32_t cells[0x20000/4]={};
    void wait(){}
    uint32_t cc(unsigned o)const{assert(!(o&3) && o<0x20000);return cells[o/4];}
    void set(unsigned off,unsigned val){
        auto &v=cells[off/4];
        if(++step==fail)return;
        if(off==Front::bank){
            assert(((val^v)&~1u)==0);
            v=(val&1)?0x22f801:0xf822f800;
            cells[(off+4)/4]=(val&1)?0x4088000:0x4070000;
        }else if(off==Front::root[3])v=val&~1u;
        else if(off==Front::root[3]+4)v=val;
        else {
            assert(off==Front::gate[4] || off==Front::gate[5] || off==Front::gate[6]);
            assert(up(cc(Front::bank),cc(Front::bank+4)));
            v=val&1?1:ClkOff;
            cells[Front::root[3]/4]=((cc(Front::gate[5])|cc(Front::gate[6]))&1)?0:ClkOff;
        }
    }
    Shadow(){
        cells[Top/4]=0xf822f800;cells[TopCfg/4]=0x4070000;
        for(unsigned x:Front::gate)cells[x/4]=ClkOff;
        for(unsigned x:IFE::lite)cells[x/4]=ClkOff;
        for(unsigned x:IFE::pd){cells[x/4]=0x22f801;cells[x/4+1]=0x4088000;}
        cells[Front::root[3]/4]=ClkOff;
        cells[Branch[2]/4]=1;
    }
};
int main(){
    for(unsigned i=0;i<=7;i++){
        Shadow io;io.fail=i;
        ClockLog log={};ClockSet<Shadow> c={io,log};c.opened=true;
        IFE::IslandLog trace={};IFE::Island<Shadow> island={io,c,trace};
        if(i==7)io.cells[IFE::pd[2]/4]=0x80000000;
        int rc=island.start();
        if(!i)assert(!rc && trace.on && island.stable());
        if(i==1 || i==2 || i==4 || i==5 || i==6 || i==7)assert(rc);
        if(i==7){assert(!io.step);continue;}
        assert(!island.stop() && trace.off);
        assert(down(io.cc(Front::bank),io.cc(Front::bank+4)));
        assert(!io.cc(Front::root[3]+4));
        for(unsigned x:Front::gate)assert(io.cc(x)==ClkOff);
    }
    struct Parent {
        unsigned idx=1,bad=0,calls=0;
        bool stable(){return ++calls!=bad;}
    };
    for(unsigned i=0;i<8;i++){
        Shadow io;ClockLog l={};ClockSet<Shadow> c={io,l};c.opened=true;
        IFE::IslandLog log={};IFE::Island<Shadow> high={io,c,log};
        Parent owner;owner.bad=i;
        if(i==7)owner.idx=0;
        int rc=high.start466(owner);
        if(!i)assert(!rc && high.stable() && log.rootOn==0x100601);
        else assert(rc);
        if(i==7 || i==1)assert(!io.step);
        assert(!high.stop() && !io.cc(Front::root[3]+4));
        assert(down(io.cc(Front::bank),io.cc(Front::bank+4)));
    }
    {
        Shadow io;ClockLog l={};ClockSet<Shadow> c={io,l};c.opened=true;
        IFE::IslandLog log={};IFE::Island<Shadow> high={io,c,log};
        Parent parent;
        assert(!high.start466(parent));
        io.cells[Front::root[3]/4+1]=0x100105;
        assert(high.stop()==-17 && high.owned && high.rooted && io.cc(Front::root[3]+4)==0x100105);
    }
    puts("HOST ONLY: IFE0 PLL3 clock, refusal with wrong owner, stale guard, changed root and shutdown");
    puts("PASS: IFE0 off, idle, peer conflicts and partial startup rollback, no hardware");
}
