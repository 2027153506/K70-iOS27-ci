// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer CAM_CC Lucid OLE. Local PLL0 and PLL3 only. The caller
// owns the camera domain and votes, and keeps all consumers parked
// throughout clock calibration and again before disabling the PLLs.
#pragma once
#include "K70Imx355Front.h"
namespace K70Slot2 {
namespace CamPll {
struct Settings {
    unsigned offset,l,alpha,user;
    constexpr uint64_t rateHz()const{
        return (19200000ull*((uint64_t(l&0xffff)<<16)+alpha))>>16;
    }
};
constexpr Settings target[]={{0,0x4444003e,0x8000,0x8400},{0x3000,0x44440030,0x8aaa,0x400}};
static_assert(target[0].rateHz()==1200000000 && target[1].rateHz()==931999804,"Kalama XO");
constexpr unsigned Lock=1u<<31,Reset=4,Output=1,Calibration=0x100;
constexpr unsigned regs[]={0x10,0x14,0x18,0x1c,0x30,0x34,0x38};
constexpr unsigned cold[]={0,0,1,0x805,0,0x8000,0x32};
// All 42 Kalama CAM_CC RCGRs. Source zero is TCXO or SLEEP_CLK.
// A disabled branch alone does not prove that its RCGR is parked.
constexpr unsigned consumers[]={
    0x10278,0x13de0,0x13900,0x13a30,0x13b60,0x11290,0x1353c,
    0x15980,0x15ab8,0x15bec,0x15d20,0x15e54,0x15f88,0x160bc,
    0x161f0,0x13ca8,0x10018,0x137c4,0x11018,0x11154,0x12018,
    0x12154,0x122a8,0x123e4,0x13000,0x1313c,0x103cc,0x13674,
    0x15000,0x15130,0x15260,0x15390,0x154c0,0x155f0,0x15720,
    0x15850,0x13f24,0x13294,0x133f4,0x141a0,0x10148,0x14070
};
struct Parking {
    unsigned scans,off,command,cfg;
    template<class Io> bool check(Io &b){
        if(!down(b.cc(Front::bank),b.cc(Front::bank+4)))return false;
        for(auto g:Front::gate)if(b.cc(g)&1){off=g;command=b.cc(g);return false;}
        for(auto x:consumers){
            const unsigned a=b.cc(x),v=b.cc(x+4);
            if((a&3) || v==~0u || (!(a&ClkOff) && (v&0x700)) || a!=b.cc(x)){
                off=x;command=a;cfg=v;return false;
            }
        }
        ++scans;return true;
    }
};
struct Receipt {
    unsigned stage,attempts,fail,value,before,calibrated,locked,op,post,user,changed,restored;
    unsigned last,lastOp,lastUser,resetConfirmed,lockedUs;
    int rc,close;
};
template<class Io> struct Source {
    Io &io;
    Receipt &s;
    const unsigned idx;
    bool owned=false,running=false;
    unsigned read(unsigned off){return io.cc(target[idx].offset+off);}
    bool store(unsigned off,unsigned word,unsigned mask=~0u){
        io.set(target[idx].offset+off,word);
        const unsigned now=read(off);
        if(!((now^word)&mask))return true;
        if(!s.fail){s.fail=target[idx].offset+off+1;s.value=now;}
        return false;
    }
    bool mode(unsigned bits){
        const unsigned prior=read(0);
        return store(0,(prior&~(Reset|Output))|bits,Reset|Output);
    }
    bool initial(){
        if(idx>1 || !io.powered() || !io.parked())return false;
        if(read(0)!=Calibration || read(4) || read(8)!=4 || read(12) ||
           read(0x20)!=0x20485699 || read(0x24)!=0x182261 || read(0x28)!=0x82aa299c || read(0x2c))return false;
        for(unsigned i=0;i<7;i++)if(read(regs[i])!=cold[i])return false;
        return true;
    }
    bool stable(){
        if(!owned || !running || !io.powered())return false;
        const auto &p=target[idx];
        return (read(0)&(Lock|Reset|Output|Calibration))==(Lock|Reset|Output) &&
            read(4)==1 && read(0x10)==p.l && read(0x14)==p.alpha && read(0x18)==(p.user|7) &&
            read(0x1c)==5;
    }
    int cycle(){
        if(!io.powered() || !io.parked() || !store(4,1))return -7;
        ++s.attempts;
        const uint64_t t=io.time();
        for(unsigned j=0;j<400;j++){
            s.locked=read(0);
            if((s.locked&(Lock|Reset|Output|Calibration))==(Lock|Reset))break;
            io.wait();
        }
        s.lockedUs=unsigned(io.time()-t);
        if((s.locked&(Lock|Reset|Output|Calibration))!=(Lock|Reset))return -8;
        if(!store(0x18,target[idx].user|7) || !mode(Reset|Output))return -9;
        s.op=read(4);s.post=read(0);s.user=read(0x18);
        running=true;
        return stable()?0:-10;
    }
    bool standby(){
        running=false;
        if(!mode(Reset) || !store(0x18,read(0x18)&~7u) || !store(4,0))return false;
        for(unsigned i=0;i<400;i++){
            if(!(read(0)&(Lock|Output)))return true;
            io.wait();
        }
        return false;
    }
    int start(){
        if(owned || s.stage || !initial())return -1;
        io.wait();
        if(!initial())return -2;
        s.stage=1;s.before=read(0);
        const auto &p=target[idx];
        const unsigned words[]={p.l,p.alpha,p.user,5,3,0x9000,0x34};
        owned=true;
        for(unsigned j=0;j<7;j++){
            ++s.changed;
            if(!store(regs[j],words[j]))return -3;
        }
        s.stage=2;
        if(!io.powered() || !io.parked() || !store(4,0) || !mode(Reset))return -4;
        s.resetConfirmed=1;
        io.wait();
        if(read(0)&Calibration){
            s.stage=3;
            const int rc=cycle();
            if(rc)return rc;
            if(!standby())return -5;
            io.wait();
        }
        s.calibrated=read(0);
        if((s.calibrated&(Lock|Output|Reset|Calibration))!=Reset)return -6;
        s.stage=4;
        int rc=cycle();if(rc)return rc;
        s.stage=5;return 0;
    }
    int stop(){
        if(!owned)return 0;
        if(idx>1 || !io.parked())return -11;
        if((s.resetConfirmed || (read(0)&Reset)) && !standby())return -12;
        if((read(0)&(Output|Lock)) || read(4) || !mode(0))return -13;
        for(unsigned j=s.changed;j>0;j--){
            if(!store(regs[j-1],cold[j-1]))return -14;
            ++s.restored;
        }
        s.last=read(0);s.lastOp=read(4);s.lastUser=read(0x18);
        if(s.last&(Output|Lock|Reset) || s.lastOp || s.lastUser!=1)return -15;
        for(unsigned j=0;j<7;j++)if(read(regs[j])!=cold[j])return -16;
        running=owned=false;return 0;
    }
};
}
}
