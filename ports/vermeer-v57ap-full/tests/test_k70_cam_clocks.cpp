// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70Imx355Clocks.h"
#include <cassert>
#include <cstdio>
#include <map>
using namespace K70Slot2;
struct TestIo {
    std::map<unsigned,unsigned> g,h,i;
    unsigned fail=0,checks=0,blocked=0,cciReads=0;
    bool coreIsLinked=false;
    TestIo(){
        for(unsigned off:Gates)g[off]=ClkOff;
        h[Top]=0x22f801;h[TopCfg]=0x8000;h[Sleep]=h[Gdsc]=ClkOff;
        for(unsigned off:Roots){h[off]=ClkOff;h[off+4]=0;}
        for(unsigned off:Branch)h[off]=ClkOff;
        i[0]=0x10070000;
    }
    unsigned gcc(unsigned off){assert(g.count(off));return g[off];}
    void wait(){}
    bool toggle(unsigned off,bool on){
        assert(g.count(off));
        if(on && ++checks==fail)return false;
        assert(bool(g[off]&1)!=on);g[off]=on?1:ClkOff;return true;
    }
    bool mapCC(){assert(g[4]==1 && g[0x28]==1);return ++checks!=fail;}
    bool mapCci(){return ++checks!=fail;}
    unsigned cci(unsigned n){
        ++cciReads;assert(h[Branch[4]]==1 && up(h[Top],h[TopCfg]));return i[n];
    }
    unsigned cc(unsigned n){assert(h.count(n) && g[4]==1);return h[n];}
    void set(unsigned n,unsigned v){
        assert(h.count(n) && g[4]==1);
        if(n==Top){
            h[n]=(v&1)?0x22f801:0xf822f800;h[TopCfg]=(v&1)?0x8000:0x4070000;
            return;
        }
        for(unsigned off:Roots){
            if(n==off+4){h[n]=v;return;}
            if(n==off){h[n]=v&~1u;return;}
        }
        if(n==Branch[0] && coreIsLinked)return;
        if(n==blocked && (v&1))h[n]=v|ClkOff;
        else h[n]=(v&1)?1:ClkOff;
    }
};
int main(){
    Survey s={};for(auto &g:s.gcc)g=ClkOff;
    assert(!up(0xf822f800,0x80000000) && up(0xf822f800,0x4070000));
    assert(down(0x22f801,0x8000) && !down(0x22f801,0x18000));
    for(unsigned t=0;t<16;t++){
        TestIo io;
        if(t<9)io.fail=t;
        if(t==9)io.i[0]=0x10080000;
        if(t==10)io.i[0x604]=1;
        if(t==11)io.i[0xc0c]=0x1000;
        if(t==12)io.h[Branch[4]]=1;
        if(t==13)io.h[TopCfg]=0;
        if(t==14)io.blocked=Branch[4];
        if(t==15)io.g[0x28]=1;
        auto g=io.g,h=io.h;
        ClockLog rec={};ClockSet<TestIo> set={io,rec};
        const int rc=set.prepare(s);
        assert((rc==0)==(t==0));
        if(!rc)assert(set.clock() && set.stopClock());
        if(t>0 && (t<9 || t>=12))assert(!io.cciReads);
        assert(!set.close() && rec.closed && g==io.g && h==io.h);
    }
    for(unsigned i=0;i<4;i++){
        TestIo io;io.coreIsLinked=true;io.h[Branch[0]]=0;
        io.h[Roots[0]]=i==1?ClkOff:0;io.h[Roots[0]+4]=i==2?0:1;
        if(i==3)io.blocked=Branch[1];
        ClockLog rec={};ClockSet<TestIo> set={io,rec};
        int rc=set.prepare(s);
        assert((rc==0)==!i);
        if(i)assert(!io.cciReads);
        assert(!set.close() && io.h[Branch[0]]==0);
    }
    ClockLog r={};r.version=0x10070000;r.mask[0]=1u<<24;
    assert(freeBus(r));
    for(unsigned n=0;n<32;++n){
        ClockLog v=r;v.status[0]=1u<<n;assert(!freeBus(v));
        v=r;v.status[1]=1u<<n;assert(!freeBus(v));
        v=r;v.mask[0]|=1u<<n;assert(freeBus(v)==(n==24));
        v=r;v.mask[1]=1u<<n;assert(!freeBus(v));
    }
    puts("PASS: clock ownership, power status, no early CCI, rollback on 15 failures, linked core and reset ACK filter, host only");
}
