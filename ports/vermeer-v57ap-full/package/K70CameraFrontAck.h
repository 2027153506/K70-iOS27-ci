// SPDX-License-Identifier: BSD-2-Clause-Patent
// VFE780 TOP status bank 1. Acknowledge only the RDI0 boundary bits
// after the sensor and WM have stopped and both SPIs are masked.
// The word is supplementary evidence, never a DMA completion.
#pragma once
namespace K70Slot2 {
namespace FrontAck {
constexpr unsigned Begin=0x100,End=0x200,Both=Begin|End;
constexpr unsigned Status=0x48,Clear=0x40,Commit=0x30;
struct Log {unsigned before,second,issued,after;int rc;};
template<class Port> int retire(Port &p,Log &s){
    if(s.issued || s.rc || !p.halted())return -1;
    s.before=p.read(Status);
    if(s.before&~Both)return -2;
    p.pause();s.second=p.read(Status);
    if(!p.halted() || s.second!=s.before)return -3;
    if(s.before){
        if(!p.ownsPosted() || p.read(Status)!=s.before || !p.halted())return -4;
        s.issued=1;
        if(!p.clear(s.before))return -5;
        s.issued=2;
        if(!p.commit())return -6;
        p.pause();
    }
    s.after=p.read(Status);
    return (s.after || !p.halted() || p.read(Status))?-7:0;
}
}
}
