// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cstdio>
#include <cassert>
#include "K70CameraLink.h"
using namespace K70Slot2;
struct Bus {
    unsigned c[0xd00/4]={},v[0xc30/4]={},w[4]={},seen=0,changed=0;
    bool live=true;
    Bus(){c[0]=Csid::decoderVersion;c[Csid::Wires/4]=Csid::disconnected;w[0]=1;}
    bool usable(){return live;}
    unsigned csid(unsigned reg){
        assert(!(reg%4) && reg<sizeof(c));
        bool ok=!reg || reg==Csid::Wires || reg==Csid::Ecc;
        for(auto offset:Link::Paths)if(reg==offset || reg==offset+4)ok=true;
        assert(ok);++seen;
        return c[reg/4];
    }
    unsigned wrapper(unsigned reg){assert(!reg || reg==12);++seen;return w[reg/4];}
    unsigned vfe(unsigned reg){
        assert(!(reg%4) && reg<sizeof(v));
        for(auto offset:Link::FrontIrq)if(reg==offset){++seen;return v[reg/4];}
        assert(false);return 0;
    }
    void pause(){
        if(changed==1)live=false;
        if(changed==2)c[Csid::Ecc/4]^=1;
        if(changed==3)w[0]^=1;
        if(changed==4)c[0x300/4]=1;
        if(changed==5)v[0x34/4]^=1;
    }
};
int main(){
    Bus b;Link::Observation d={};assert(!d.observe(b) && d.seen==2 && b.seen==54 && d.observe(b)<0);
    for(unsigned i=0;i<7;i++)for(unsigned j=0;j<2;j++){
        Bus io;Link::Observation q={};io.c[Link::Paths[i]/4+j]=j?1:Csid::PathOn;
        assert(q.observe(io)==-5 && q.seen==2);
    }
    for(unsigned i=1;i<=5;i++){
        Bus io;Link::Observation q={};io.changed=i;
        assert(q.observe(io)<0);
    }
    for(unsigned i=0;i<8;i++){
        Bus io;Link::Observation q={};io.v[Link::FrontIrq[i]/4]=1;
        assert(q.observe(io)==((i&2)?-6:0));
    }
    Bus dual;Link::Observation z={};dual.w[3]=1;assert(z.observe(dual)==-5);
    std::puts("HOST ONLY: two wrapper reads, all seven paths, VFE and bus status, stale maps and dual owner");
}
