// SPDX-License-Identifier: BSD-2-Clause-Patent
// vermeer slot 0, OFILM OVX8000. Only the physical power sequence in the
// module. No votes for cam_v_custom1, no actuator bus access or stream.
#pragma once
#include "K70Imx355Power.h"
namespace K70Slot2 {
struct WideRails {
    // WL2868C L7 (VAF) and L6 (VANA). Other LDO bits must all be clear.
    static constexpr uint8_t Focus=0xc0,Both=0xe0,RegFocus=9,RegAna=8,CodeFocus=200;
    static constexpr bool readable(unsigned r){
        return r<2 || r==14 || r==RegAna || r==RegFocus;
    }
    static constexpr bool allowed(uint8_t reg,uint8_t from,uint8_t to,uint8_t en){
        if(reg==RegFocus)return en==ResetEn &&
            ((from==DefaultAna && to==CodeFocus) || (from==CodeFocus && to==DefaultAna));
        return reg==14 && from==en && (
            (from==ResetEn && to==Focus) || (from==Focus && to==ResetEn) ||
            (from==Focus && to==Both) || (from==Both && to==Focus));
    }
};
template<class Driver> struct WidePower:WideRails {
    Driver &io;SupplyRecord &trace;
    bool rst=false,code=false,focus=false,ana=false,vio=false,dig=false;
    WidePower(Driver &d,SupplyRecord &t):io(d),trace(t){}
    bool match(uint8_t r,uint8_t expect){
        uint8_t v=0;return io.get(r,v) && v==expect;
    }
    bool check(uint8_t en,uint8_t c){
        return match(14,en) && match(RegAna,DefaultAna) && match(RegFocus,c) && match(14,en);
    }
    bool set(uint8_t r,uint8_t before,uint8_t next,bool &pending){
        const uint8_t en=r==14?before:ResetEn;
        if(!rst || !io.resetIsLow() || trace.pairs!=2 || !allowed(r,before,next,en) ||
           !check(en,r==14?CodeFocus:before))return false;
        pending=true;
        return io.put(r,before,next,en) && check(r==14?next:en,r==14?CodeFocus:next);
    }
    bool undo(uint8_t r,uint8_t before,uint8_t next,bool &pending){
        if(!pending)return true;
        // A failed or lost ACK never conveys the regulator state.
        uint8_t v=0;
        if(!io.get(r,v))return false;
        if(v==before){
            if(!set(r,before,next,pending))return false;
        }else if(v!=next || !check(r==14?next:ResetEn,r==14?CodeFocus:next))return false;
        pending=false;return true;
    }
    int raise(){
        if(rst || trace.pairs || !io.ready())return -20;
        for(unsigned j=0;j<2;j++){
            if(!match(0,0x82) || !match(1,0x33))return -21;
            ++trace.pairs;
        }
        if(!check(ResetEn,DefaultAna) || !check(ResetEn,DefaultAna))return -22;
        trace.codes[0]=DefaultAna;trace.enable[0]=ResetEn;
        rst=true;
        if(!io.resetLow() || !io.resetIsLow())return -23;
        trace.at[0]=io.time();trace.resetHeld=true;
        if(!set(RegFocus,DefaultAna,CodeFocus,code))return -24;
        trace.codes[1]=CodeFocus;
        if(!set(14,ResetEn,Focus,focus))return -25;
        trace.at[1]=io.time();trace.enable[1]=Focus;io.waitMs(1);
        if(!set(14,Focus,Both,ana))return -26;
        trace.at[2]=io.time();trace.enable[2]=Both;io.waitMs(1);
        vio=true;
        if(!io.resetIsLow() || !io.vioOn())return -27;
        trace.at[3]=io.time();io.waitMs(1);
        if(!io.vioReady() || !io.resetIsLow() || !check(Both,CodeFocus))return -28;
        dig=true;
        if(!io.digOn())return -29;
        trace.at[4]=io.time();io.waitMs(1);
        if(!io.digReady() || !io.vioReady() || !io.resetIsLow() || !check(Both,CodeFocus))return -30;
        trace.on=true;return 0;
    }
    int lower(){
        int rc=0;
        if(rst && !io.resetIsLow() && !io.resetLow())rc=-40;
        if(dig){
            if(io.digOff())dig=false;
            else if(!rc)rc=-41;
        }
        trace.at[5]=io.time();
        if(vio){
            if(io.vioOff())vio=false;
            else if(!rc)rc=-42;
        }
        if(!undo(14,Both,Focus,ana)){
            if(!rc)rc=-43;
            (void)undo(14,Both,Focus,ana);
        }
        trace.at[6]=io.time();
        if(!ana && trace.enable[2]){trace.enable[3]=Focus;io.waitMs(1);}
        if(!ana && !undo(14,Focus,ResetEn,focus)){
            if(!rc)rc=-44;
            (void)undo(14,Focus,ResetEn,focus);
        }
        trace.at[7]=io.time();
        if(!focus && trace.enable[1]){trace.enable[4]=ResetEn;io.waitMs(1);}
        if(!ana && !focus && !undo(RegFocus,CodeFocus,DefaultAna,code)){
            if(!rc)rc=-45;
            (void)undo(RegFocus,CodeFocus,DefaultAna,code);
        }
        if(ana || focus || code)io.hubFault();
        trace.codesRestored=rst && !code && !focus && !ana && check(ResetEn,DefaultAna);
        if(trace.codesRestored)trace.codes[2]=DefaultAna;
        trace.pinsRestored=io.restorePin();
        trace.off=!rc && trace.codesRestored && trace.pinsRestored && !dig && !vio;
        return rc?rc:(trace.off?0:-46);
    }
};
}
