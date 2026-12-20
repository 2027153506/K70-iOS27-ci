// SPDX-License-Identifier: BSD-2-Clause-Patent
// Keep path QTimer values separate from the ISR's clock. One full-word
// snapshot can contain EOF + WM done, but cannot order SOF against EOF.
// The earlier SOF must have its own interrupt and acknowledgement.
#pragma once
#include "K70CameraStreamIrq.h"
namespace K70Slot2 {
namespace Arrival {
struct Sequence {
    uint64_t first,last,firstIRQ,eofIRQ,previous,priorTick,priorFirst;
    unsigned seen,together,single;
    unsigned usec[2],ticks[2];
    int error;
    int reject(int rc){if(!error)error=rc;return error;}
    // ns is the kernel's conversion of this IRQ tick minus firstIRQ.
    // Do not equate that host timestamp with the CSID counter.
    int observe(const StreamIrq::Sample &s,const K70Imx::Mapped &span,
                unsigned generation,uint64_t ns){
        using namespace K70Imx;
        if(error)return error;
        RdiIrq::Observation o{};
        if(seen>=2 || !buffer(span,generation) || !s.event(o,generation) ||
           o.edge.unsafe() || s.e.tick<=priorTick || s.pre!=s.e.top || s.post ||
           s.written!=(1u|(s.e.rx?2u:0u)|(s.e.done?4u:0u)|(s.e.rdi?8u:0u)))return reject(-1);
        priorTick=s.e.tick;
        const auto &e=o.edge;
        const unsigned event=e.rdi&Irq780::PathBits;
        if(!event && !e.done)return e.rdi==RdiArm::Update?0:reject(-2);
        if(event==16){
            if(e.done || first || last || !s.first || s.first<=previous ||
               (s.last && s.last!=previous))return reject(-3);
            if(seen && (s.first-priorFirst<630000 || s.first-priorFirst>650000))return reject(-4);
            first=s.first;firstIRQ=e.tick;return 0;
        }
        if(!first || first!=s.first || s.last<=first || event==24)return reject(-5);
        if(event==8){
            if(last || eofIRQ || e.tick<=firstIRQ || s.last-first>620000 ||
               s.last-first<590000 || ns<30000000 || ns>33000000)return reject(-6);
            const auto delta=unsigned(s.last-first);
            // QTimer is 19.2 MHz. Reject an IRQ processing skew over 500 us.
            const uint64_t expected=uint64_t(delta)*10000u/192u;
            if(ns+500000<expected || expected+500000<ns)return reject(-7);
            last=s.last;eofIRQ=e.tick;
            ticks[seen]=delta;usec[seen]=unsigned(ns/1000u);
            if(!e.done)return 0;
        }
        if(e.done!=Irq780::Group12 || !last || !eofIRQ || s.last!=last ||
           e.tick<eofIRQ || (!event && e.tick==eofIRQ) ||
           (uint64_t(e.consumed)<<8)!=span.iova)return reject(-8);
        if(event==8)++together;else ++single;
        previous=last;priorFirst=first;
        first=last=firstIRQ=eofIRQ=0;
        ++seen;
        return 1;
    }
    bool closed()const{return !error && seen && !first && !last && seen==together+single;}
};
}
}
