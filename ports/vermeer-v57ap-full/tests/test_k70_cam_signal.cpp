// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host fault injection for a reset transaction. No image data, no device IRQ.
#include "K70CameraSignal.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
using namespace K70Slot2::Signal;
struct Port {
    Pulse &irq;
    unsigned cfg=0,pending=0,other=0,fail=0,timebase=100,n=0,cmd=0,clr=0,commit=0;
    bool masked[2]={false,false},foreign=false,active=true;
    bool usable(){return active;}
    bool frontQuiet(){return !foreign;}
    bool othersQuiet(){return !other;}
    bool idle(){return usable() && !pending && !other;}
    unsigned csid(unsigned r){
        assert(r==Config || r==Top || r==Mask);
        return r==Config?cfg:r==Top?pending:1;
    }
    void delay(){++timebase;if(fail==1)cfg=1;}
    uint64_t time(){return ++timebase;}
    int attach(unsigned i,unsigned *x){
        assert(i==n++ && i<2);*x=fail==3?3:Readback;
        if(fail==4)irq.take(time(),0);
        return (fail==2 || (fail==5 && i==1))?-1:0;
    }
    int mask(unsigned i,bool on){
        assert(i<2 && (on || !i));
        if(!on && fail==6)return -1;
        if(!on && fail==7)irq.take(time(),0);
        masked[i]=on;
        return fail==8?-1:0;
    }
    bool write(unsigned reg,unsigned v){
        assert(reg==Config || reg==Command || reg==Clear || reg==Commit);
        if(reg==Config){
            if(fail==9)return false;
            if(!v && fail==10)return false;
            cfg=v;return true;
        }
        if(reg==Command){
            assert(v==5 && !cmd && !pending && !masked[0] && masked[1] && cfg==17);
            cmd++;
            if(fail==11)return false;
            if(fail!=12)pending=1;
            if(fail==13)pending|=0x100;
            if(fail==14)other=1;
            if(fail==15)return true;
            if(fail==16)foreign=true;
            masked[0]=true;
            irq.take(fail==17?1:time(),fail==18?-1:0);
            if(fail==19)irq.take(time(),0);
            return true;
        }
        assert(v==1 && cmd==1 && masked[0]);
        if(reg==Clear){
            assert(!clr && pending&1);++clr;
            return fail!=20;
        }
        assert(reg==Commit && clr==1);++commit;
        if(fail!=21)pending&=~1u;
        return fail!=22;
    }
};
int main(){
    for(unsigned j=0;j<=22;j++){
        Pulse pulse={};Log log={};Port io{pulse};io.fail=j;
        Reset<Port> r={io,pulse,log};assert(r.trigger()<0);
        int rc=r.connect();if(!rc)rc=r.trigger();
        int end=r.stop();
        assert(r.trigger()<0 && r.connect()<0);
        if(!j)assert(!rc && !end && log.stage==5 && log.registered==2 && io.cmd==1 && io.commit==1 &&
                     log.acked && log.returned && log.quiet && !io.cfg && io.masked[0] && io.masked[1]);
        else assert(rc || end);
        if(j<10 && j)assert(!io.cmd && !io.clr);
        if(j==13)assert(io.pending==0x100);
        if(j==14)assert(!io.clr);
    }
    for(unsigned val:{0u,1u,16u,17u,2u,18u,~0u}){
        Pulse p={};Log s={};Port io{p};io.cfg=val;Reset<Port> r={io,p,s};
        int rc=r.connect();
        assert((!rc)==(!(val&~17u)) && !io.cmd && io.cfg==val);
        assert(!r.stop() && io.cfg==val && !io.cmd);
    }
    Pulse p={};p.take(1,0);assert(!p.available() && !p.arm() && !p.qualified(1,2));
    Pulse q={};assert(q.arm());q.retire();q.take(3,0);assert(!q.qualified(1,4) && !q.available());
    std::puts("HOST ONLY: CSID reset, 22 fault cases, stale and duplicate IRQ, mask, foreign pending, no DMA");
}
