// SPDX-License-Identifier: BSD-2-Clause-Patent
#define K70_DUAL_HELPERS_ONLY 1
#include "test_k70_cam_dual.cpp"
#include "K70CameraRxJoin.h"
#include <initializer_list>
namespace R=Receiver;
struct Bus:Shadow{
    unsigned rxWrites=0,reject=0;
    void set(unsigned a,unsigned word){
        if(a!=R::A && a!=R::B && a!=R::Cmd && a!=R::Cmd+4){Shadow::set(a,word);return;}
        if(++rxWrites==reject){if(a==R::Cmd)v[a/4]=ClkOff|1;return;}
        if(a==R::A || a==R::B){
            assert(cc(R::Cmd+4)==R::Config && (word&~(ClkOff|1))==0);
            v[a/4]=(word&1)?1:ClkOff;
            v[R::Cmd/4]=((cc(R::A)|cc(R::B))&1)?0:ClkOff;
        }else if(a==R::Cmd+4){
            assert(cc(R::A)==ClkOff && cc(R::B)==ClkOff && (!word || word==R::Config));v[a/4]=word;
        }else assert(word==(ClkOff|1));
    }
};
struct Case {
    Bus b;
    ClockLog log={};ClockSet<Bus> group{b,log};
    Source zero{0},three{1};Dual::State p={};Receiver::Result r={};
    Dual::Pair<Bus,Source,Bus> pair{b,group,zero,three,b,p};
    Receiver::Joint<decltype(pair)> rx{pair,r};
    Case(){
        group.opened=true;group.global=6;for(auto &x:log.globalRunning)x=1;
        assert(!pair.start() && pair.both() && b.writes==6);
    }
};
int main(){
    {
        Case c;
        Receiver::Joint<decltype(c.pair),true> armed{c.pair,c.r};
        assert(!armed.start() && armed.stable());
        armed.sourced=true;
        assert(!armed.stable() && armed.stop()==-15);
        c.b.v[Branch[5]/4]=1;c.group.gates=6;c.log.loaded=true;
        c.b.v[(Roots[4]+4)/4]=1;
        assert(armed.stable());
        c.b.v[(Roots[4]+4)/4]=0x101;
        assert(!armed.stable());
        c.b.v[(Roots[4]+4)/4]=1;
        c.group.gates=5;assert(!armed.stable());
        armed.sourced=false;assert(!armed.stable());
        c.b.v[Branch[5]/4]=ClkOff;
        assert(armed.stable() && !armed.stop() && !c.pair.stop());
    }
    {
        Case t;auto &r=t.r;
        assert(!t.rx.start() && t.rx.stable() && r.checks==3 && r.step==4);
        assert(t.rx.start() && r.active==3 && r.selected==0x100105);
        assert(!t.rx.stop() && !t.rx.selected && !t.rx.claims && r.unwound==3 && !r.retired);
        assert(t.b.rxWrites==8 && !t.pair.stop() && t.p.shutdown==2);
    }
    for(unsigned i=1;i<=8;++i){
        Case t;t.b.reject=i;
        const int start=t.rx.start(),stop=t.rx.stop();
        assert(start || stop);
        if(!stop)assert(!t.rx.selected && !t.rx.claims && !t.pair.stop());
        else assert(t.rx.selected || t.rx.claims);
    }
    for(unsigned off:Rx::peer){
        Case t;t.b.v[off/4]|=1;
        assert(t.rx.start() && !t.b.rxWrites && !t.rx.selected);
    }
    for(unsigned j=0;j<4;++j)for(unsigned i=0;i<32;i++){
        Case t;assert(!t.rx.start());t.b.v[Front::root[j]/4+1]^=1u<<i;
        assert(!t.rx.stable());
    }
    puts("host RX clock: 2 owned branches, 8 dropped stores, 9 peer conflicts, 128 changed words");
}
