// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fail closed on an idle bus. These negative traces produce no image,
// packet, transfer completion or simulated success.
#include "K70CameraPulse.h"
#include "K70CameraGuard.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
using namespace Optical;
struct IdleBus {
    bool grant=false,up=true;
    unsigned calls=0,fault=0,start=0,stop=0,waited=0,drop=0,word=0,rx=0,top=0,clears=0;
    unsigned csid(unsigned r){
        switch(r){
        case Packet::Status:return rx;
        case Packet::Control:return Packet::Select;
        case Csid::Wires:return Csid::laneWord;
        case Csid::VcDt:return word;
        case 0x80:return 1;
        case 0x7c:return top;
        default:return 0;
        }
    }
    bool granted(){return grant;}
    bool current(){return up;}
    bool packetHeld(unsigned){return false;}
    bool retire(unsigned seen,unsigned prior){
        assert(stop==1 && seen==rx && prior==top && !clears);
        ++clears;rx=top=0;return true;
    }
    uint64_t now(){return 1000ull*waited;}
    bool wait(){return ++waited!=drop;}
    bool run(Access t){
        Commands c={};assert(command(t,c));++calls;
        if(t==Access::Start){
            assert(grant && ++start==1 && calls==2 && c.words[2]==0x01000139 && c.start==4 && c.load==0x510);
        }else if(t==Access::Stop){
            assert(start && ++stop==1 && c.words[2]==0x139 && c.q==0x500 && c.start==4);
        }else assert(c.q==0x600 && c.words[2]==0x12b && c.start==8 && c.done==K70Imx::M1Done);
        return calls!=fault;
    }
};
struct Trial {
    IdleBus b;
    PulseLog s={};
    OneShot<IdleBus> seq{b,s};
    void test(){
        s.rc=seq.start();s.close=seq.stop();
        assert(s.rc<0 && !s.ready && !b.clears);
    }
};
struct Mutex {
    bool held=false;unsigned calls=0,drop=0;
    bool acquire(){assert(!held);if(++calls==drop)return false;held=true;return true;}
    void release(){assert(held);held=false;}
};
int main(){
    Commands c={};assert(!command(Access(6),c));
    assert(!prepare(Mode,true,1,c) && !prepare(Mode,true,0,c));
    Trial x;x.test();assert(!x.b.calls && !x.s.attempt && !x.s.stopped);
    for(unsigned j=0;j<32;j++){
        Trial q;q.b.grant=true;q.b.word=1u<<j;q.test();assert(!q.b.calls && !q.s.attempt);
    }
    for(unsigned i=0;i<=5;i++){
        Trial a;a.b.grant=true;a.b.fault=i;a.test();
        if(i==1){assert(!a.s.attempt && !a.b.stop);continue;}
        assert(a.s.attempt && a.b.stop && a.s.stopAttempt);
        assert((!a.s.close)==(i<4));
        if(!i)assert(a.s.timed && a.s.drained==5 && a.s.off);
        assert(a.seq.start()<0 && a.seq.stop()<0 && a.b.start==1 && a.b.stop==1);
    }
    for(unsigned i=1;i<=255;i++){
        Trial a;a.b.grant=true;a.b.drop=i;a.test();assert(a.b.stop==1);
    }
    for(unsigned i=0;i<32;i++){
        Trial a;a.b.grant=true;a.test();a.b.rx=1u<<i;a.b.top=4;
        int rc=a.seq.releaseEvents();
        if((1u<<i)&(0x1ffu|(1u<<22)))assert(!rc && a.b.clears==1);
        else assert(rc<0 && !a.b.clears);
    }
    for(unsigned i=0;i<5;i++){
        Mutex m;m.drop=i;
        {
            Receiver::SessionLock<Mutex> g(m);
            assert(!g.gap([](){}));
            int r=g.outside([&](){return g.during([&](){
                assert(g.ready() && m.held);
                bool locked=g.gap([&](){assert(!m.held && !g.ready() && !g.gap([](){}));});
                return locked?0:-13;
            });});
            assert((r==0)==(!i));
        }
        assert(!m.held);
    }
    std::puts("HOST ONLY: no optical packets, 32 active paths, 255 wait failures, stop on lost start, 32 RX bits");
}
