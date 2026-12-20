// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraDmaWindow.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2::DmaWindow;
using K70Imx::Mapped;
alignas(16384) static uint8_t data[M::Buffers][K70Imx::Alloc];
struct Port {
    int bad=0;
    bool claim=false,locked=true,posted=false,done=false;
    unsigned ops=0,barriers=0;
    bool held(unsigned g){return g==1 && locked && bad!=1;}
    bool owns(unsigned g){return held(g) && claim && bad!=2;}
    bool acquire(unsigned g){return held(g) && !claim && (claim=true);}
    bool release(unsigned g){if(!owns(g) || bad==3)return false;claim=false;return true;}
    bool same(const M::Window &w,const Mapped &m){return w.matches(m) && bad!=4;}
    bool view(unsigned g,unsigned i,M::Window &w){
        w={data[bad==5?0:i],K70Imx::Alloc,g,i,true};return bad!=6;
    }
    unsigned lineSize(){return bad==7?24:64;}
    bool safeForCpu(unsigned g,unsigned i){
        return owns(g) && i<M::Buffers && bad!=8 && (!posted || done);
    }
    bool ready(unsigned g,unsigned i){return owns(g) && !i && bad!=9;}
    bool drained(unsigned g,unsigned i,const Mapped &m){return owns(g) && !i && m.iova==M::base(i) && done && bad!=10;}
    void barrier(){assert(!locked);++barriers;}
    void maintain(uint8_t *p,bool){
        assert(!locked && p>=data[0] && p<data[M::Buffers-1]+M::MapBytes);
        ++ops;
    }
    bool current(const M::Window &w,const Mapped &m){return !locked && claim && w.matches(m) && !(bad==11 && ops>40);}
    bool change(M::Ownership &slot,const M::Window &w,const Mapped &m,bool cpu){
        assert(locked && owns(1));locked=false;
        if(!cpu)slot.markTail(w);
        int rc=slot.transition(*this,w,m,cpu);
        if(cpu && bad==12)w.cpu[K70Imx::Bytes]^=1;
        locked=true;
        return !rc && bad!=13;
    }
};
static void trial(int bad){
    Port p{bad};Log s{};M::Binding b{};
    b.valid=true;b.generation=1;b.mask=7;b.checks=6;
    for(unsigned i=0;i<3;i++)b.slots[i]={M::base(i),K70Imx::Alloc,1,true,true};
    if(bad==14)b.slots[0].iova+=16384;
    if(bad==15)b.revoked=1;
    if(bad==16)b.checks=7;
    if(bad==17)b.slots[1].guarded=false;
    Session<Port> x{p,s};
    if(x.begin(1,b)){assert(bad==1 || bad==2 || (bad>=4 && bad<=7) || bad>=14);return;}
    assert(b.checks==9 && s.views==3 && x.begin(1,b));
    unsigned word=7;
    assert(!x.destination(0,1,word) && !word && x.recover(0));
    assert(x.prepare(0,0) && x.prepare(0,2) && x.prepare(3,1));
    if(x.prepare(0,1)){assert(bad==8 || bad==11 || bad==13);return;}
    assert(x.prepare(0,1) && !x.destination(0,2,word) && !word && x.end());
    assert(x.prepared(0,1,word) && word==(M::base(0)>>8) && !s.posted);
    assert(!x.prepared(0,2,word) && !word && !s.posted);
    assert(!x.prepared(2,3,word) && !word && !s.posted);
    assert(!s.posted && x.candidate(0,1,word)==(bad!=9) && !s.posted);
    assert(!x.candidate(0,2,word) && !word && !s.posted);
    if(!x.destination(0,1,word)){assert(bad==9);return;}
    assert(s.posted==1 && word==(M::base(0)>>8));
    unsigned duplicate=0;
    assert(!x.candidate(0,1,duplicate) && !duplicate && s.posted==1);
    assert(!x.prepared(0,1,duplicate) && !duplicate && s.posted==1);
    assert(word==(M::base(0)>>8) && !x.destination(0,1,word) && !word);
    p.posted=true;assert(x.recover(0) && x.end() && p.claim);
    p.done=true;
    if(x.recover(0)){assert(bad==10 || bad==12);assert(x.end());return;}
    assert(p.barriers==4 && p.ops==2*M::MapBytes/64);
    assert(s.guarded==1 && s.posted==1 && s.completed==1 && x.recover(0));
    if(x.end()){assert(bad==3);return;}
    assert(!bad && s.retired==1 && s.released && !p.claim && x.end());
}
int main(){
    for(int i=0;i<18;i++)trial(i);
    std::puts("host DMA window: one guarded slot, 17 refused stages");
}
