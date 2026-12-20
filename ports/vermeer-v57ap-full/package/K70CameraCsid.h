// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only the full IFE0 instance in the two vermeer trees. Use packed
// payloads end to end, matching the v6.17 CAMSS CSID780 and VFE780.
// Never couple the vendor's unpacked MSB route to a RAW10 allocation.
#pragma once
#include "K70Imx355Rdi.h"
#include "K70CameraRetired.h"
namespace K70Slot2 {
namespace Csid {
using K70Imx::spec;
constexpr unsigned VcDt=0x500,Cfg1=0x510,Period=0x54c,Pattern=0x548;
constexpr unsigned Wires=0x200,Ecc=0x204,Ctrl=0x504;
constexpr unsigned PathOn=1u<<31,PayloadOnly=15;
constexpr unsigned pathWord=(spec.vc<<22)|(spec.dt<<16)|(PayloadOnly<<12)|(1u<<8)|(1u<<6);
// On the disconnected, idle full CSID0 of this board CFG1 starts
// with bit 18 set. Leave that bit alone. The IRQ pattern is already 1.
constexpr unsigned cfgIdle=1u<<18;
constexpr unsigned layoutWord=cfgIdle|(1u<<15)|(1u<<10)|(3u<<7)|(3u<<5);
constexpr unsigned laneWord=((spec.csiphy+1)<<20)|(spec.laneMap<<4)|(spec.lanes-1);
constexpr unsigned disconnected=(spec.laneMap<<4)|(spec.lanes-1);
constexpr unsigned decoderVersion=0x30000001,resetOnly=1u;
static_assert(pathWord==0x2bf140 && !(pathWord&PathOn) && layoutWord==0x485e0 && laneWord==0x332103,
              "only disabled RAW10 VC0, full CSID0 and DPHY2");
static_assert(K70Imx::Payload*8==10*K70Imx::Width && K70Imx::Bytes==4112u*2464u,"RAW10 frame size");
struct Pair {unsigned offset,value;};
constexpr Pair pathSetup[]={{VcDt,pathWord},{Cfg1,layoutWord},{Period,0},{Pattern,1}};
constexpr Pair wireSetup[]={{Wires,laneWord},{Ecc,1}};
constexpr unsigned Words=4;
constexpr unsigned idlePath[Words]={0,cfgIdle,0,1};
constexpr bool mayWritePath(unsigned reg,unsigned prior,unsigned value){
    for(unsigned i=0;i<2;i++)if(reg==pathSetup[i].offset)
        return (prior==idlePath[i] && value==pathSetup[i].value) ||
               (value==idlePath[i] && prior==pathSetup[i].value);
    return false;
}
static_assert(!mayWritePath(Period,0,1) && !mayWritePath(Pattern,1,0) &&
              !mayWritePath(Cfg1,0,layoutWord) && !mayWritePath(VcDt,0,PathOn|pathWord),"idle path fields only");
constexpr bool pathRegister(unsigned reg){
    for(auto &p:pathSetup)if(reg==p.offset)return true;
    return false;
}
static_assert(!pathRegister(Wires) && !pathRegister(Ctrl) && !pathRegister(0x14) && !pathRegister(0x18),
              "data type programming may not start, reset or acknowledge the receiver");
struct Log {
    unsigned phase,initial[Words],again[Words],program[Words],after[Words],changed,checked,restored;
    unsigned bad,word;
    int rc,close;
};
template<class Port> struct Setup {
    Port &io;
    Log &s;
    bool disabled() {
        if(!io.usable() || io.csid(0)!=decoderVersion || (io.csid(VcDt)&PathOn) || io.csid(Ctrl) ||
           io.csid(Wires)!=disconnected || io.csid(0x80)!=resetOnly)return false;
        constexpr unsigned zero[]={0x7c,0x8c,0x90,0x9c,0xa0,0xec,0xf0};
        for(auto r:zero)if(io.csid(r))return false;
        return io.vfe(0x2500)==0x10 && !io.vfe(0xc28) && Retired::consumed(io.vfe(0x2574)) && io.usable();
    }
    int fail(int code,unsigned reg,unsigned val){s.bad=reg;s.word=val;return code;}
    int snapshot() {
        if(s.phase || s.changed || !disabled())return -1;
        s.phase=1;
        for(unsigned p=0;p<2;p++) {
            if(p)io.pause();
            if(!disabled())return -2;
            for(unsigned i=0;i<Words;i++){
                auto reg=pathSetup[i].offset;
                auto value=io.csid(reg);
                (p?s.again:s.initial)[i]=value;
                if(p && s.initial[i]!=value)return fail(-3,reg,value);
            }
        }
        if(!disabled())return -4;
        s.phase=2;return 0;
    }
    int prepare(){
        if(s.phase!=2 || s.changed || !disabled())return -5;
        // Reject previously configured paths. No hardware of another
        // owner may be reset just to make the trial pass.
        for(unsigned i=0;i<Words;i++)
            if(s.initial[i]!=idlePath[i] || s.again[i]!=idlePath[i])return fail(-6,pathSetup[i].offset,s.initial[i]);
        s.phase=3;
        for(unsigned i=0;i<Words;i++){
            const auto p=pathSetup[i];
            if(!disabled())return -7;
            unsigned current=io.csid(p.offset);
            if(current!=s.initial[i])return fail(-8,p.offset,current);
            if(current!=p.value){
                s.changed|=1u<<i;
                if(!mayWritePath(p.offset,current,p.value) || !io.pathWrite(p.offset,p.value))return fail(-9,p.offset,current);
            }
            s.program[i]=io.csid(p.offset);
            if(s.program[i]!=p.value)return fail(-10,p.offset,s.program[i]);
            ++s.checked;
        }
        if(!disabled())return -11;
        s.phase=4;return 0;
    }
    int restore(){
        if(!s.phase)return 0;
        if(!disabled())return -12;
        if(s.phase<3)return s.changed?-13:0;
        int result=0;
        for(unsigned j=Words;j;){
            unsigned i=--j;const auto p=pathSetup[i];
            if(!disabled())return -14;
            unsigned word=io.csid(p.offset);
            if((s.changed&(1u<<i)) && word!=s.initial[i]){
                if(word!=p.value || !mayWritePath(p.offset,word,s.initial[i]) ||
                   !io.pathWrite(p.offset,s.initial[i])){result=-15;continue;}
            }
            s.after[i]=io.csid(p.offset);
            if(s.after[i]!=s.initial[i])result=-16;
            else ++s.restored;
        }
        return disabled()?result:-17;
    }
};
}
}
