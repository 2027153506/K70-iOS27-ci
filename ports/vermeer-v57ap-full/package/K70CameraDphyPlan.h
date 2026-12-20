// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer slot 2. The offsets and values below are hardware facts checked
// against Qualcomm's v2.1.2 DPHY map and the actual board's mode. This
// layer has no MMIO writer. Keep the common, reset and IRQ banks separate.
#pragma once
#include "K70CameraSettle.h"
namespace K70Slot2 {
namespace Dphy {
enum class Skew {Unknown,Disabled,Enabled};
struct Word {unsigned reg,value,waitUs;};
constexpr unsigned Clock=0xe00,Step=0x400;
constexpr unsigned Initial=5*5,Fixed=Initial+14+4*12,WithSkew=Fixed+4*4;
constexpr unsigned base(unsigned n){return n?Step*(n-1):Clock;}
constexpr Word lane(unsigned index){
    if(index>=WithSkew)return {~0u,~0u,0};
    if(index<Initial){
        // First pass resets each lane's calibration latch, including the clock.
        const Word preset[]={{0x94,0,0},{0xa0,0,0},{0x90,15,0},{0x98,8,0},{0x94,7,1}};
        const Word p=preset[index%5];
        return {base(index/5)+p.reg,p.value,p.waitUs};
    }
    if(index>=Fixed){
        const Word adjust[]={{0x94,0xd7,0},{0x5c,4,0},{0x60,0xbd,0},{0x64,0x7f,0}};
        const Word p=adjust[(index-Fixed)%4];
        return {Step*((index-Fixed)/4)+p.reg,p.value,0};
    }
    unsigned j=index-Initial;
    const bool clk=j<14;
    const unsigned bank=clk?Clock:Step*((j-14)/12);
    if(!clk)j=(j-14)%12;
    if(!j)return {bank+0x30,0,0};
    if(clk && j==1)return {bank+0x28,4,0};
    if(clk)--j;
    if(j==1)return {bank,clk?0x80u:0x8eu,0};
    if(clk && j==2)return {bank+0x0c,0xff,0};
    if(clk)--j;
    const Word rest[]={{0x38,clk?0x1fu:0xfeu,0},{0x2c,1,0},{0x34,15,0},
        {0x1c,10,0},{0x14,0x60,0},{0x3c,0xb8,0},{4,12,0},{0x20,0,0},
        {8,Settle::ticks,0},{0x10,0x52,0}};
    const Word p=rest[j-2];
    return {bank+p.reg,p.value,0};
}
constexpr bool safe(){
    unsigned timers=0,delays=0;
    for(unsigned i=0;i<WithSkew;i++){
        const auto p=lane(i);
        if(p.reg%4 || p.reg>=Rx::Common || p.value>255 || p.waitUs>1)return false;
        if(p.waitUs)++delays;
        for(unsigned j=0;j<5;j++)if(p.reg==Settle::reg[j]){
            if(p.value!=28 || (timers&(1u<<j)))return false;
            timers|=1u<<j;
        }
    }
    return timers==31 && delays==5;
}
static_assert(Fixed==87 && WithSkew==103 && safe(),"DPHY2 register groups");
constexpr unsigned count(Skew flag){
    return flag==Skew::Disabled?Fixed:flag==Skew::Enabled?WithSkew:0;
}
// Scan the union of both possible register sets without selecting a mode.
// No skew decision may be inferred from reset values.
constexpr unsigned Distinct=94;
struct Census {
    unsigned addresses[Distinct],fields,read[2],changes,outside,firstBad;
    unsigned char value[2][Distinct];
    int rc;
    bool make(){
        if(fields)return false;
        for(unsigned i=0;i<WithSkew;i++){
            unsigned offset=lane(i).reg,j=0;
            while(j<fields && addresses[j]!=offset)++j;
            if(j<fields)continue;
            if(fields>=Distinct)return false;
            addresses[fields++]=offset;
        }
        return fields==Distinct;
    }
    template<class P> int scan(P &io,const Settle::Census &prior){
        if(prior.rc || prior.same!=31 || prior.outside || prior.done[0]!=5 || prior.done[1]!=5 ||
           !make() || read[0] || read[1])return -1;
        for(unsigned k=0;k<2;k++){
            if(k)io.wait();
            for(unsigned j=0;j<fields;j++){
                if(!(j%8) && !Settle::cold(io))return -2;
                if(!io.online() || !io.parked())return -3;
                const unsigned v=io.read(addresses[j]);
                ++read[k];
                if(v>255){if(!outside)firstBad=addresses[j];++outside;continue;}
                value[k][j]=(unsigned char)v;
                if(k && value[0][j]!=v){if(!changes)firstBad=addresses[j];++changes;}
                for(unsigned i=0;i<5;i++)if(addresses[j]==Settle::reg[i] && v!=prior.data[k][i])return -4;
            }
            if(!Settle::cold(io))return -5;
        }
        return outside?-6:changes?-7:0;
    }
};
}
}
