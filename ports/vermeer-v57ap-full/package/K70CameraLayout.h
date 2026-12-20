// SPDX-License-Identifier: BSD-2-Clause-Patent
// IMX355 slot 2. Examine only a retired, cache-invalidated span whose
// bounds and tail have been checked. Never print a pixel, row or CRC list.
// CSI-2 long packet CRC: reflected x^16+x^12+x^5+1, initial value 0xffff.
#pragma once
#include "K70Imx355Spec.h"
namespace K70Slot2 {
namespace Layout {
using K70Imx::Height;
using K70Imx::Payload;
using K70Imx::Stride;
using K70Imx::Bytes;
static_assert(Payload==4100 && Height==2464 && Stride==4112,"vermeer IMX355");
inline unsigned crc16(const uint8_t *p,unsigned n){
    unsigned state=65535;
    while(n--){
        state^=*p++;
        for(unsigned i=0;i<8;i++)state=(state>>1)^((0u-(state&1u))&0x8408u);
    }
    return state;
}
struct Note {
    unsigned used,lead,blocks,extra,empty,single,aligned,first,crcAt,crcHits;
    unsigned evidence,period,top,bottom,flat;
};
inline unsigned diff(unsigned a,unsigned b){return a>b?a-b:b-a;}
// End of non-zero data is a lower bound on written bytes, not a size.
// Test EVERY integer pitch that can fit. CSI-2 gives four MSBs and a
// shared low-bit byte per five bytes. Compare same-colour MSBs in pairs
// in every group against the low byte as a separate negative control.
// No attempt to synthesize missing pixels or hide an ambiguous result.
inline bool measure(const uint8_t *p,size_t size,unsigned crc,bool known,Note &r){
    if(!p || size!=Bytes || r.used || r.evidence || r.first || r.period || crc>65535)return false;
    unsigned end=Bytes;
    while(end && !p[end-1])--end;
    if(!end)return false;
    r.used=end;
    while(r.lead<end && !p[r.lead])++r.lead;
    r.blocks=end/Height;
    r.extra=end%Height;
    if(known){
        for(unsigned i=0;i<=32;i++){
            if(crc16(p+i,Payload)!=crc)continue;
            r.crcAt=i;++r.crcHits;
        }
        r.first=r.crcHits==1 && !r.crcAt;
    }
    unsigned pitch=0;
    for(unsigned n=Payload;n<=Stride;n++){
        const unsigned limit=Height*n;
        if(end<=limit && limit-end<=n-Payload+16){pitch=n;++r.single;}
    }
    if(r.single!=1 || !pitch)return false;
    r.period=pitch;
    for(unsigned y=0;y<Height;y++){
        const auto row=p+y*pitch;
        unsigned pad=0;
        for(unsigned j=Payload;j<pitch;j++)pad|=row[j];
        if(!pad)++r.empty;
        unsigned hi=0,lo=0;
        for(unsigned j=0;j<Payload;j+=5){
            hi+=diff(row[j],row[j+2])+diff(row[j+1],row[j+3]);
            lo+=diff(row[j+4],row[j+2])+diff(row[j+4],row[j+3]);
        }
        if(lo>hi*2u){
            ++r.aligned;
            if(y<Height/4)++r.top;
            if(y>=Height-Height/4)++r.bottom;
        }
        if(!lo && !hi)++r.flat;
    }
    r.evidence=known && r.first && (pitch==Payload || pitch==Stride) &&
        !r.flat && r.aligned*100u>=Height*99u && r.top*100u>=Height/4*99u && r.bottom*100u>=Height/4*99u;
    return r.evidence;
}
}
}
