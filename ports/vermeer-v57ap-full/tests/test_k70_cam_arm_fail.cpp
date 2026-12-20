// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only negative coverage of an inactive register sequence. No pixels or events.
#include <cassert>
#include <initializer_list>
#include <cstdio>
#include "K70CameraRdiArm.h"
using namespace K70Slot2;
struct Port {
    bool held=true,stopped=true,conflict=false;
    unsigned latch[5]={0,0,0,0,1},calls=0,fail=0,irq=0,raised=0,delay=0;
    bool after=false;
    void pause(){++delay;}
    bool linesHeld(){return held;}
    bool shut(){return stopped;}
    unsigned wrapper(unsigned r){return r==Link::Route?Ingress::Camera:0;}
    unsigned csid(unsigned reg){
        if(reg==Csid::Wires)return Ingress::RxDphy;
        if(reg==Csid::Ctrl)return 0;
        for(auto p:Csid::pathSetup)if(p.offset==reg)return p.value;
        for(unsigned i=1;i<RdiArm::N;i++)if(reg==RdiArm::plan[i].reg)return latch[i];
        return reg==irq && raised && calls>=raised?1:0;
    }
    unsigned vfe(unsigned reg){
        if(reg==Writer::Cfg)return 0x10;
        if(reg==Writer::FrameInc)return latch[0];
        for(auto p:Writer::settings)if(p.reg==reg)return p.value;
        return reg==irq && raised && calls>=raised?1:0;
    }
    bool armField(unsigned n,bool back){
        assert(n<5 && held && stopped);
        ++calls;
        auto p=RdiArm::plan[n];
        assert(latch[n]==(back?p.on:p.off));
        if(fail==calls && !after)return false;
        latch[n]=back?p.off:p.on;
        if(!back && conflict && calls==5)latch[3]=0x8000;
        return fail!=calls;
    }
    void clean(){
        for(unsigned i=0;i<5;i++)assert(latch[i]==RdiArm::plan[i].off);
    }
};
int main(){
    using Stage=RdiArm::Stage<Port>;
    for(unsigned i=0;i<5;i++)for(unsigned bit=0;bit<32;bit++){
        Port p;p.latch[i]^=1u<<bit;
        RdiArm::Log s={};Stage a{p,s};
        assert(a.prepare() && !p.calls && !s.attempt);
        assert(!a.restore() && !p.calls && p.latch[i]==(RdiArm::plan[i].off^(1u<<bit)));
    }
    for(unsigned step=1;step<=10;step++)for(unsigned side=0;side<2;side++){
        Port p;p.fail=step;p.after=side;
        RdiArm::Log s={};Stage a{p,s};
        int rc=a.prepare();
        if(step<=5){
            assert(rc && !a.restore() && s.back==s.attempt);
            p.clean();
        }else{
            assert(!rc && a.restore() && p.calls==10);
            if(side)p.clean();else assert(s.back==(31u^(1u<<(10-step))));
        }
        assert(a.prepare() && a.restore());
    }
    for(unsigned line:{0x7cu,0x8cu,0x9cu,0xecu,0xc28u,0xc2cu})for(unsigned step=1;step<=5;step++){
        Port p;p.irq=line;p.raised=step;
        RdiArm::Log s={};Stage a{p,s};
        assert(a.prepare() && s.pending==line && p.calls==step);
        assert(a.restore() && p.calls==step*2 && s.back==s.attempt);
        p.clean();
    }
    Port peer;peer.conflict=true;
    RdiArm::Log e={};Stage f{peer,e};
    assert(f.prepare() && f.restore() && peer.latch[3]==0x8000 && e.back==23);
    Port no;no.held=false;
    RdiArm::Log g={};Stage h{no,g};
    assert(h.prepare() && !no.calls);
    no.held=true;no.stopped=false;
    assert(h.prepare() && !no.calls);
    puts("HOST ONLY: 160 changed defaults, 20 interrupted mask stores, 30 status conflicts, ownership loss");
}
