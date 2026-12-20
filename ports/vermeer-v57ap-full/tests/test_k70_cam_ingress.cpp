// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only protocol and unwind tests. No pixels.
#include <cassert>
#include <cstdio>
#include "K70CameraIngress.h"
using namespace K70Slot2;
struct Port {
    unsigned w[6]={1,1,1,0,0,0},c[0xd00/4]={},v[0x2600/4]={};
    unsigned attempted=0,fail=0,after=0,drift=0,delays=0;
    bool online=true,stopped=true;
    unsigned bit[4]={};
    Port(){
        v[0x2500/4]=16;c[0]=Csid::decoderVersion;c[0x80/4]=1;
        c[0x200/4]=Ingress::RxOff;c[0x204/4]=1;c[0x510/4]=1u<<18;c[0x548/4]=1;
    }
    bool usable(){return online;}
    bool shut(){return stopped;}
    unsigned csid(unsigned x){assert(online && !(x&3) && x<sizeof c);return c[x/4];}
    unsigned vfe(unsigned x){assert(online && !(x&3) && x<sizeof v);return v[x/4];}
    unsigned wrapper(unsigned x){assert(online && (x==0 || x==12));return w[x/4];}
    unsigned peer(unsigned x){assert(online && (x==4 || x==8 || x==16 || x==20));return w[x/4];}
    void pause(){
        ++delays;
        if(drift==1 && delays==1)c[0x500/4]=Csid::PathOn;
        if(drift==2 && delays==2)w[0]=0x1001;
        if(drift==3 && delays==2)w[5]=1;
    }
    bool select(unsigned i,unsigned old,unsigned next){
        assert(i<2 && online && stopped && attempted<4);
        auto &x=i?w[0]:c[0x200/4];
        assert(x==old && !c[0x500/4] && !c[0x504/4]);
        assert((old^next)==(i?0x100:0x300000));
        bit[attempted++]=i;
        if(fail==attempted)return false;
        x=next;
        return attempted!=after;
    }
};
struct Trial {
    Port io;Ingress::Evidence a={};Ingress::Switch<Port> test={io,a};
    bool cycle(){a.rc=test.start();a.close=test.stop();return !a.rc && !a.close;}
    void reject(){assert(!cycle() && !a.close && !io.attempted && !a.attempted);}
};
int main(){
    {Trial f;assert(f.cycle() && f.a.stage==4 && f.a.verified==2 && f.a.restored==2 && f.a.attempted==4);
        assert(f.a.live[0]==0x332103 && f.a.live[1]==0x101 && f.a.after[0]==0x32103 && f.a.after[1]==1);
        assert(!f.io.bit[0] && f.io.bit[1] && f.io.bit[2] && !f.io.bit[3]);
        assert(f.test.start()<0 && !f.test.stop() && f.io.attempted==4);}
    for(unsigned i=1;i<=4;i++)for(unsigned after=0;after<2;after++){
        Trial f;(after?f.io.after:f.io.fail)=i;
        assert(!f.cycle());
        if(i<=2)assert(!f.a.close && f.io.w[0]==1 && f.io.c[0x200/4]==Ingress::RxOff);
        else assert(f.a.close);
    }
    for(unsigned r=0;r<6;r++)for(unsigned b=0;b<32;b++){
        Trial f;f.io.w[r]^=1u<<b;f.reject();
    }
    for(unsigned b=0;b<32;b++){Trial f;f.io.c[0x200/4]^=1u<<b;f.reject();}
    for(unsigned reg:Link::FrontIrq){Trial f;f.io.v[reg/4]=1;f.reject();}
    for(unsigned reg:Link::Paths)for(unsigned off=0;off<2;off++){
        Trial f;f.io.c[reg/4+off]=off?1:1u<<31;f.reject();
    }
    {Trial f;f.io.drift=1;f.reject();}
    {Trial f;f.io.stopped=false;f.reject();}
    {Trial f;f.io.online=false;f.reject();}
    for(unsigned i=2;i<=3;i++){
        Trial f;f.io.drift=i;assert(!f.cycle() && f.a.close && f.io.attempted==2);
    }
    {Trial f;assert(!f.test.start());f.io.online=false;assert(f.test.stop() && f.io.attempted==2);}
    puts("HOST ONLY: CSID selector pair, 224 wrong initial bits, 8 write faults, busy peers, no data path");
}
