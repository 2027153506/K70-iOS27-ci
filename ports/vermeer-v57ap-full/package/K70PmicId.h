// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "GeniI2c.h"
namespace K70Pmic {
constexpr uint8_t Address=0x5e>>1;
constexpr unsigned IdOnly=2, RailSurvey=3, BoardSurvey=4;
inline bool surveyAllowed(unsigned pairs,uint8_t id0,uint8_t id1,uint8_t index) {
    return pairs==2 && id0==0x82 && id1==0x33 && (index==0x04 || index==0x05 || index==0x0e);
}
// Verified WL2868C channel 1..7 VOUT addresses and enable byte only.
// These are configuration codes, never measurements of the loaded voltage.
inline bool boardRegister(uint8_t reg){return (reg>=3 && reg<=9) || reg==14;}
inline bool boardAllowed(unsigned pairs,uint8_t id0,uint8_t id1,uint8_t index){
    return pairs==2 && id0==0x82 && id1==0x33 && boardRegister(index);
}
inline unsigned codeMv(unsigned channel,uint8_t code){
    if(!channel || channel>7)return 0;
    return (channel<3?496:1504)+8u*code;
}
// Two on-device passes, immutable once published. Only the one board
// diagnostic can fill this; ID-only mode has no additional transactions.
struct ReadSet {
    uint8_t value[2][9];
    uint32_t us[2][9];
    unsigned count;
    bool append(unsigned pair,unsigned reg,uint8_t byte,uint64_t elapsed){
        constexpr uint8_t map[]={14,3,4,5,6,7,8,9,14};
        if(count>=18 || pair!=2+count || reg!=map[count%9] || !elapsed || elapsed>0xffffffffu)return false;
        value[count/9][count%9]=byte;
        us[count/9][count%9]=(uint32_t)elapsed;
        ++count;
        return true;
    }
    bool verified()const{
        if(count!=18)return false;
        for(unsigned i=0;i<9;i++)if(!us[0][i] || !us[1][i] || value[0][i]!=value[1][i])return false;
        return value[0][0]==value[0][8] && !(value[0][0]&127);
    }
};
static_assert((GENI_OP_WRITE<<27 | Address<<9 | GENI_STOP_STRETCH)==0x08005e04,"GENI pointer");
static_assert((GENI_OP_READ<<27 | Address<<9)==0x10005e00,"GENI read");
inline bool identity(unsigned pairs, uint8_t a,uint8_t b,bool cleaned,unsigned writes) {
    return pairs==2 && a==0x82 && b==0x33 && cleaned && !writes;
}
inline const char *reason(uint32_t irq,uint32_t length,unsigned phase) {
    if (irq&(1u<<13)) return "arbitration";
    if (irq&(1u<<12)) return "protocol";
    if (irq&(1u<<10)) return phase==GeniReadDone?"read_nack":length?"data_nack":"address_nack";
    return "controller";
}
inline int pointer(GeniI2c &bus,uint8_t reg) {
    if (reg>1 || bus.address!=Address) return -1;
    return geni_i2c_start_read(&bus,reg);
}
// No alternate slave, no protocol override, no PMIC data-write entry point.
inline int prepare(GeniI2c &bus,const GeniIo &io) {
    uint32_t cfg=0;
    int rc=geni_i2c_prepare(&bus,&io,Address,&cfg);
    return rc?rc:bus.address!=Address?-2:0;
}
}
