// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host interrupt protocol tests. No DMA address is submitted or data generated.
#include "K70CameraIrqQueue.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
using namespace K70Slot2;
using namespace RdiIrq;
struct Port {
    Queue *queue=nullptr;
    unsigned gen=3,seen=0,masks=0,wakes=0,writes=0,fail=0,invalid=0,lose=0;
    unsigned path=RdiArm::Update,top=I::TopPath,done=0,bus=0,bad=0,fault=0;
    uint64_t tick=1,sof=0,eof=0;
    bool recursive=false,interruptClose=false,revoke=false;
    bool readyMasked(unsigned g){return g==gen && !revoke;}
    bool maskOnly(unsigned g){++masks;return g==gen;}
    void wake(){++wakes;}
    bool current(unsigned g){
        if(++seen==lose)revoke=true;
        return g==gen && !revoke;
    }
    uint64_t ticks(){
        if(recursive){recursive=false;assert(queue->irq(*this)==-20);}
        if(interruptClose){interruptClose=false;assert(!queue->close(*this,gen));}
        return tick++;
    }
    unsigned faults(){return fault;}
    unsigned csid(unsigned r){
        if(r==I::Top)return top;
        if(r==I::Rdi)return path;
        if(r==I::Done)return done;
        if(r==I::Rx)return bad;
        if(r==Qsof)return unsigned(sof);
        if(r==Qeof)return unsigned(eof);
        if(r==Qsof+4 || r==Qeof+4)return invalid?invalid++:0;
        assert(r==Ping || r==Pong || r==Shape);
        return 0;
    }
    unsigned vfe(unsigned r){
        if(r==I::Bus)return bus;
        assert(r==I::Consumed && done);return 0x1000;
    }
    bool clear(unsigned g,unsigned i,unsigned bits){
        assert(!revoke && gen==g && i<4 && bits);
        if(writes==0)assert(i==0 && bits==top);
        else if(done)assert(i==2 && bits==done);
        else assert(i==3 && bits==path);
        return ++writes!=fail;
    }
    bool commit(unsigned g){assert(g==gen && writes==2);return ++writes!=fail;}
};
int main(){
    for(unsigned bit=0;bit<32;bit++){
        const unsigned n=1u<<bit;
        for(unsigned field=0;field<5;field++){
            Port p;Observation o={};
            if(!field && n==I::TopPath)continue;
            if(field==1 && (n==RdiArm::Update || (n&I::PathBits)))continue;
            unsigned *ptr[]={&p.top,&p.path,&p.done,&p.bus,&p.bad};
            *ptr[field]|=n;
            assert(capture(p,3,o)<0 && !o.edge.tick && !p.writes);
        }
    }
    for(unsigned i=1;i<=3;i++){
        Port p;Observation o={};p.fail=i;
        assert(capture(p,3,o)<0 && !o.edge.tick && p.writes==i);
    }
    Port baseline;Observation first={};
    assert(!capture(baseline,3,first) && baseline.seen>=10);
    for(unsigned i=1;i<=baseline.seen;i++){
        Port p;Observation o={};p.lose=i;
        assert(capture(p,3,o)<0 && !o.edge.tick);
    }
    {Port p;Observation o={};p.path=16;p.invalid=1;
     assert(capture(p,3,o)==-5 && !p.writes);}
    for(unsigned fault:{1u,0x200u,0x400u,0x80000000u}){
        Port p;Observation o={};p.fault=fault;
        assert(capture(p,3,o)<0 && !p.writes);
    }
    Queue q{};Port p;p.queue=&q;
    assert(!q.begin(p,0) && !q.begin(p,4) && q.irq(p)==-21);
    assert(q.begin(p,3) && !q.begin(p,3));
    Observation m={};
    assert(!q.pop(3,m) && q.pop(2,m)<0);
    Timeline time{};time.gen=3;
    for(unsigned i=0;i<MaxDepth*4;i++){
        p.writes=0;
        assert(!q.irq(p) && p.writes==3);
        assert(q.pop(3,m)==1 && time.valid(m) && !time.valid(m) && !q.pop(3,m));
    }
    // The SOF and EOF hardware timestamps and the ISR tick must all agree.
    p.path=16;p.sof=41;p.writes=0;
    assert(!q.irq(p) && q.pop(3,m)==1 && time.valid(m));
    p.path=8;p.eof=99;p.writes=0;
    assert(!q.irq(p) && q.pop(3,m)==1);
    auto changed=m;changed.first++;
    assert(!time.valid(changed) && time.valid(m));
    p.path=0;p.top=I::TopDone;p.done=I::Group12;p.writes=0;
    assert(!q.irq(p) && q.pop(3,m)==1);
    changed=m;changed.last--;
    assert(!time.valid(changed) && time.valid(m) && !time.valid(m));
    assert(q.close(p,3) && q.irq(p)<0 && !q.begin(p,3));
    Port a;a.queue=&q;a.gen=4;
    assert(q.begin(a,4));
    for(unsigned i=0;i<MaxDepth;i++){a.writes=0;assert(!q.irq(a));}
    assert(q.irq(a)==-22 && q.pop(4,m)<0 && a.masks==1 && q.close(a,4));
    a.gen=5;a.writes=0;
    assert(q.begin(a,5));a.recursive=true;
    assert(q.irq(a)<0 && q.pop(5,m)<0 && q.error()==-20 && q.close(a,5));
    a.gen=6;a.writes=0;
    assert(q.begin(a,6));a.interruptClose=true;
    assert(q.irq(a)<0 && q.state()==Queue::Closed && q.close(a,6));
    puts("HOST ONLY: scoped IRQ clears, stale timestamps, overflow, reentry, revoke and close");
}
