// SPDX-License-Identifier: BSD-2-Clause-Patent
// Full VFE780, RDI0. Isolated test of the client gate while both the
// decoder and the source remain stopped. Never post an address here.
#pragma once
#include "K70CameraWriter.h"
namespace K70Slot2 {
namespace WmGate {
constexpr unsigned Cold=0x10,Run=0x10001,Stop=0;
static_assert(Writer::Cfg==0x2500 && Writer::Address==0x2504 && Writer::Consumed==0x2574,
              "WM23 only");
struct Log {
    unsigned issued,matched,seen,read[5],restored,idle;
    int rc,close;
};
template<class IO> struct Qualify {
    IO &io;Log &s;
    bool capture(unsigned i,unsigned expect){
        if(i>=5 || !io.held())return false;
        s.read[i]=io.cfg();s.seen|=1u<<i;
        if(s.read[i]!=expect || io.cfg()!=expect || !io.inactive() || !io.held())return false;
        ++s.idle;
        return true;
    }
    bool set(unsigned bit,unsigned from,unsigned to){
        if(!io.held() || (s.issued&bit) || io.cfg()!=from || (bit!=2 && !io.inactive()) || !io.held())return false;
        s.issued|=bit;
        if(!io.update(from,to) || !io.held() || io.cfg()!=to)return false;
        s.matched|=bit;return true;
    }
    int start(){
        if(s.issued || s.seen || s.rc || s.close || !capture(0,Cold) || !io.prepared())return -1;
        if(!set(1,Cold,Run))return -2;
        for(unsigned j=1;j<=2;j++){
            io.pause();
            if(!capture(j,Run))return -3;
        }
        return 0;
    }
    int stop(){
        if(!s.issued)return 0;
        if(!io.held() || (s.issued&6) || s.restored)return -4;
        auto cfg=io.cfg();
        if(cfg==Run){
            if(!set(2,Run,Stop))return -5;
        }else if(cfg==Cold && !(s.matched&1)){
            if(!capture(4,Cold))return -6;
            s.restored=1;return 0;
        }else if(cfg!=Stop)return -7;
        io.pause();
        if(!capture(3,Stop) || !set(4,Stop,Cold))return -8;
        io.pause();
        if(!capture(4,Cold))return -9;
        s.restored=1;return 0;
    }
};
}
}
