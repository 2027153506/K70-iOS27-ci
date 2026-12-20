// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only the configuration part of VFE780 RDI0 client 23. No image
// address, write enable, IRQ clear, camera pattern or shared bus writes.
#pragma once
#include "K70Imx355Spec.h"
#include "K70CameraRetired.h"
namespace K70Slot2 {
namespace Writer {
constexpr unsigned Cfg=0x2500,Address=0x2504,FrameInc=0x2508,Offset=0x2570,Consumed=0x2574;
constexpr unsigned Fields=8;
struct Word {unsigned reg,value;};
constexpr Word settings[Fields]={
    {0x250c,65535},{0x2514,65535},{0x2518,0}, // MIPI payload, frame based
    {0x2530,0},{0x2534,1},{0x2538,0},{0x253c,1},
    {0x2560,0} // no speculative prefetch into a protected boundary
};
constexpr bool selectable(unsigned reg){
    for(const auto &entry:settings)if(reg==entry.reg)return true;
    return false;
}
// CAM VFE780 bus v3 uses two full-width bit patterns here. 0xffffffff
// cannot be a universal "no device" test for these two words.
constexpr bool pattern(unsigned reg){return reg==0x2534 || reg==0x253c;}
static_assert(!selectable(Cfg) && !selectable(FrameInc) && !selectable(Address) && !selectable(Offset),
              "geometry may not enable or enqueue");
struct Log {
    unsigned step,before[Fields],repeat[Fields],reads[2],program[Fields],after[Fields],ctrl[2],addr[2],changed,verified,restored,fail,value;
    int rc,close;
};
template<class Io> struct Setup {
    Io &io;Log &s;
    bool quiet(){
        return io.online() && io.read(0)==0x30010000 && io.read(0xc00)==0x30000000 &&
            io.read(4)==0x7c80011a && io.read(Cfg)==0x10 && !io.read(0x44) && !io.read(0x48) &&
            !io.read(0xc28) && !io.read(0xc2c) && !io.read(0x2528) && Retired::consumed(io.read(Consumed));
    }
    int prepare(){
        if(s.step || s.changed || !quiet())return -1;
        s.step=1;
        s.ctrl[0]=io.read(Cfg);s.addr[0]=io.read(Consumed);
        if(s.ctrl[0]!=0x10 || s.addr[0])return -3;
        for(unsigned pass=0;pass<2;pass++){
            if(pass)io.wait();
            if(!quiet())return -3;
            auto dst=pass?s.repeat:s.before;
            for(unsigned i=0;i<Fields;i++){
                if(!io.online())return -3;
                dst[i]=io.read(settings[i].reg);
                ++s.reads[pass];
            }
            if(!quiet())return -3;
        }
        for(unsigned i=0;i<Fields;i++){
            const unsigned reg=settings[i].reg;
            if(s.before[i]!=s.repeat[i] || (s.before[i]==~0u && !pattern(reg))){
                s.fail=reg;s.value=s.repeat[i];
                return s.before[i]!=s.repeat[i]?-4:-2;
            }
        }
        s.step=2;
        for(unsigned i=0;i<Fields;i++){
            if(!quiet())return -5;
            const auto &q=settings[i];
            if(io.read(q.reg)!=s.before[i])return -6;
            if(s.before[i]!=q.value){
                s.changed|=1u<<i;
                if(!io.update(q.reg,q.value))return -7;
            }
            s.program[i]=io.read(q.reg);
            if(s.program[i]!=q.value){s.fail=q.reg;s.value=s.program[i];return -8;}
            ++s.verified;
        }
        s.step=3;
        return quiet()?0:-9;
    }
    int restore(){
        if(!s.step)return 0;
        if(!quiet())return -10;
        if(s.step==1){
            s.ctrl[1]=io.read(Cfg);s.addr[1]=io.read(Consumed);
            return s.changed || s.ctrl[1]!=0x10 || s.addr[1]?-11:0;
        }
        int error=0;
        for(unsigned j=Fields;j>0;){
            unsigned i=--j;const auto &q=settings[i];
            if(!quiet())return -12;
            const unsigned current=io.read(q.reg);
            if(s.changed&(1u<<i)){
                if(current!=s.before[i] && (current!=q.value || !io.update(q.reg,s.before[i]))){
                    error=-13;continue;
                }
            }
            s.after[i]=io.read(q.reg);
            if(s.after[i]!=s.before[i])error=-14;
            else ++s.restored;
        }
        s.ctrl[1]=io.read(Cfg);s.addr[1]=io.read(Consumed);
        return quiet()?error:-15;
    }
};
}
}
