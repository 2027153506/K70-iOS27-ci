// SPDX-License-Identifier: BSD-2-Clause-Patent
// Full IFE0 WM23 and CSID0. Qualify the increment and masks only. Never
// enqueue a destination, clear an interrupt, start a path or unmask a SPI.
#pragma once
#include "K70CameraPrepare.h"
#include "K70Imx355Rdi.h"
namespace K70Slot2 {
namespace RdiArm {
namespace I=K70Imx::Irq780;
constexpr unsigned RxTop=4, Update=0x800000;
constexpr unsigned Sources=I::TopPath|I::TopDone|RxTop|I::TopErrors;
constexpr unsigned Rdi=I::RdiErrors|I::PathBits|Update;
struct Word { unsigned reg,off,on; };
// Configure leaves first. Restore the top mask first. Preserve the
// pre-existing CSID reset bit, owned by the reset path.
constexpr Word plan[]={
    {Writer::FrameInc,0,K70Imx::Bytes>>8},
    {I::Rx+4,0,I::RxErrors},
    {I::Rdi+4,0,Rdi},
    {I::Done+4,0,I::Group12},
    {I::Top+4,1,Sources|1}
};
constexpr unsigned N=sizeof plan/sizeof plan[0],All=(1u<<N)-1;
static_assert(!(K70Imx::Bytes&255) && K70Imx::Bytes==10131968 && N==5,"full RAW10 payload");
struct Log {
    int rc,close;
    unsigned step,before[N],after[N],program[N],attempt,checked,back,readbacks,pending;
};
template<class Port> struct Stage {
    Port &io;
    Log &s;
    unsigned get(unsigned n){return n?io.csid(plan[n].reg):io.vfe(Writer::FrameInc);}
    bool parked(){
        return io.linesHeld() && io.shut() && io.wrapper(Link::Route)==Ingress::Camera &&
               !io.wrapper(Link::Dual) && io.csid(Csid::Wires)==Ingress::RxDphy &&
               !io.csid(Csid::Ctrl) && Prepare::format(io) && Prepare::geometry(io);
    }
    bool quiet(){
        if(!parked())return false;
        for(unsigned r:Link::FrontIrq)if(io.vfe(r)){s.pending=r;return false;}
        for(unsigned i=1;i<N;i++)if(io.csid(plan[i].reg-4)){s.pending=plan[i].reg-4;return false;}
        return parked();
    }
    bool matches(unsigned bits){
        if(!quiet())return false;
        for(unsigned i=0;i<N;i++)if(get(i)!=((bits&(1u<<i))?plan[i].on:plan[i].off))return false;
        return quiet();
    }
    int prepare(){
        if(s.step || s.attempt || s.rc || s.close || !quiet())return -1;
        s.step=1;
        for(unsigned i=0;i<N;i++)s.before[i]=get(i);
        io.pause();
        for(unsigned i=0;i<N;i++)if(s.before[i]!=plan[i].off)return -2;
        s.step=2;
        for(unsigned i=0;i<N;i++){
            if(!matches(s.checked))return -3;
            s.attempt|=1u<<i;
            if(!io.armField(i,false) || !quiet())return -4;
            if((s.program[i]=get(i))!=plan[i].on)return -5;
            s.checked|=1u<<i;
        }
        s.step=3;
        for(unsigned pass=0;pass<2;pass++){
            io.pause();
            if(!matches(All))return -6;
            ++s.readbacks;
        }
        s.step=4;return 0;
    }
    int restore(){
        if(s.back || !s.step)return -7;
        int rc=0;
        for(unsigned n=N;n;){
            unsigned i=--n;
            if(!(s.attempt&(1u<<i)))continue;
            if(!parked())return -8;
            const unsigned value=get(i);
            // Even on an uncertain write, reverse our exact update only.
            // Never acknowledge foreign status or write over a peer.
            if(value!=plan[i].off && (value!=plan[i].on || !io.armField(i,true)))rc=-9;
            if(!parked())return -10;
            if(get(i)==plan[i].off)s.back|=1u<<i;
            else rc=-11;
        }
        if(!parked())return -12;
        for(unsigned i=0;i<N;i++)if((s.after[i]=get(i))!=s.before[i])rc=-13;
        return quiet() && s.attempt==s.back?rc:-14;
    }
};
}
}
