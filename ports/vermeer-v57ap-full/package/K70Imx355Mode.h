// SPDX-License-Identifier: BSD-2-Clause-Patent
// Mode programming is strictly downstream of verified power, initialization,
// both passes of the exact slot 2 ID, and a live, exclusive CCI0 M1 lease.
#pragma once
#include "K70Imx355Spec.h"
namespace K70Imx {
struct Reg {uint16_t address;uint8_t value;};
// Derived from the verified local OFILM mode via scripts/read_imx355_mode.py.
// Address BE16 and data U8 SHA-256 9cca8b27a6292e23105112952994583b6625101d56a549a8dca0309192e00685
constexpr Reg slot2Full[] = {
    {0x0112,0x0a},{0x0113,0x0a},{0x0114,0x03},{0x0342,0x0e},{0x0343,0x58},{0x0340,0x0a},
    {0x0341,0x36},{0x0344,0x00},{0x0345,0x00},{0x0346,0x00},{0x0347,0x00},{0x0348,0x0c},
    {0x0349,0xcf},{0x034a,0x09},{0x034b,0x9f},{0x0220,0x00},{0x0222,0x01},{0x0900,0x00},
    {0x0901,0x11},{0x0902,0x00},{0x034c,0x0c},{0x034d,0xd0},{0x034e,0x09},{0x034f,0xa0},
    {0x0301,0x05},{0x0303,0x01},{0x0305,0x02},{0x0306,0x00},{0x0307,0x78},{0x030b,0x01},
    {0x030d,0x02},{0x030e,0x00},{0x030f,0x4b},{0x0310,0x00},{0x0700,0x00},{0x0701,0x10},
    {0x0820,0x0b},{0x0821,0x40},{0x3088,0x04},{0x6813,0x02},{0x6835,0x07},{0x6836,0x01},
    {0x6837,0x04},{0x684d,0x07},{0x684e,0x01},{0x684f,0x04},{0x3060,0x00},{0x0202,0x0a},
    {0x0203,0x2c},{0x0204,0x00},{0x0205,0x00},{0x020e,0x01},{0x020f,0x00},{0x0b06,0x00},
};
constexpr unsigned ModeCount=sizeof slot2Full/sizeof slot2Full[0];
static_assert(ModeCount==54,"slot 2 full mode");
inline bool approvedMode(const Reg *entries,size_t n) {
    if(!entries || n!=ModeCount)return false;
    for(size_t i=0;i<n;++i)
        if(entries[i].address!=slot2Full[i].address || entries[i].value!=slot2Full[i].value)
            return false;
    return true;
}
struct ModeIo {
    void *ctx;
    bool (*held)(void *,unsigned epoch);
    int (*read8)(void *,uint16_t,uint8_t *);
    int (*write8)(void *,uint16_t,uint8_t);
};
struct ModeReceipt {unsigned wrote,verified;uint16_t firstFault;bool standby,patternOff;uint8_t orientation;bool orientationRead;};
template <size_t N>
inline int applyMode(ModeIo bus,const Resources &resources,unsigned epoch,
              CciResult a,CciResult b,const Reg (&table)[N],ModeReceipt &out) {
    out={};
    if(!approvedMode(table,N) || !rails(resources) || !epoch || !id(a) || !id(b) || !bus.ctx ||
       !bus.held || !bus.read8 || !bus.write8 || !bus.held(bus.ctx,epoch))return -1;
    for(unsigned i=0;i<N;i++){
        auto r=table[i].address;
        // No stream, software reset, group hold or test pattern control.
        if(r==0x100 || r==0x103 || r==0x104 || (r>=0x600 && r<=0x61f))return -2;
        for(unsigned j=0;j<i;j++)if(r==table[j].address)return -2;
    }
    auto check=[&](uint16_t r,uint8_t wanted){
        out.firstFault=r;uint8_t rd=0;
        return bus.held(bus.ctx,epoch) && !bus.read8(bus.ctx,r,&rd) && rd==wanted;
    };
    if(!check(0x100,0))return -3;
    out.standby=true;
    if(!check(0x600,0) || !check(0x601,0))return -4;
    out.patternOff=true;
    for(const auto &v:slot2Full) {
        out.firstFault=v.address;
        if(!bus.held(bus.ctx,epoch) || bus.write8(bus.ctx,v.address,v.value))return -5;
        ++out.wrote;
        if(!check(v.address,v.value))return -6;
        ++out.verified;
    }
    if(!check(0x100,0) || !check(0x600,0) || !check(0x601,0))return -7;
    // The table does not program orientation. Read both flip bits from
    // hardware only after all mode writes and both standby checks.
    out.firstFault=0x101;
    if(!bus.held(bus.ctx,epoch) || bus.read8(bus.ctx,0x101,&out.orientation) ||
       (out.orientation & 0xfc) || !bus.held(bus.ctx,epoch))return -8;
    out.orientationRead=true;
    out.firstFault=0;return 0;
}
}
