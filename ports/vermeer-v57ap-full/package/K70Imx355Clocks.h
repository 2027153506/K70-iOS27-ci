// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exclusive, low rate connection to a single selected Titan CCI.
// BI_TCXO only. Do not retune shared PLLs or access another CCI.
#pragma once
#include "K70Imx355Survey.h"
namespace K70Slot2 {
constexpr unsigned ClkOff=1u<<31,Top=0x14058,TopCfg=0x1405c;
constexpr unsigned Gdsc=0x1419c,Sleep=0x142cc;
constexpr unsigned Roots[]={0x10148,0x10018,0x13de0,K70Ports::selected.cciCmd,K70Ports::selected.mclkCmd};
constexpr unsigned Branch[]={0x1406c,0x13c90,0x13c9c,0x13f0c,K70Ports::selected.cciGate,K70Ports::selected.mclkGate};
constexpr unsigned ConfigMask=0x10371f; // HW_CLK_CTRL, mode, parent, HID
struct ClockLog {
    uint32_t global[6],globalRunning[6],cc[2],pd[2],active[2],end[2];
    uint32_t root[5],cfg[5],branch[6],running[6];
    uint32_t failReg,failValue,version,mask[2],status[2],counts[6],stage,coreParent;
    int rc,close;
    bool opened,loaded,closed;
};
inline bool up(uint32_t val,uint32_t cfg){
    // SM8550 POLL_CFG_GDSCR uses bit 16 on, bit 15 off. PWR_ON is
    // checked separately in GDSCR itself, not bit 31 of CFG_GDSCR.
    return (val&0x80000007u)==ClkOff && (cfg&0x18000u)==0x10000;
}
inline bool down(uint32_t val,uint32_t cfg){
    return (val&0x80000007u)==1 && (cfg&0x18000u)==0x8000;
}
inline bool freeBus(const ClockLog &r){
    // On this controller IRQ_MASK_0 at idle permits the reset ack.
    // IRQ_STATUS_0/1, not that mask, signal a pending completion.
    if(r.version!=0x10070000 || (r.mask[0]&~(1u<<24)) || r.mask[1] || r.status[0] || r.status[1])return false;
    for(auto count:r.counts)if(count)return false;
    return true;
}
template<class Backend> struct ClockSet {
    Backend &b;
    ClockLog &r;
    unsigned global=0,critical=0,roots=0,gates=0;
    bool ownTop=false,ccOpen=false,opened=false;
    int fail(int err,unsigned reg,unsigned value){
        if(!r.failReg){r.failReg=reg;r.failValue=value;}
        return err;
    }
    bool gate(uint32_t off,bool on,bool skip=false,bool *claimed=nullptr){
        const uint32_t a=b.cc(off);
        if(bool(a&1)==on)return false;
        b.set(off,(a&~1u)|unsigned(on));
        if(claimed)*claimed=true;
        // camcc-kalama.c uses BRANCH_HALT_DELAY only for CORE_AHB in
        // this set. Do not require a latched vote when both branch and
        // parent were already running. No CCI access on this basis:
        // CPAS AHB, fast AHB, CAMNOC AXI and CCI0 all need positive
        // independent readbacks and the live domain below.
        if(off==Branch[0]){
            b.wait();b.wait(); // 10 us, as in clk-branch.c
            const unsigned running=b.cc(off);
            r.coreParent=b.cc(Roots[0]);
            if(!on)return !(running&1);
            bool linked=a==0 && !running && r.root[0]==0 && !r.coreParent && r.cfg[0]==1;
            return up(b.cc(Top),b.cc(TopCfg)) && (b.cc(Roots[0]+4)&ConfigMask)==1 &&
                ((running&(ClkOff|1))==1 || linked);
        }
        for(unsigned i=0;i<300;i++){
            b.wait();
            const unsigned state=b.cc(off);
            if(bool(state&1)==on && (skip || ((state&ClkOff)!=0)!=on))return true;
        }
        return false;
    }
    bool root(uint32_t cmd,uint32_t cfg){
        if(b.cc(cmd)&3)return false;
        unsigned prev=b.cc(cmd+4);
        if((prev&ConfigMask)==(cfg&ConfigMask))return true;
        b.set(cmd+4,(prev&~ConfigMask)|(cfg&ConfigMask));
        b.set(cmd,b.cc(cmd)|1);
        for(unsigned i=0;i<300;i++){
            b.wait();
            if(!(b.cc(cmd)&1))return (b.cc(cmd+4)&ConfigMask)==(cfg&ConfigMask);
        }
        return false;
    }
    bool domain(bool on,uint32_t *snap){
        const uint32_t prev=b.cc(Top);
        if((prev&6) || bool(prev&1)!=on)return false;
        b.set(Top,(prev&~1u)|unsigned(!on));
        for(unsigned i=0;i<400;i++){
            b.wait();
            snap[0]=b.cc(Top);snap[1]=b.cc(TopCfg);
            if(on?up(snap[0],snap[1]):down(snap[0],snap[1]))return true;
        }
        return false;
    }
    int prepare(const Survey &s){
        if(opened || global || critical || gates || roots || ownTop)return -1;
        r.stage=1;
        for(unsigned i=0;i<6;i++){
            const auto a=b.gcc(Gates[i]);r.global[i]=a;
            if(a!=s.gcc[i] || (a&(ClkOff|1))!=ClkOff)return fail(-2,Gates[i],a);
        }
        // Firmware and Linux both leave HWCG to the fabric. Branches
        // with BRANCH_HALT_SKIP are checked by enable readback only.
        for(unsigned i=0;i<6;i++){
            const unsigned off=Gates[i];
            if(b.gcc(off)!=r.global[i])return fail(-3,off,b.gcc(off));
            if(!b.toggle(off,true))return fail(-3,off,b.gcc(off));
            ++global;
            for(unsigned n=0;n<300;n++){
                b.wait();
                unsigned a=b.gcc(off);r.globalRunning[i]=a;
                if((a&1) && (i>=4 || (a&2) || !(a&ClkOff)))break;
                if(n==299)return fail(-4,off,a);
            }
        }
        r.stage=2;
        if(!b.mapCC())return -5;
        ccOpen=true;
        const unsigned keep[2]={Gdsc,Sleep};
        for(unsigned j=0;j<2;j++){
            r.cc[j]=b.cc(keep[j]);
            if(r.cc[j]==~0u)return fail(-6,keep[j],r.cc[j]);
            if(!(r.cc[j]&1)){
                bool claimed=false;
                bool ok=gate(keep[j],true,true,&claimed);
                if(claimed)critical|=1u<<j;
                if(!ok)return fail(-7,keep[j],b.cc(keep[j]));
            }
        }
        r.stage=3;
        r.pd[0]=b.cc(Top);r.pd[1]=b.cc(TopCfg);
        if(down(r.pd[0],r.pd[1])){
            ownTop=true;
            if(!domain(true,r.active))return fail(-9,TopCfg,r.active[1]);
        } else if(up(r.pd[0],r.pd[1])){
            r.active[0]=r.pd[0];r.active[1]=r.pd[1];
        } else return fail(-8,Top,r.pd[0]);
        r.stage=4;
        for(unsigned i=0;i<6;++i){
            const unsigned a=b.cc(Branch[i]);r.branch[i]=a;
            if(a&1)return fail(-10,Branch[i],a);
        }
        for(unsigned i=0;i<5;++i){
            const unsigned a=b.cc(Roots[i]),cfg=b.cc(Roots[i]+4);
            r.root[i]=a;r.cfg[i]=cfg;
            if((a&3) || cfg==~0u)return fail(-11,Roots[i],a);
        }
        r.stage=5;
        // BI_TCXO, source index 0 and divide by 1 (HID=1).
        for(unsigned i=0;i<5;++i){
            if(b.cc(Roots[i]+4)!=r.cfg[i])return fail(-11,Roots[i]+4,b.cc(Roots[i]+4));
            ++roots;
            if(!root(Roots[i],1))return fail(-12,Roots[i],b.cc(Roots[i]));
        }
        r.stage=6;
        for(unsigned i=0;i<5;i++){
            bool claimed=false;
            bool ok=gate(Branch[i],true,i==0,&claimed);
            if(claimed)++gates;
            r.running[i]=b.cc(Branch[i]);
            if(!ok)return fail(-13,Branch[i],r.running[i]);
        }
        r.stage=7;
        if(!up(b.cc(Top),b.cc(TopCfg)) || (b.cc(Branch[4])&ClkOff) || !b.mapCci())return -14;
        r.version=b.cci(0);
        if(r.version!=0x10070000)return fail(-15,K70Ports::selected.physical(),r.version);
        r.mask[0]=b.cci(0xc04);r.mask[1]=b.cci(0xc10);
        r.status[0]=b.cci(0xc0c);r.status[1]=b.cci(0xc18);
        constexpr unsigned offsets[]={0x304,0x404,0x504,0x604,0x11c,0x21c};
        for(unsigned i=0;i<6;i++)r.counts[i]=b.cci(offsets[i]);
        if(!freeBus(r))return -16;
        r.stage=8;
        r.opened=opened=true;
        return 0;
    }
    bool clock(){
        if(!opened || gates!=5 || (b.cc(Roots[4]+4)&ConfigMask)!=1)return false;
        bool claimed=false;
        bool ok=gate(Branch[5],true,false,&claimed);
        if(claimed)++gates;
        r.running[5]=b.cc(Branch[5]);
        r.loaded=ok;
        return ok;
    }
    bool stopClock(){
        if(gates!=6)return true;
        if((b.cc(Branch[5])&1) && !gate(Branch[5],false))return false;
        --gates;
        return true;
    }
    int close(){
        int closeRc=0;
        opened=false;
        while(gates){
            const unsigned i=--gates,off=Branch[i];
            if((b.cc(off)&1) && !gate(off,false,i==0))closeRc=-21;
        }
        while(roots){
            unsigned i=--roots;
            if(!root(Roots[i],r.cfg[i]))closeRc=-22;
        }
        if(ownTop){
            if(!(b.cc(Top)&1) && !domain(false,r.end))closeRc=-23;
            ownTop=false;
        }
        if(ccOpen){
            r.end[0]=b.cc(Top);r.end[1]=b.cc(TopCfg);
            if(r.stage>=3 && ((r.pd[0]^r.end[0])&0x80000007u ||
               ((r.pd[1]^r.end[1])&0x18000u)))closeRc=-24;
            for(unsigned j=2;j;){
                --j;unsigned off=j?Sleep:Gdsc;
                if((critical&(1u<<j)) && (b.cc(off)&1) && !gate(off,false,true))closeRc=-25;
            }
            critical=0;ccOpen=false;
        }
        while(global){
            const unsigned i=--global,off=Gates[i];
            if(!b.toggle(off,false) || ((b.gcc(off)^r.global[i])&3))closeRc=-26;
        }
        r.closed=!closeRc;
        return closeRc;
    }
};
}
