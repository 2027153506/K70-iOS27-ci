// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only clock ownership and cleanup tests, no peripheral I/O.
#include "K70CameraDual.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
struct Shadow {
    unsigned v[0x20000/4]={},fabric[6]={},writes=0,drop=0;
    bool available=true;
    Shadow(){
        v[Top/4]=0xf822f800;v[TopCfg/4]=0x4070000;
        v[Front::bank/4]=0xf822f800;v[Front::bank/4+1]=0x4070000;
        for(auto x:Rx::peer)v[x/4]=ClkOff;
        for(unsigned i=0;i<7;i++)v[Front::gate[i]/4]=i<4?ClkOff:1;
        for(unsigned i=0;i<3;i++)v[Front::root[i]/4]=ClkOff;
        v[Front::root[3]/4+1]=IFE::Island<Shadow>::Rate466;
        v[Branch[2]/4]=1;v[Branch[5]/4]=ClkOff;
        for(auto &x:fabric)x=1;
    }
    unsigned gcc(unsigned reg){
        for(unsigned i=0;i<6;i++)if(reg==Gates[i])return fabric[i];
        assert(false);return ~0u;
    }
    void wait(){}
    bool stable(){return available;}
    unsigned cc(unsigned a){assert(!(a&3) && a<sizeof v);return v[a/4];}
    void set(unsigned a,unsigned word){
        for(unsigned i=1;i<=2;i++){
            auto cmd=Front::root[i],gate=Front::gate[i==1?1:3];
            auto cfg=i==1?Rate::TimerCfg:0x100105u;
            if(a!=cmd && a!=cmd+4 && a!=gate)continue;
            if(++writes==drop){if(a==cmd)v[a/4]=ClkOff|1;return;}
            if(a==gate){
                assert(cc(cmd+4)==cfg);
                v[a/4]=(word&1)?1:ClkOff;v[cmd/4]=(word&1)?0:ClkOff;
            }else if(a==cmd+4){
                assert(cc(gate)==ClkOff && (!word || word==cfg));v[a/4]=word;
            }else assert(word==(ClkOff|1));
            return;
        }
        assert(false);
    }
};
struct Source {unsigned idx;bool live=true;bool stable(){return live;}};
struct Test {
    Shadow b;
    ClockLog clocks{};
    ClockSet<Shadow> group{b,clocks};
    Source a{0},d{1};
    Dual::State result{};
    Dual::Pair<Shadow,Source,Shadow> clock{b,group,a,d,b,result};
    Test(){
        group.opened=true;group.global=6;
        for(auto &x:clocks.globalRunning)x=1;
    }
};
#ifndef K70_DUAL_HELPERS_ONLY
int main(){
    {
        Test x;auto &p=x.clock;
        assert(!p.start() && p.both() && p.start()<0 && x.result.verified==3);
        assert(x.b.writes==6 && !p.stop() && p.stop()<0 && x.b.writes==12);
        assert(!p.timerLive && !p.coreLive && x.result.shutdown==2);
        for(unsigned i=0;i<3;i++)assert(x.b.cc(Front::root[i])==ClkOff && !x.b.cc(Front::root[i]+4));
    }
    for(unsigned i=0;i<6;i++){
        Test x;x.b.fabric[i]=0;
        assert(x.clock.start()<0 && !x.b.writes);
        Test y;assert(!y.clock.start());y.b.fabric[i]=0;
        assert(!y.clock.both());
    }
    for(unsigned i=1;i<=12;i++){
        Test x;x.b.drop=i;int rc=x.clock.start(),close=x.clock.stop();
        assert((i<=6 && rc) || (i>6 && !rc && close));
    }
    for(unsigned i=0;i<3;++i){
        Test x;assert(!x.clock.start());
        if(i==0)x.a.live=false;
        if(i==1)x.d.live=false;
        if(i==2)x.b.available=false;
        assert(!x.clock.both());
    }
    for(unsigned i=0;i<9;i++){
        Test t;t.b.v[Rx::peer[i]/4]=1;
        assert(t.clock.start()<0 && !t.b.writes);
    }
    for(unsigned i=0;i<32;++i)for(unsigned j=0;j<4;++j){
        Test x;assert(!x.clock.start());
        x.b.v[Front::root[j]/4+1]^=1u<<i;
        assert(!x.clock.both());
    }
    puts("HOST ONLY: concurrent IFE0 CSID0 timer, 12 dropped writes, 128 changed source words, 9 peers, 2 PLL and IFE loss");
}
#endif
