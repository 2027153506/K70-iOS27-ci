// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer slot 2 only. The transport supplies regulator ownership, actual IRQ
// observations and IOMMU mappings. No static frame fallback, no user photos.
#pragma once
#include <stdint.h>
#include <stddef.h>
namespace K70Imx {
constexpr unsigned Width=3280,Height=2464,Payload=Width*10/8;
constexpr unsigned Stride=(Payload+15)&~15u,Bytes=Stride*Height;
static_assert(Payload==4100 && Stride==4112 && (Bytes&255)==0,"VFE780 units");
struct Resources {
    unsigned starts,validIdPairs,anaMinUv,anaMaxUv,digMinUv,digMaxUv;
    bool exclusive,sharedVioLease,canRestore,confirmedMode;
};
struct Path {
    unsigned csiphy,csid,vfe,wm,vc,dt,lanes,laneMap,stride;
};
constexpr Path spec={2,780,780,23,0,0x2b,4,0x3210,Stride};
inline bool path(const Path &p){
    return p.csiphy==2 && p.csid==780 && p.vfe==780 && p.wm==23 && p.vc==0 &&
        p.dt==43 && p.lanes==4 && p.laneMap==0x3210 && p.stride==Stride;
}
inline bool rails(const Resources &a) {
    return a.starts>=2 && a.validIdPairs>=4 && a.exclusive && a.sharedVioLease &&
        a.canRestore && a.confirmedMode && a.anaMinUv>0 && a.anaMinUv<=2704000 && a.anaMaxUv>=2704000 &&
        a.digMinUv>0 && a.digMinUv<=1200000 && a.digMaxUv>=1200000;
}
inline bool enable(unsigned ch,uint8_t saved,uint8_t &out) {
    if(ch!=2 && ch!=3)return false;
    unsigned bit=1u<<(ch-1);
    if(saved&bit)return false;
    out=uint8_t(saved|bit);
    return true;
}
enum Step {ResetLow,Vio1800,VanaL3,VdigL2,ResetHigh,Mclk1,InitCCI0M1,ProgramMode,
           MapDma,InitVfeRdi,InitCsid,InitPhy,Stream};
struct Req {Step op; unsigned delayMs;};
constexpr Req order[]={{ResetLow,0},{Vio1800,1},{VanaL3,1},{VdigL2,5},{ResetHigh,0},{Mclk1,8},{InitCCI0M1,0},
    {ProgramMode,0},{MapDma,0},{InitVfeRdi,0},{InitCsid,0},{InitPhy,0},{Stream,0}};
struct Mapped {
    uint64_t iova,capacity;
    unsigned generation;
    bool mapped,guarded;
};
constexpr unsigned M1Done=1u<<12,M1Error=0x60ee6000u;
struct CciResult {int rc;unsigned cci,master,version,irq,value,bytes;bool reset,queueDone;};
inline bool id(const CciResult &v) {
    return !v.rc && !v.cci && v.master==1 && v.version==0x10070000 && v.reset &&
        v.queueDone && (v.irq&M1Done) && !(v.irq&M1Error) && v.bytes==2 && v.value==0x0355;
}
}
