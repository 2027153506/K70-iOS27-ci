// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only retirement timing. No sensor data or image sources.
#include "K70Imx355Master.h"
#include <cassert>
#include <cstdio>
using namespace K70Imx;
struct Delays {
    unsigned q,done,pending,pop,ack,writes,wrong;
    static unsigned rd(void *p,unsigned off){
        auto &d=*static_cast<Delays*>(p);
        if(off==d.q)return d.pending?(--d.pending,1u):0u;
        if(off==0x21c)return d.pop?(--d.pop,1u):0u;
        assert(off==0xc0c);
        if(d.wrong)return d.wrong|d.done;
        if(d.writes!=2)return d.done;
        if(d.ack){--d.ack;return d.done;}
        return 0;
    }
    static void wr(void *p,unsigned off,unsigned v){
        auto &d=*static_cast<Delays*>(p);
        assert(d.writes<2 && !d.pending && !d.pop && !d.wrong);
        if(!d.writes)assert(off==0xc08 && v==d.done);
        else assert(off==0xc00 && v==1);
        ++d.writes;
    }
};
int main(){
    unsigned tests=0;
    for(unsigned j=0;j<2;++j){
        const unsigned q=j?0x604:0x504,irq=j?0x1000:0x10000;
        CciIdQueue b={};b.read=Delays::rd;b.write=Delays::wr;b.wait20us=[](){};
        b.tainted=b.queueHeld=b.clockHeld=true;
        for(unsigned i=0;i<=18;i++)for(unsigned k=0;k<=18;k++)for(unsigned l=0;l<=18;l++){
            Delays d={q,irq,i,k,l,0,0};b.dev=&d;Drain r={};
            int rc=b.retire(q,irq,r);
            ++tests;
            if(i>16 || k>16)assert(rc==-73 && d.writes==0 && r.phase==1);
            else if(l>16)assert(rc==-74 && d.writes==2 && r.phase==2);
            else assert(!rc && r.phase==4 && !r.last && r.deferred==bool(i||k) && r.acks==bool(l) &&
                        r.busy==(i>k?i:k) && r.ackWait==l && d.writes==2);
        }
        for(unsigned i=0;i<32;i++)if((1u<<i)!=irq){
            Delays d={q,irq,0,0,0,0,1u<<i};b.dev=&d;Drain r={};
            assert(b.retire(q,irq,r)==-72 && !d.writes);
            assert(b.retire(q,irq^1,r)==-71 && !d.writes);
        }
    }
    printf("PASS: %u host retirement timing vectors and foreign IRQ refusals, no hardware input\n",tests);
}
