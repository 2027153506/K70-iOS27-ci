// SPDX-License-Identifier: BSD-2-Clause-Patent
// The FDT and the module power scripts agree on these two supply
// graphs. All other sensors, selectors and unrelated enables are fenced.
#pragma once
#include "K70Imx355Power.h"
namespace K70Slot2 {
template<unsigned Slot> struct AuxRails {
    static_assert(Slot==1 || Slot==3,"unsupported supply profile");
    static constexpr bool front=Slot==1;
    static constexpr uint8_t ana=front?0x90:0x88,all=front?0x91:ana,regA=front?7:6;
    static constexpr bool readable(uint8_t reg){
        return reg<2 || reg==14 || reg==regA || (front && reg==3);
    }
    static constexpr bool allowed(uint8_t reg,uint8_t from,uint8_t to,uint8_t en){
        if(reg!=14 || from!=en)return false;
        if(from==ResetEn && to==ana)return true;
        if(from==ana && to==ResetEn)return true;
        return front && ((from==ana && to==all) || (from==all && to==ana));
    }
};
template<unsigned Slot,class Driver> struct AuxPower:AuxRails<Slot> {
    using Spec=AuxRails<Slot>;
    Driver &io;
    SupplyRecord &trace;
    bool rst=false,anaPending=false,digPending=false,ioPending=false;
    AuxPower(Driver &d,SupplyRecord &t):io(d),trace(t){}
    bool match(uint8_t reg,uint8_t expected){
        uint8_t v=0;return io.get(reg,v) && v==expected;
    }
    bool checkCodes(){
        return match(Spec::regA,DefaultAna) && (!Spec::front || match(3,Dig));
    }
    bool check(uint8_t state){return match(14,state) && checkCodes() && match(14,state);}
    bool set(uint8_t from,uint8_t to,bool &pending){
        if(!rst || !io.resetIsLow() || trace.pairs!=2 || !Spec::allowed(14,from,to,from) ||
           !check(from))return false;
        pending=true;
        return io.put(14,from,to,from) && check(to);
    }
    bool undo(uint8_t from,uint8_t to,bool &pending){
        if(!pending)return true;
        uint8_t actual=0;
        if(!io.get(14,actual))return false;
        if(actual==from){
            if(!set(from,to,pending))return false;
        }else if(actual!=to || !check(to))return false;
        pending=false;
        return true;
    }
    bool startIO(unsigned index){
        ioPending=true;
        if(!io.vioOn())return false;
        trace.at[index]=io.time();io.waitMs(1);
        return io.vioReady() && io.resetIsLow();
    }
    bool stopIO(){
        if(!ioPending)return true;
        if(!io.vioOff())return false;
        ioPending=false;return true;
    }
    int raise(){
        if(rst || trace.pairs || !io.ready())return -30;
        for(unsigned i=0;i<2;i++){
            if(!match(0,0x82) || !match(1,0x33))return -31;
            ++trace.pairs;
        }
        if(!check(ResetEn) || !check(ResetEn))return -32;
        trace.enable[0]=ResetEn;trace.codes[0]=DefaultAna;
        rst=true;
        if(!io.resetLow())return -33;
        trace.resetHeld=true;trace.at[0]=io.time();io.waitMs(1);
        if(!Spec::front && !startIO(1))return -34;
        if(!set(ResetEn,Spec::ana,anaPending))return -35;
        trace.at[Spec::front?1:2]=io.time();trace.enable[1]=Spec::ana;io.waitMs(1);
        if(Spec::front){
            if(!set(Spec::ana,Spec::all,digPending))return -36;
            trace.at[2]=io.time();trace.enable[2]=Spec::all;io.waitMs(1);
            if(!startIO(3))return -37;
        }
        if(!io.resetIsLow() || !io.vioReady() || !check(Spec::all))return -38;
        trace.on=true;trace.at[4]=io.time();
        return 0;
    }
    int lower(){
        int rc=0;
        if(rst && !io.resetIsLow() && !io.resetLow())rc=-40;
        if(Spec::front){
            if(!stopIO() && !rc)rc=-41;
            trace.at[5]=io.time();
            if(!undo(Spec::all,Spec::ana,digPending)){
                if(!rc)rc=-42;
                (void)undo(Spec::all,Spec::ana,digPending);
            }
            if(!digPending && trace.enable[2])trace.enable[3]=Spec::ana;
        }
        trace.at[6]=io.time();
        if(!digPending && !undo(Spec::ana,ResetEn,anaPending)){
            if(!rc)rc=-43;
            (void)undo(Spec::ana,ResetEn,anaPending);
        }
        if(!anaPending && trace.enable[1])trace.enable[4]=ResetEn;
        trace.at[7]=io.time();
        if(anaPending || digPending)io.hubFault();
        if(!Spec::front && !stopIO() && !rc)rc=-44;
        trace.codesRestored=rst && !anaPending && !digPending && check(ResetEn);
        if(trace.codesRestored)trace.codes[2]=DefaultAna;
        trace.pinsRestored=io.restorePin();
        trace.off=!rc && trace.codesRestored && trace.pinsRestored && !ioPending;
        return rc?rc:(trace.off?0:-45);
    }
};
}
