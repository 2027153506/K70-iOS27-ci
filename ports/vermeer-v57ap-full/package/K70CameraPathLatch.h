// SPDX-License-Identifier: BSD-2-Clause-Patent
// CSID780 RDI0. Only the VC/DT enable bit and the frame-boundary
// command change here. No update, buffer post, VFE enable or IRQ clear.
#pragma once
#include "K70CameraRdiArm.h"
namespace K70Slot2 {
namespace PathLatch {
constexpr unsigned Idle=Csid::pathWord,Running=Idle|Csid::PathOn;
constexpr unsigned HaltState=0x568;
enum class Op:unsigned {Enable,Resume,Pause,Disable};
struct Word {unsigned reg,from,to;};
constexpr Word change[]={
    {Csid::VcDt,Idle,Running},{Csid::Ctrl,0,1},
    {Csid::Ctrl,1,0},{Csid::VcDt,Running,Idle}
};
static_assert(Csid::VcDt==0x500 && Csid::Ctrl==0x504 &&
              Running==0x802bf140 && Csid::PathOn==0x80000000,"only RDI0");
struct Log {
    unsigned step,issued,checked,back,observed,cfg[4],ctrl[4],halt[4],fault,word;
    int rc,close;
};
template<class Port> struct Standby {
    Port &p;Log &r;
    bool safe(){
        if(!p.owned() || p.csid(0)!=Csid::decoderVersion ||
           p.csid(Csid::Wires)!=Ingress::RxDphy || p.csid(Csid::Ecc)!=1 ||
           p.csid(0x208) || p.wrapper(Link::Route)!=Ingress::Camera || p.wrapper(Link::Dual) ||
           p.vfe(Writer::Cfg)!=0x10 || p.vfe(Writer::Address) || p.vfe(Writer::Offset) ||
           p.vfe(Writer::Consumed) || p.vfe(0x2528))return false;
        for(unsigned reg:Link::Paths)if(reg!=Csid::VcDt && (p.csid(reg)||p.csid(reg+4)))return false;
        for(auto w:Csid::pathSetup)if(w.offset!=Csid::VcDt && p.csid(w.offset)!=w.value)return false;
        for(auto w:Writer::settings)if(p.vfe(w.reg)!=w.value)return false;
        for(unsigned i=0;i<RdiArm::N;i++){
            auto w=RdiArm::plan[i];
            if((i?p.csid(w.reg):p.vfe(w.reg))!=w.on)return false;
        }
        return p.owned();
    }
    bool quiet(){
        for(auto off:Link::FrontIrq)if(p.vfe(off)){r.fault=off;r.word=p.vfe(off);return false;}
        for(unsigned i=1;i<RdiArm::N;i++){
            const unsigned off=RdiArm::plan[i].reg-4;
            if(p.csid(off)){r.fault=off;r.word=p.csid(off);return false;}
        }
        return true;
    }
    bool snapshot(unsigned i,unsigned cfg,unsigned ctrl){
        if(i>=4 || !safe())return false;
        r.cfg[i]=p.csid(Csid::VcDt);
        r.ctrl[i]=p.csid(Csid::Ctrl);
        r.halt[i]=p.csid(HaltState);
        r.observed|=1u<<i;
        return r.cfg[i]==cfg && r.ctrl[i]==ctrl && r.halt[i]!=~0u &&
            p.csid(Csid::VcDt)==cfg && p.csid(Csid::Ctrl)==ctrl && quiet() && p.owned();
    }
    bool store(Op op){
        const unsigned i=static_cast<unsigned>(op);
        if(i>3 || (r.issued&(1u<<i)) || !safe())return false;
        auto w=change[i];
        if(p.csid(w.reg)!=w.from || (i<2 && !quiet()) ||
           ((i==1 || i==2)?p.csid(Csid::VcDt)!=Running:p.csid(Csid::Ctrl)!=0))return false;
        if((i==0 && r.step!=1) || (i==1 && (r.checked!=1 || r.step!=2)) ||
            (i==2 && !(r.issued&2)) || (i==3 && !(r.issued&1)))return false;
        r.issued|=1u<<i;
        if(!p.write(op) || !p.owned() || p.csid(w.reg)!=w.to)return false;
        r.checked|=1u<<i;
        return true;
    }
    int start(){
        if(r.step || r.issued || r.checked || r.observed || r.rc || r.close ||
           !snapshot(0,Idle,0))return -1;
        r.step=1;
        if(!store(Op::Enable))return -2;
        p.pause();
        if(!snapshot(1,Running,0))return -3;
        r.step=2;
        if(!store(Op::Resume))return -4;
        p.pause();
        if(!snapshot(2,Running,1))return -5;
        r.step=3;
        return 0;
    }
    int stop(){
        if(!r.issued)return 0;
        if(r.back || !safe())return -6;
        const auto ctrl=p.csid(Csid::Ctrl);
        if(ctrl && (ctrl!=1 || !(r.issued&2) || !store(Op::Pause)))return -7;
        if((r.issued&2) && !ctrl){
            // A write may have posted even if a readback was lost or the
            // command self-cleared. Explicitly send STOP while enabled.
            if(p.csid(Csid::VcDt)!=Running || !p.stopUncertain())return -8;
        }
        p.pause();
        if(!safe() || p.csid(Csid::Ctrl))return -9;
        r.back=1;
        const auto cfg=p.csid(Csid::VcDt);
        if(cfg!=Idle && (cfg!=Running || !store(Op::Disable)))return -10;
        p.pause();
        if(!snapshot(3,Idle,0))return -11;
        r.back=3;
        return 0;
    }
};
}
}
