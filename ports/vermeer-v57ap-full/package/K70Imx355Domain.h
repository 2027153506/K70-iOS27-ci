// SPDX-License-Identifier: BSD-2-Clause-Patent
// Scope the two exact IFE/SFE streams from both verified live FDTs.
#pragma once
#include "K70Imx355Front.h"
#include "K70Imx355Memory.h"
#include "Sm8550AppsSmmu.h"
namespace K70Slot2 {
namespace IFE {
constexpr unsigned pd[]={0x11004,0x12004,0x12294,0x13280,0x133e0};
constexpr unsigned lite[]={0x13138,0x13278,0x1312c,0x13274,0x13268};
struct Quiet {
    unsigned state[5],config[5],branch[5];
    template<class Io> bool sample(Io &b){
        if(!up(b.cc(Top),b.cc(TopCfg)))return false;
        for(unsigned i=0;i<5;i++){
            state[i]=b.cc(pd[i]);config[i]=b.cc(pd[i]+4);
            branch[i]=b.cc(lite[i]);
            if(!down(state[i],config[i]) || (branch[i]&1))return false;
        }
        for(auto x:Front::gate)if(b.cc(x)&1)return false;
        return true;
    }
};
// The selected test board exposes 97 global/context interrupts. Only
// bank 7 (SPI 104) has been observed free; never guess another slot.
constexpr unsigned Bank=7,Intid=32+104,Actlr=1,Faults=0xc00001feu,Budget=32000;
inline bool candidate(const sm8550_apps_smmu_domain &d){
    return !d.routed && d.count==2 && d.sids[0]==Front::sids[0] && d.sids[1]==Front::sids[1] &&
        d.bank==Bank && d.asid && d.asid<=255 && d.pages==128 && d.free_slots>=2 &&
        d.slots[0]!=d.slots[1] && d.slots[0]<(d.id0&255) && d.slots[1]<(d.id0&255) &&
        (d.id0&(1u<<30)) && (d.id0&(1u<<27)) && !(d.id0&256) && (d.id1&255)>Bank &&
        !(d.id1>>31) && ((d.id2>>4)&15)==1 && (d.id2&4096);
}
struct Stats {
    int rc,close,attach,mask,pick,program,audit,route,stop;
    unsigned step,bank,asid,irq,fsr,walks,lower,phase,blocked,first,prior,pristine,finalCtrl,finalAux,freeCount;
    unsigned peers[5],slot[2],original[2],last[2];
    unsigned ctrl[2],aux[2],cbar[2],cba[2],tcr[2],tcr2[2],fs[2],tt[2],mair[2],mair1[2];
    bool programmed,enabled,translated,quiesced,faulting,tlb,restored;
};
// Called only after the platform allocator verified that no enabled
// stream or overlapping SMR references this context, under its global
// lock. SCTLR.M, both TTBRs and the ownership fields must be clear.
// Disabled context attributes vary across boots. Require an unchanged
// pair under this lock instead of importing reserved bits from a log.
inline bool observedBank(const Stats &s){
    // The three audio streams are absent in the quiet image. These are
    // observed allocator results, never requested SMR slot numbers.
    const bool quiet=s.slot[0]==6 && s.slot[1]==7 && s.freeCount==97;
    const bool shared=s.slot[0]==9 && s.slot[1]==10 && s.freeCount==94;
    if(s.bank!=Bank || s.asid!=2 || !(quiet || shared))return false;
    for(unsigned i=0;i<2;i++){
        if(s.original[i]!=0x20000 || s.cbar[i] || s.cba[i] || s.tt[i] ||
           (s.ctrl[i]&1) || s.fs[i] || s.aux[i]!=3 || s.tcr[i] ||
           s.tcr2[i]==~0u)return false;
    }
    return s.ctrl[0]==s.ctrl[1] && s.tcr2[0]==s.tcr2[1] &&
           s.mair[0]==s.mair[1] && s.mair1[0]==s.mair1[1];
}
// Reset an unassigned context to the canonical disabled value. Never
// replay reset-only and reserved SCTLR bits. No routes or table changes.
constexpr unsigned BankOffset=(128u+Bank)*4096u;
template<class Io> int park(Io &io,Stats &s,unsigned offset,unsigned &writes){
    if(offset!=BankOffset || !observedBank(s) || !s.pristine || s.step!=3 ||
       s.attach || (s.first&7)!=3 || s.irq || s.fsr || s.enabled || s.translated ||
       writes || !io.off() || !io.noFault() || io.read(offset)!=s.ctrl[0] ||
       io.read(offset+4)!=s.prior || s.prior!=3)return -35;
    if(s.ctrl[0]){
        ++writes;
        io.disableUnassigned();
    }
    return !io.read(offset) && io.read(offset+4)==s.prior && io.noFault() && io.off()?0:-36;
}
}
}
