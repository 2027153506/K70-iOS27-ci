// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fixed register vectors for CCI master 0. No camera images or service.
#include "K70Imx355Master.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2;
struct PortTest {
    unsigned csr[1024]={},writes=0,q=0,words[5]={},slot=0,fault=0;
    PortTest(){csr[0]=0x10070000;csr[0xc04/4]=ResetDone;}
    void wait(){}
    unsigned cci(unsigned n){assert(n<4096 && !(n&3));return csr[n/4];}
    void cwrite(unsigned n,unsigned v){
        assert(n<4096 && !(n&3));++writes;
        if(n==4){
            assert(v==0x3f1);
            csr[Irq/4]|=ResetDone;
            q=csr[0x404/4]=csr[0x11c/4]=0;
        }else if(n==Clear){assert(!(v&~0x1b000ff7u));csr[Irq/4]&=~v;}
        else if(n==0xc00){assert(v==1);}
        else if(n==0x34){assert(v==1);csr[Irq/4]|=1u<<25;}
        else if(n==0x410){
            assert(q<5);words[q++]=v;csr[0x404/4]=q;
        }else if(n==0x400){assert(q==5 && v==5);}
        else if(n==8){
            assert(v==2 && q==5 && words[1]==6 && words[3]==0x2a && words[4]==7);
            if(slot==0 || slot==1)assert(words[0]==0x101 && words[2]==0x0a302b);
            else assert(slot==3 && words[0]==0x371 && words[2]==0xf01b);
            if(fault==1)return;
            if(fault==2){csr[Irq/4]=1u<<28;return;}
            q=csr[0x404/4]=0;
            csr[Irq/4]=1;csr[0x11c/4]=fault==3?2:1;
            csr[0x118/4]=(slot==0?0x505621u:slot==1?0x165621u:0xe0026fu)^(fault==4?1:fault==5?256:0);
        }else{
            assert(n==M1Mask || (n>=0x100 && n<=0x110));
            csr[n/4]=v;
        }
    }
    static uint32_t get(void *p,uint32_t off){
        auto &b=*static_cast<PortTest*>(p);
        if(off==0x118)b.csr[0x11c/4]--;
        return b.cci(off);
    }
    static void put(void *p,uint32_t off,uint32_t v){static_cast<PortTest*>(p)->cwrite(off,v);}
};
template<unsigned S> void cases(){
    using M=Master<PortTest,0>;
    static_assert(M::Events==0x1b000ff7u,"m0 events");
    constexpr auto p=K70Ports::all[S];
    for(unsigned i=0;i<6;i++){
        PortTest t;t.slot=S;t.fault=i;
        MasterLog m={};M ctl={t,m};
        assert(!ctl.begin());
        K70Imx::SlotIdQueue<S> bus={};
        bus.dev=&t;bus.read=PortTest::get;bus.write=PortTest::put;bus.wait20us=[](){};
        bus.powerHeld=bus.clockHeld=bus.resetComplete=bus.queueHeld=true;
        unsigned prev=t.writes;
        assert(bus.run(p.cci,0,p.addr,p.reg).rc);
        bus.physical=p.physical();
        assert(bus.run(p.cci,1,p.addr,p.reg).rc && bus.run(p.cci,0,p.addr+1,p.reg).rc);
        assert(bus.run(p.cci+1,0,p.addr,p.reg).rc && bus.run(p.cci,0,p.addr,p.reg^1).rc);
        assert(t.writes==prev);
        auto x=bus.run(p.cci,0,p.addr,p.reg);
        assert((!x.rc)==(!i));
        if(!i)assert(x.value==p.id && x.irq==1 && x.queueDone && !bus.run(p.cci,0,p.addr,p.reg).rc);
        if(i && i<=3)assert(bus.tainted && bus.run(p.cci,0,p.addr,p.reg).rc);
        assert(!ctl.release(bus.tainted) && m.done && t.cci(M1Mask)==ResetDone && !t.cci(Irq));
        for(unsigned n=0;n<5;n++)assert(!t.cci(0x100+n*4));
    }
    for(unsigned n=0;n<32;n++){
        PortTest t;t.csr[Irq/4]=1u<<n;
        MasterLog m={};M ctl={t,m};
        assert(ctl.begin() && !t.writes);
    }
}
int main(){
    cases<0>();cases<1>();cases<3>();
    puts("host M0/Q1: CCI0/1/2, 8/16-bit address vectors, timeout, NACK, FIFO, header, model, restoration");
}
