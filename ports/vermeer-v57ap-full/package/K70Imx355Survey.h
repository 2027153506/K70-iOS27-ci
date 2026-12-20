// SPDX-License-Identifier: BSD-2-Clause-Patent
// Redmi K70 / vermeer only. Physical FDT PM8550 OCP notifier names L8B at
// periph-1c8-supply. 0x147 is BCL on this board. Do not use linear LDO indices.
#pragma once
#include <stdint.h>
#include "K70CameraPorts.h"
namespace K70Slot2 {
constexpr unsigned VioPpid=0x1c8;
constexpr unsigned Pins[]={K70Ports::selected.gpio[0],K70Ports::selected.gpio[1],
                           K70Ports::selected.gpio[2],K70Ports::selected.gpio[3]};
constexpr unsigned Gates[]={4,0x28,8,12,16,0x1c};
struct Pin {uint32_t ctl,out,irq;};
inline bool available(Pin p) {
    // A pin in an alternate function, with interrupt/output enabled or
    // muxed for an external client, is never a free GPIO.
    return !(p.ctl&0x1a3c) && !(p.irq&1);
}
// RST4 has an explicit qcom,remote suspended state. Seeing it does
// not grant APPS the line. Only this exact, unpowered state of GPIO120
// can reach the disconnected clock test and the separate handoff.
inline bool standbyFront(Pin p,unsigned index){
    return K70_AUX_SLOT==1 && Pins[3]==120 && index==3 && p.ctl==0x801 && !p.out && p.irq==0xe2;
}
inline bool initialPad(Pin p,unsigned index){
    if(index>3)return false;
    if(K70_AUX_SLOT==1 && index==3)return standbyFront(p,index);
    return available(p) && p.ctl==1 && !(p.out&2);
}
struct Ldo {
    uint8_t type,subtype,status,enable,lo,hi,mode;
    unsigned mv()const{return unsigned(lo)|(unsigned(hi)<<8);}
    bool off()const{return type==4 && !(status&0x80) && !(enable&0x80);}
    bool active()const{return type==4 && (status&0x80) && (enable&0x80) && mv()==1800;}
};
struct Survey {
    Pin pin[4];
    uint32_t gcc[6],rsc,ie,is,ctl,status,enabled,ldob8,cx,mx;
    int apid,owner,rc,db;
    Ldo vio;
    bool pinsIdle()const{
        for(unsigned i=0;i<4;i++)if(!available(pin[i]) && !standbyFront(pin[i],i))return false;
        return true;
    }
};
inline bool noChange(const Survey &a,const Survey &b){
    if(a.rc||b.rc||a.db||b.db||a.apid<0||b.apid!=a.apid||a.owner!=b.owner ||
       !a.rsc||a.rsc!=b.rsc||!a.ldob8||a.ldob8!=b.ldob8 ||
       a.vio.mv()!=b.vio.mv()||a.vio.type!=b.vio.type||a.vio.subtype!=b.vio.subtype||
       a.vio.status!=b.vio.status||a.vio.enable!=b.vio.enable||a.vio.mode!=b.vio.mode)return false;
    for(int i=0;i<4;i++)if(a.pin[i].ctl!=b.pin[i].ctl || ((a.pin[i].out^b.pin[i].out)&2) ||
        a.pin[i].irq!=b.pin[i].irq)return false;
    for(int i=0;i<6;i++)if(a.gcc[i]!=b.gcc[i])return false;
    return true;
}
}
