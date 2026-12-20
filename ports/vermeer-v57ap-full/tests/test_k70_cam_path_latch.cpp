// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraPathLatch.h"
#include <cstdio>
#include <cassert>
#include <initializer_list>
using namespace K70Slot2;
struct Registers {
    unsigned bus[0x3000/4]={};
    unsigned cs[0xd00/4]={};
    unsigned sequence=0,deny=0,fault=0,ctrlWrites=0;
    bool lose=false,hit=false,uncertain=false,late=false,busy=false;
    unsigned link=Ingress::Camera;
    Registers(){
        cs[0]=Csid::decoderVersion;
        cs[Csid::Wires/4]=Ingress::RxDphy;
        cs[Csid::Ecc/4]=1;
        for(auto x:Csid::pathSetup)cs[x.offset/4]=x.value;
        for(auto x:Writer::settings)bus[x.reg/4]=x.value;
        bus[Writer::Cfg/4]=0x10;
        for(unsigned i=0;i<RdiArm::N;i++){
            auto w=RdiArm::plan[i];(i?cs:bus)[w.reg/4]=w.on;
        }
    }
    bool owned(){return !lose;}
    unsigned csid(unsigned r){assert(r<sizeof cs && !(r&3));return cs[r/4];}
    unsigned wrapper(unsigned r){assert(r==0 || r==12);return r?0:link;}
    unsigned vfe(unsigned r){assert(r<sizeof bus && !(r&3));return bus[r/4];}
    void pause(){if(late && sequence==2)cs[0xec/4]|=16;}
    bool write(PathLatch::Op op){
        const auto i=unsigned(op);
        assert(i<4 && !lose);
        auto w=PathLatch::change[i];
        assert(w.reg==0x500 || w.reg==0x504);
        assert(csid(w.reg)==w.from && vfe(Writer::Cfg)==0x10 && !vfe(Writer::Address));
        if(w.reg==0x504){assert(csid(0x500)==PathLatch::Running);++ctrlWrites;}
        ++sequence;
        if(deny==sequence && !hit)return false;
        cs[w.reg/4]=w.to;
        if(busy && sequence==2)cs[0x504/4]=0;
        if(fault==sequence)lose=true;
        return deny!=sequence;
    }
    bool stopUncertain(){
        assert(!lose && !csid(0x504) && csid(0x500)==PathLatch::Running);
        uncertain=true;return true;
    }
};
struct Run {
    Registers hw;
    PathLatch::Log log{};
    PathLatch::Standby<Registers> p{hw,log};
    bool once(){
        log.rc=p.start();
        log.close=p.stop();
        return !log.rc && !log.close && log.observed==15 && log.back==3 && log.checked==15;
    }
};
int main(){
    Run a;assert(a.once() && a.hw.sequence==4 && a.hw.ctrlWrites==2);
    assert(a.hw.csid(0x500)==PathLatch::Idle && !a.hw.csid(0x504));
    assert(a.p.start() && a.p.stop() && a.hw.sequence==4);
    for(unsigned i=1;i<=4;i++){
        for(bool posted:{false,true}){
            Run b;b.hw.deny=i;b.hw.hit=posted;
            assert(!b.once());
            if(i<=2)assert(!b.log.close && b.hw.csid(0x500)==PathLatch::Idle && !b.hw.csid(0x504));
            assert(i!=2 || posted || b.hw.uncertain);
        }
        Run c;c.hw.fault=i;assert(!c.once() && c.hw.sequence==i);
    }
    for(auto n:{0u,0x500u,0x504u,0x510u,0x548u,0x54cu,0x200u,0x204u,0x208u,0x600u,0x604u,
                 0x7cu,0x8cu,0x9cu,0xecu,0x80u,0xa0u,0x90u,0xf0u}){
        Run d;d.hw.cs[n/4]^=1;
        assert(!d.once() && !d.hw.sequence);
    }
    for(auto n:{0x2500,0x2504,0x2508,0x2528,0x2570,0x2574,0x250c,0x2514,0x2560,0x34,0xc28}){
        Run d;d.hw.bus[n/4]^=1;assert(!d.once() && !d.hw.sequence);
    }
    Run e;e.hw.late=true;assert(!e.once() && e.log.fault==0xec && e.hw.csid(0xec)==16);
    Run f;f.hw.busy=true;assert(!f.once() && f.hw.uncertain && f.hw.csid(0x500)==PathLatch::Idle);
    Run g;g.hw.link=1;assert(!g.once() && !g.hw.sequence);
    puts("RDI0 control: four transitions, 12 lost changes, 30 invalid fields, no destination or acknowledgement");
}
