// SPDX-License-Identifier: BSD-2-Clause-Patent
// Reserve one unused camera context in a temporary boot. Select exactly
// the stage-1 format emitted by ArmSmmu4KEncodeContext for native I/O.
// A disabled, unconnected context owns no page tables or streams.
#pragma once
#include "K70Imx355Domain.h"
namespace K70Slot2 {
namespace IFE {
constexpr unsigned TypeReg=0x1000+4*Bank,FormatReg=0x1800+4*Bank;
constexpr unsigned Stage1=0x1f300,Wide=1;
struct Reservation {
    unsigned writes,format,type,ctrl,aux,held;
    template<class T> bool idle(T &io,unsigned attribute=3){
        if(!io.isolatedBank() || !io.off() || !io.noFault() || io.read(BankOffset) ||
           io.read(BankOffset+4)!=attribute)return false;
        return true;
    }
    template<class T> int reserve(T &io,unsigned fmt,unsigned typeValue){
        if(writes || held || fmt!=Wide || typeValue!=Stage1 || !idle(io) ||
           io.read(FormatReg) || io.read(TypeReg))return -38;
        ++writes;
        io.setFormat();
        format=io.read(FormatReg);
        if(format!=Wide || io.read(TypeReg) || !idle(io))return -39;
        ++writes;
        io.setType();
        type=io.read(TypeReg);
        if(type!=Stage1 || io.read(FormatReg)!=Wide || !idle(io))return -40;
        held=1;return 0;
    }
    template<class T> bool parked(T &io){
        if(!held || !idle(io))return false;
        ctrl=io.read(BankOffset);aux=io.read(BankOffset+4);
        return !ctrl && aux==3 && io.read(TypeReg)==Stage1 && io.read(FormatReg)==Wide;
    }
};
// Bank-local TLB maintenance only. The camera's FDT specifies ACTLR=1.
// Never invalidate the whole SMMU or affect a different address space.
constexpr unsigned Asid=2,Invalidate=BankOffset+0x610,Sync=BankOffset+0x7f0;
inline bool localCommand(unsigned idx,unsigned off,unsigned value){
    return (idx==0 && off==Invalidate && value==Asid) ||
           (idx==1 && off==Sync && value==~0u);
}
struct Attribute {
    unsigned writes,synced,reads[2],observed[2];
    template<class T> bool verify(T &io,Reservation &held,unsigned value){
        return held.held && held.idle(io,value) && io.read(TypeReg)==Stage1 && io.read(FormatReg)==Wide;
    }
    template<class T> int change(T &io,Reservation &held,unsigned slot){
        if(slot>1 || slot!=writes || slot!=synced || !verify(io,held,slot?Actlr:3))return -41;
        unsigned target=slot?3:Actlr;
        ++writes;
        io.setLocalAttribute(target);
        observed[slot]=io.read(BankOffset+4);
        // After a write always synchronize this ASID before continuing,
        // including a write which had no observable effect.
        if(!io.syncLocal(reads[slot]) || !reads[slot] || reads[slot]>Budget)return -42;
        ++synced;
        if(observed[slot]!=target || !verify(io,held,target))return -43;
        return 0;
    }
};
}
}
