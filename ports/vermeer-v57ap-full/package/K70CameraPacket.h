// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer CSID780 CSI2 input. Only metadata is read. No pixel source.
#pragma once
#include "K70CameraCsid.h"
namespace K70Slot2 {
namespace Packet {
constexpr unsigned Control=0x208,Strobe=0x20c,Header=0x220,Ecc=0x224,Footer=0x228;
constexpr unsigned Total=0x240,Corrections=0x244,CrcErrors=0x248;
constexpr unsigned Event=1u<<8,Status=K70Imx::Irq780::Rx;
constexpr unsigned Select=(K70Imx::spec.dt<<4)|(K70Imx::spec.vc<<10)|1u;
static_assert(Select==0x2b1 && Header+8==Footer && Status==0x9c);
struct Raw {
    unsigned count,corrected,errors,header,ecc,footer;
    unsigned vc()const{return (header>>22)&31;}
    unsigned dt()const{return (header>>16)&63;}
    unsigned bytes()const{return header&65535;}
    bool completeLine()const{
        return vc()==K70Imx::spec.vc && dt()==K70Imx::spec.dt &&
            bytes()==K70Imx::Payload && (footer>>16)==(footer&65535) &&
            footer!=~0u && ecc!=~0u;
    }
};
struct Reading {
    unsigned control,rx;
    Raw packet;
    bool valid(unsigned firstCount)const{
        return control==Select && (rx&Event) && !(rx&~(0xffu|Event)) &&
           !packet.corrected && !packet.errors && packet.count>firstCount &&
           packet.count!=~0u && packet.completeLine();
    }
    template<class P> bool latch(P &p,unsigned epoch){
        if(!epoch || control || !p.packetHeld(epoch))return false;
        Reading r={};r.control=p.csid(Control);r.rx=p.csid(Status);
        if(r.control!=Select || !(r.rx&Event))return false;
        Raw &q=r.packet;
        q.header=p.csid(Header);q.ecc=p.csid(Ecc);q.footer=p.csid(Footer);
        q.count=p.csid(Total);q.corrected=p.csid(Corrections);q.errors=p.csid(CrcErrors);
        // The counter can run between reads. The captured packet may not
        // change until the owner explicitly resets its one-shot latch.
        if(!p.packetHeld(epoch) || p.csid(Control)!=r.control || p.csid(Status)!=r.rx ||
           p.csid(Header)!=q.header || p.csid(Ecc)!=q.ecc || p.csid(Footer)!=q.footer ||
           p.csid(Corrections)!=q.corrected || p.csid(CrcErrors)!=q.errors ||
           p.csid(Total)<q.count || !p.packetHeld(epoch))return false;
        *this=r;return true;
    }
};
}
}
