// SPDX-License-Identifier: BSD-2-Clause-Patent
// Full CSID780 RDI0. Enable the format counters without programming an
// expected width or height. Values at rest never qualify as a received frame.
#pragma once
#include "K70CameraIrqPort.h"
namespace K70Slot2 {
namespace Meter {
constexpr unsigned Format=0x580,Expected=0x584,Measured=0x588;
constexpr unsigned Layout=Csid::layoutWord|8u,Blanking=0xcu;
static_assert(Layout==0x485e8 && Measured==RdiIrq::Shape && !(Csid::pathWord&Csid::PathOn));
constexpr unsigned field[]={Csid::Cfg1,Format};
constexpr unsigned inactive[]={Csid::layoutWord,0},active[]={Layout,Blanking};
struct Log {
    unsigned stage,attempt,verified,restored,before[2],running[2],after[2],counters[3];
    unsigned issued,rolled,last,where,observed[2],readback[2],bad[2],prior[2];
    int rc,close;
};
constexpr bool allowed(unsigned visit,unsigned off,unsigned before,unsigned after){
    return visit<2 && off==field[visit] &&
      ((before==inactive[visit] && after==active[visit]) ||
       (before==active[visit] && after==inactive[visit]));
}
template<class Io> struct Trial {
    Io &io;Log &s;
    bool held(){
        if(!io.meterOwned() || io.csid(Csid::VcDt)!=Csid::pathWord || io.csid(Csid::Ctrl) ||
           io.csid(Csid::Period) || io.csid(Csid::Pattern)!=1 || io.csid(Expected))return false;
        for(unsigned reg:RdiIrq::status)if(io.csid(reg))return false;
        return io.meterOwned();
    }
    bool match(unsigned mask){
        if(mask>3 || mask==2 || !held())return false;
        for(unsigned j=0;j<2;j++)
            if(io.csid(field[j])!=((mask&(1u<<j))?active[j]:inactive[j]))return false;
        return held();
    }
    int start(){
        if(s.stage || s.attempt || s.verified || s.restored || !match(0))return -1;
        s.stage=1;
        for(unsigned j=0;j<2;j++)s.before[j]=io.csid(field[j]);
        io.pause();
        if(!match(0) || s.before[0]!=inactive[0] || s.before[1])return -2;
        s.stage=2;
        for(unsigned j=0;j<2;j++){
            if(!match((1u<<j)-1))return -3;
            s.attempt|=1u<<j;
            if(!io.programMeter(j,false) || !match(s.attempt))return -4;
            s.running[j]=io.csid(field[j]);
            if(s.running[j]!=active[j])return -5;
            s.verified|=1u<<j;
        }
        io.pause();
        if(!match(3))return -6;
        s.stage=3;
        return 0;
    }
    bool idle(){
        if(s.stage!=3 || !match(3))return false;
        for(unsigned j=0;j<3;j++)s.counters[j]=io.csid(Measured+4*j);
        if(s.counters[0] || s.counters[1]!=0xfff || s.counters[2])return false;
        constexpr unsigned empty[]={RdiIrq::Ping,RdiIrq::Pong,RdiIrq::Qsof,RdiIrq::Qsof+4,
                          RdiIrq::Qeof,RdiIrq::Qeof+4};
        for(unsigned reg:empty)if(io.csid(reg))return false;
        return match(3);
    }
    int stop(){
        for(unsigned j=2;j;){
            --j;
            const unsigned bit=1u<<j;
            if(!(s.attempt&bit) || (s.restored&bit))continue;
            if(!held())return -7;
            const unsigned prior=io.csid(field[j]);
            if(prior!=inactive[j] && (prior!=active[j] || !io.programMeter(j,true)))return -8;
            if(!match(bit-1))return -9;
            s.after[j]=io.csid(field[j]);
            if(s.after[j]!=inactive[j])return -10;
            s.restored|=bit;
        }
        return s.attempt && (!match(0) || s.restored!=s.attempt)?-11:0;
    }
};
}
}
