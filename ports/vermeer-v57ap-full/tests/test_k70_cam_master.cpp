// SPDX-License-Identifier: BSD-2-Clause-Patent
// Protocol vectors only. No frame or imitation device endpoint is provided.
#include "K70Imx355Master.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2;
struct Test {
    unsigned csr[1024]={};
    unsigned transactions=0,q=0,words[5]={},fault=0;
    Test(){csr[0]=0x10070000;}
    void wait(){}
    unsigned cci(unsigned n){assert(n<4096 && !(n&3));return csr[n/4];}
    void cwrite(unsigned n,unsigned v){
        assert(n<4096 && !(n&3));
        ++transactions;
        if(n==4){
            assert(v==0x3f001);
            if(fault!=1)csr[Irq/4]|=ResetDone;
            q=csr[0x604/4]=csr[0x21c/4]=0;
        } else if(n==Clear){assert(!(v&~OwnedEvents));csr[Irq/4]&=~v;}
        else if(n==0xc00){assert(v==1);}
        else if(n==0x34){assert(v==2);csr[Irq/4]|=HaltDone;}
        else if(n==0x610){
            assert(q<5);words[q++]=v;csr[0x604/4]=q;
        }else if(n==0x600){
            assert(q==5 && v==5);
        }else if(n==8){
            assert(v==8 && q==5 && words[0]==0x1a1 && words[1]==6 && words[2]==0x16002b && words[3]==0x2a && words[4]==7);
            if(fault==4)return;
            if(fault==5){csr[Irq/4]=1u<<30;return;}
            q=csr[0x604/4]=0;
            csr[Irq/4]|=1u<<12;csr[0x21c/4]=fault==6?2:1;
            csr[0x218/4]=fault==7?0x550235:fault==8?0x550337:0x550335;
        } else {
            assert(n==M1Mask || (n>=0x200 && n<=0x210));
            if(fault==2 && n==0x200)return;
            csr[n/4]=v;
        }
    }
    static uint32_t get(void *p,uint32_t off){
        Test &b=*static_cast<Test*>(p);
        if(off==0x218)b.csr[0x21c/4]--;
        return b.cci(off);
    }
    static void put(void *p,uint32_t off,uint32_t v){static_cast<Test*>(p)->cwrite(off,v);}
};
int main(){
    for(unsigned i=0;i<11;i++){
        Test io;io.fault=i;
        if(i==3)io.csr[0x304/4]=2;
        if(i==9)io.csr[Irq/4]=1;
        if(i==10)io.csr[0]=0x10060000;
        MasterLog l={};Master<Test> m={io,l};
        int rc=m.begin();
        if(i==1 || i==2 || i==3 || i>=9){
            assert(rc<0);
            if(i==3 || i>=9)assert(!io.transactions);
            assert(!m.release(false));
            continue;
        }
        assert(!rc);
        K70Imx::CciIdQueue bus={};
        bus.dev=&io;bus.read=Test::get;bus.write=Test::put;bus.wait20us=[](){};
        bus.physical=0xac15000;bus.powerHeld=bus.clockHeld=bus.resetComplete=bus.queueHeld=true;
        assert(bus.run(1,1,26,22).rc && bus.run(0,0,26,22).rc && bus.run(0,1,25,22).rc && bus.run(0,1,26,21).rc);
        auto sample=bus.run(0,1,26,22);
        assert(K70Imx::id(sample)==(i==0));
        if(!i)assert(K70Imx::id(bus.run(0,1,26,22)) && bus.wire==0x550335);
        if(i>=4 && i<=6)assert(bus.tainted && bus.run(0,1,26,22).rc);
        assert(!m.release(bus.tainted) && l.done && !io.cci(M1Mask) && !io.cci(Irq));
        for(unsigned n=0;n<5;n++)assert(!io.cci(0x200+n*4));
    }
    for(unsigned n=0;n<32;n++){
        Test t;t.csr[M1Mask/4]=1u<<n;
        MasterLog m={};Master<Test> a={t,m};
        if(n==24){
            assert(!a.begin() && !a.release(false) && t.cci(M1Mask)==ResetDone);
        }else assert(a.begin() && !t.transactions);
        Test busy;busy.csr[M1Mask/4]=ResetDone;busy.csr[Irq/4]=1u<<n;
        MasterLog mm={};Master<Test> b={busy,mm};
        assert(b.begin() && !busy.transactions);
    }
    puts("PASS: host-only M1 masks, two ID reads, bad version, occupancy, reset, FIFO, IRQ, NACK, timeout, wrong model/SID and restoration");
}
