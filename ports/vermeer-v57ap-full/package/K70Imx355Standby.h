// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bounded CCI master 1 byte transfers for the selected OFILM mode.
// No arbitrary control writes and no stream transition here.
#pragma once
#include "K70Imx355Init.h"
#include "K70Imx355Master.h"
namespace K70Slot2 {
inline bool lookup(uint16_t reg,uint8_t &v){
    for(auto p:K70Imx::initVermeer)if(p.address==reg){v=p.value;return true;}
    for(auto p:K70Imx::slot2Full)if(p.address==reg){v=p.value;return true;}
    return false;
}
constexpr uint32_t addressWord(uint16_t reg){
    return uint32_t(reg&255u)<<16 | uint32_t(reg>>8)<<8;
}
struct Commands {uint32_t words[5],q,load,start,done;};
inline bool prepare(uint16_t reg,bool write,uint8_t value,Commands &out){
    uint8_t expected=0;
    bool in=lookup(reg,expected);
    if(write){
        if(!in || value!=expected || reg==0x100 || reg==0x103 || reg==0x104 ||
           (reg>=0x600 && reg<=0x61f))return false;
        out={{0x1a1,6,0x39u|addressWord(reg)|(uint32_t(value)<<24),7,0x108},0x500,0x510,4,Q0Done};
    } else {
        if(!in && reg!=0x100 && reg!=0x101 && reg!=0x600 && reg!=0x601)return false;
        out={{0x1a1,6,0x2bu|addressWord(reg),0x1a,7},0x600,0x610,8,K70Imx::M1Done};
    }
    return true;
}
struct SetupLog {
    unsigned wrote,checked,readCount,writeCount,readIrq,writeIrq,first,action,value,expect,us;
    int rc,transaction;
    bool initStandby,off,complete;
    K70Imx::ModeReceipt mode;
    K70Imx::Drain drain;
};
template<class Port>
int setup(Port &p,const K70Imx::Resources &owner,unsigned epoch,
          K70Imx::CciResult a,K70Imx::CciResult b,SetupLog &trace){
    using namespace K70Imx;
    if(!epoch || !rails(owner) || !id(a) || !id(b) || !p.held(epoch) || trace.wrote || trace.checked)return -1;
    auto matches=[&](uint16_t reg,uint8_t val){
        uint8_t v=0;trace.first=reg;
        return p.held(epoch) && !p.read(reg,&v) && v==val;
    };
    if(!matches(0x100,0))return -2;
    trace.initStandby=true;
    if(!matches(0x600,0) || !matches(0x601,0))return -3;
    trace.off=true;
    for(auto cmd:initVermeer){
        trace.first=cmd.address;
        if(!p.held(epoch) || p.write(cmd.address,cmd.value))return -4;
        ++trace.wrote;
        if(!matches(cmd.address,cmd.value))return -5;
        ++trace.checked;
    }
    ModeIo io={&p,[](void *p,unsigned e){return static_cast<Port*>(p)->held(e);},
            [](void *p,uint16_t r,uint8_t *out){return static_cast<Port*>(p)->read(r,out);},
            [](void *p,uint16_t r,uint8_t v){return static_cast<Port*>(p)->write(r,v);}};
    int rc=applyMode(io,owner,epoch,a,b,slot2Full,trace.mode);
    trace.first=trace.mode.firstFault;
    if(rc)return rc-10;
    if(!p.held(epoch))return -19;
    trace.complete=true;
    return 0;
}
}
