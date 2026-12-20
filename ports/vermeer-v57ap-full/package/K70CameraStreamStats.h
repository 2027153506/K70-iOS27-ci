// SPDX-License-Identifier: BSD-2-Clause-Patent
// Scalar proof only. No byte sample, row, thumbnail or pointer leaves RAM.
// VFE780 payload-only mode may send consecutive packets without line
// padding. Measure both layouts before interpreting RAW10 brightness.
#pragma once
#include "K70Imx355Spec.h"
#include "K70CameraLayout.h"
namespace K70Slot2 {
namespace StreamStats {
struct Frame {
    unsigned stride,rows,nonempty,partial,tail,bands,variation,mean,checksum;
    bool plausible()const{
        return rows==K70Imx::Height && nonempty==rows && !partial && !tail &&
            (stride==K70Imx::Stride || stride==K70Imx::Payload) && variation && bands>1;
    }
};
inline bool scan(const uint8_t *p,size_t capacity,Frame &s,const Layout::Note *measured=nullptr){
    using namespace K70Imx;
    if(!p || capacity!=Bytes || s.rows || s.stride)return false;
    constexpr unsigned tight=Height*Payload;
    unsigned pad=0;
    for(unsigned y=0;y<Height;y++)for(unsigned i=Payload;i<Stride;i++)
        pad|=p[y*Stride+i];
    unsigned beyond=0;
    for(unsigned n=tight;n<Bytes;n++)beyond|=p[n];
    // Empty or partial payloads are inconclusive. Record byte counts
    // without trying to turn them into usable or deliverable frames.
    const bool anchored=measured && measured->evidence && measured->first &&
        measured->single==1 && (measured->period==Stride || measured->period==Payload);
    if(pad && beyond && !(anchored && measured->period==Stride)){s.tail=1;return false;}
    const unsigned pitch=anchored?measured->period:(pad?Payload:Stride);
    uint64_t sum=0;
    unsigned first=0,total=0,hash=2166136261u,levels=0;
    for(unsigned y=0;y<Height;y++){
        const auto line=p+y*pitch;
        unsigned present=0,front=0,end=0;
        for(unsigned n=0;n<Payload;n+=5){
            const unsigned lo=line[n+4];
            for(unsigned k=0;k<4;k++){
                const unsigned v=(unsigned(line[n+k])<<2)|((lo>>(2*k))&3u);
                if(!total)first=v;
                else if(first!=v)++s.variation;
                sum+=v;levels|=1u<<(v>>5);present|=v;
                if(n<80)front|=v;
                if(n>=Payload-80)end|=v;
                hash=(hash^v)*16777619u;
                ++total;
            }
        }
        ++s.rows;
        if(present)++s.nonempty;
        if(!front || !end)++s.partial;
    }
    s.bands=__builtin_popcount(levels);
    s.checksum=hash;s.mean=unsigned((sum+total/2)/total);
    if(anchored || (pad!=0)!=(beyond!=0))s.stride=pitch;
    return s.plausible() && total==Width*Height;
}
}
}
