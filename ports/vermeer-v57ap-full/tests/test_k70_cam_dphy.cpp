// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host register metadata and fault injection only. No image path.
#include "K70CameraDphyPlan.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
struct Reader {
    bool up=true,idle=true;
    unsigned calls=0,drop=0,fault=0;
    unsigned read(unsigned r){
        if(r>=Rx::Status && r<Rx::Status+4*Rx::IrqWords)return 255;
        if(r>=Rx::Common)return 0;
        ++calls;
        if(drop==calls)idle=false;
        if(fault==calls)return 256;
        return 0;
    }
    bool parked()const{return idle;}
    bool online()const{return up;}
    void wait(){}
};
int main(){
    using namespace Dphy;
    assert(!count(Skew::Unknown) && !count(static_cast<Skew>(9)));
    assert(count(Skew::Disabled)==87 && count(Skew::Enabled)==103);
    for(unsigned i=0;i<WithSkew;i++){
        const Word w=lane(i);
        std::printf("lane %u %x %x %u\n",i,w.reg,w.value,w.waitUs);
    }
    assert(lane(WithSkew).reg==~0u && lane(~0u).reg==~0u);
    Settle::Census pre={};
    pre.done[0]=pre.done[1]=5;pre.same=31;
    Reader p;Census c={};
    assert(!c.scan(p,pre) && c.read[0]==94 && c.read[1]==94 && p.calls==188);
    for(unsigned j=0;j<c.fields;j++)for(unsigned k=0;k<j;k++)assert(c.addresses[k]!=c.addresses[j]);
    assert(c.scan(p,pre)<0 && p.calls==188);
    for(unsigned j=1;j<=188;j++){
        p={};c={};p.drop=j;assert(c.scan(p,pre)<0 && p.calls==j);
        p={};c={};p.fault=j;assert(c.scan(p,pre)<0 && c.outside==1 && p.calls==188);
    }
    p={};c={};pre.same=15;
    assert(c.scan(p,pre)<0 && !p.calls);
    std::puts("HOST ONLY: 94 unique offsets, two passes, 188 lost owners, 188 range errors, no writes");
}
