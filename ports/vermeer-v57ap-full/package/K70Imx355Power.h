// SPDX-License-Identifier: BSD-2-Clause-Patent
// K70 vermeer OFILM slot 2. All three settings observed together under
// Android while PHY2 was streaming. No authority over any other channel.
#pragma once
#include <stdint.h>
namespace K70Slot2 {
constexpr uint8_t Mask2=2,Mask3=4,ResetEn=0x80,Ana=150,Dig=88,DefaultAna=162;
struct HubReceipt {
    uint8_t reg,value,phase,write,ok;
    uint32_t irq,cmd,gp,lines,us;
};
struct SupplyRecord {
    uint64_t at[8];
    uint8_t enable[5],codes[3];
    int rc,release,result;
    bool resetHeld,on,codesRestored,pinsRestored,hubClean,off;
    uint8_t pairs;
};
inline bool transition(uint8_t reg,uint8_t previous,uint8_t value,uint8_t en){
    if(reg==5)return en==ResetEn &&
        ((previous==DefaultAna && value==Ana) || (previous==Ana && value==DefaultAna));
    if(reg!=14 || previous!=en || (previous&~6u)!=ResetEn)return false;
    const unsigned d=previous^value;
    // VANA goes on first and off last. Never switch two bits in one I2C write.
    if(d==Mask3)return !(en&Mask2);
    if(d==Mask2)return en&Mask3;
    return false;
}
template<class Driver> struct Power {
    Driver &io;
    SupplyRecord &trace;
    bool codePending=false,anaPending=false,digPending=false,ownsReset=false;
    bool match(uint8_t reg,uint8_t expected){
        uint8_t value=0;
        return io.get(reg,value) && value==expected;
    }
    bool snapshot(){
        for(unsigned pass=0;pass<2;pass++){
            if(!match(0,0x82) || !match(1,0x33))return false;
            ++trace.pairs;
        }
        for(unsigned p=0;p<2;p++){
            if(!match(14,ResetEn) || !match(4,Dig) || !match(5,DefaultAna) || !match(14,ResetEn))return false;
        }
        trace.enable[0]=ResetEn;trace.codes[0]=DefaultAna;
        return true;
    }
    bool set(uint8_t reg,uint8_t from,uint8_t to,uint8_t enabled,bool &pending){
        if(!ownsReset || !io.resetIsLow() || trace.pairs!=2 ||
           !transition(reg,from,to,enabled) || !match(14,enabled) ||
           !match(reg,from))return false;
        pending=true; // ACK loss cannot establish that the write was ignored
        if(!io.put(reg,from,to,enabled))return false;
        return match(reg,to) && match(14,reg==14?to:enabled);
    }
    // Only release a bit after a fresh read indicates our possible write
    // took effect. A timeout without readback must not authorize a blind write.
    bool undo(uint8_t reg,uint8_t from,uint8_t to,uint8_t enabled,bool &pending){
        if(!pending)return true;
        uint8_t actual=0;
        if(!io.get(reg,actual))return false;
        if(actual==from){
            if(!set(reg,from,to,enabled,pending))return false;
        }else if(actual!=to || !match(14,reg==14?to:enabled))return false;
        pending=false;return true;
    }
    int raise(){
        if(ownsReset || trace.pairs || !io.ready() || !snapshot())return -30;
        ownsReset=true;
        if(!io.resetLow())return -31;
        trace.resetHeld=true;trace.at[0]=io.time();
        if(!set(5,DefaultAna,Ana,ResetEn,codePending))return -32;
        trace.codes[1]=Ana;
        if(!io.vioOn())return -33;
        trace.at[1]=io.time();io.waitMs(1);
        if(!io.vioReady() || !match(5,Ana) ||
           !set(14,ResetEn,ResetEn|Mask3,ResetEn,anaPending))return -34;
        trace.enable[1]=ResetEn|Mask3;trace.at[2]=io.time();io.waitMs(1);
        if(!io.vioReady() || !match(4,Dig) ||
           !set(14,ResetEn|Mask3,ResetEn|Mask3|Mask2,ResetEn|Mask3,digPending))return -35;
        trace.enable[2]=ResetEn|Mask3|Mask2;trace.at[3]=io.time();io.waitMs(5);
        if(!io.vioReady() || !io.resetIsLow() || !match(4,Dig) || !match(5,Ana) ||
           !match(14,ResetEn|Mask3|Mask2))return -36;
        trace.on=true;trace.at[4]=io.time();
        return 0;
    }
    int lower(){
        int rc=0;
        if(ownsReset && !io.resetIsLow() && !io.resetLow())rc=-40;
        if(!undo(14,ResetEn|Mask3|Mask2,ResetEn|Mask3,ResetEn|Mask3|Mask2,digPending)){
            rc=-41;
            (void)undo(14,ResetEn|Mask3|Mask2,ResetEn|Mask3,ResetEn|Mask3|Mask2,digPending);
        }
        if(!digPending && trace.enable[2])trace.enable[3]=ResetEn|Mask3;
        trace.at[5]=io.time();
        if(!digPending && !undo(14,ResetEn|Mask3,ResetEn,ResetEn|Mask3,anaPending)){
            if(!rc)rc=-42;
            (void)undo(14,ResetEn|Mask3,ResetEn,ResetEn|Mask3,anaPending);
        }
        if(!anaPending && trace.enable[1])trace.enable[4]=ResetEn;
        trace.at[6]=io.time();
        // If the hub cannot confirm reverse shutdown, return its exclusively
        // acquired EN pin before giving up VIO. Do not write a blanket mask.
        if(digPending || anaPending)io.hubFault();
        if(ownsReset && !io.vioOff() && !rc)rc=-43;
        trace.at[7]=io.time();
        if(!undo(5,Ana,DefaultAna,ResetEn,codePending)){
            if(!rc)rc=-44;
            (void)undo(5,Ana,DefaultAna,ResetEn,codePending);
        }
        if(ownsReset && match(14,ResetEn) && match(4,Dig) && match(5,DefaultAna) && match(14,ResetEn)){
            trace.codesRestored=true;trace.codes[2]=DefaultAna;
        }else if(ownsReset && !rc)rc=-45;
        trace.pinsRestored=!ownsReset || io.restorePin();
        if(!trace.pinsRestored && !rc)rc=-46;
        ownsReset=false;trace.off=!rc && trace.codesRestored && !anaPending && !digPending && !codePending;
        return rc;
    }
};
}
