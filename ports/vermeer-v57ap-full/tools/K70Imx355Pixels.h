// SPDX-License-Identifier: BSD-2-Clause-Patent
// Single synchronous copy from an acquired slot. No simulator, generated
// frames, fallback image or disk output. Only visible rows are decoded.
#pragma once
#include "K70Imx355Rdi.h"
namespace K70Imx {
enum class PixelError : int { Success, NotReady, Format, Sequence, Shape, Flat, Recycled, Output };
struct Calibration {
    // Native-site order R, Gr, Gb, B. Black/white levels are in RAW10 codes.
    uint16_t black[4],white[4],gainQ12[4];
    uint8_t turn; // clockwise quarter turns to the negotiated display orientation
    bool mirror,measured;
    bool valid() const {
        if(!measured || turn>3)return false;
        for(unsigned c=0;c<4;++c)if(black[c]>=white[c] || white[c]>1023 ||
            !gainQ12[c] || gainQ12[c]>32768)return false;
        return true;
    }
    unsigned width() const {return turn&1?Height:Width;}
    unsigned height() const {return turn&1?Width:Height;}
    void map(unsigned x,unsigned y,unsigned &u,unsigned &v) const {
        switch(turn) {
            case 1:u=Height-1-y;v=x;break;
            case 2:u=Width-1-x;v=Height-1-y;break;
            case 3:u=y;v=Width-1-x;break;
            default:u=x;v=y;break;
        }
        if(mirror)u=width()-1-u;
    }
    uint16_t linear(unsigned site,uint16_t p) const {
        const unsigned lo=black[site],hi=white[site];
        if(p<=lo)return 0;
        const unsigned clipped=p>=hi?hi:p;
        unsigned scaled=((clipped-lo)*unsigned(gainQ12[site])+(hi-lo)/2)/(hi-lo);
        return uint16_t(scaled>4095?4095:scaled);
    }
};
struct RawView {
    const uint8_t *data;
    size_t length,stride;
    Completed event;
    // Must pin this particular completed buffer against re-queueing for the
    // entire read. A submitted or recycled slot cannot be used for preview.
    void *context;
    bool (*pinned)(void*,const Completed*);
    bool held() const {return context && pinned && pinned(context,&event);}
};
struct Target {uint8_t *data;size_t length,stride;unsigned width,height;};
struct FrameStats {
    uint16_t low[4],high[4];
    uint64_t sum[4];
    unsigned clipped[4],black[4];
    bool variation() const {
        for(unsigned c=0;c<4;c++)if(high[c]>low[c])return true;
        return false;
    }
};
struct Scratch {uint16_t rows[3][Width];};
inline unsigned site(unsigned x,unsigned y,unsigned orientation) {
    // Even origin, unbinned. 0x0101 H/V bits change both Bayer parities.
    return ((x&1)|((y&1)<<1))^orientation;
}
inline uint8_t byteFromLinear(unsigned x) {return uint8_t((x*255u+2047)/4095);}
inline bool geometry(const Target &out,const Calibration &cal) {
    return out.data && out.width==cal.width() && out.height==cal.height() &&
        out.stride>=size_t(out.width)*4 && out.stride<=out.length/out.height;
}
inline bool separate(const void *a,size_t n,const void *b,size_t m) {
    uintptr_t x=reinterpret_cast<uintptr_t>(a),y=reinterpret_cast<uintptr_t>(b);
    return x && y && n && m && x<=UINTPTR_MAX-n && y<=UINTPTR_MAX-m &&
           (x+n<=y || y+m<=x);
}
inline PixelError convert(const RawView &in,const Calibration &cal,const Target &out,
                          Scratch &buf,FrameStats &stats) {
    if(!in.data || !ordered(in.event) || !in.held())return PixelError::NotReady;
    if(!cal.valid())return PixelError::Format;
    if(in.length!=Bytes || in.stride!=Stride || !geometry(out,cal) ||
       !separate(in.data,in.length,out.data,out.length) ||
       !separate(in.data,in.length,&buf,sizeof buf) ||
       !separate(out.data,out.length,&buf,sizeof buf))return PixelError::Shape;
    FrameStats local={};
    for(unsigned s=0;s<4;s++)local.low[s]=1023;
    auto loadLine=[&](unsigned y){
        uint16_t *dest=buf.rows[y%3];
        if(!unpack(in.data+size_t(y)*Stride,Payload,dest,Width))return false;
        for(unsigned x=0;x<Width;++x) {
            const unsigned c=site(x,y,in.event.orientation);
            const uint16_t p=dest[x];
            if(p<local.low[c])local.low[c]=p;
            if(p>local.high[c])local.high[c]=p;
            local.sum[c]+=p;
            local.clipped[c]+=p>=cal.white[c];
            local.black[c]+=p<=cal.black[c];
            dest[x]=cal.linear(c,p);
        }
        return true;
    };
    if(!loadLine(0))return PixelError::Shape;
    for(unsigned y=0;y<Height;y++) {
        if((y&31)==0 && !in.held())return PixelError::Recycled;
        if(y+1<Height && !loadLine(y+1))return PixelError::Shape;
        // Reflect at borders to preserve the alternation of colour sites.
        const uint16_t *p=buf.rows[y%3],*a=buf.rows[(y?y-1:1)%3];
        const uint16_t *b=buf.rows[(y+1<Height?y+1:y-1)%3];
        for(unsigned x=0;x<Width;x++) {
            unsigned l=x?x-1:1,r=x+1<Width?x+1:x-1;
            unsigned ch[3]={};
            const unsigned c=site(x,y,in.event.orientation);
            if(!c || c==3) {
                ch[c?2:0]=p[x];
                ch[1]=(p[l]+p[r]+a[x]+b[x]+2)>>2;
                ch[c?0:2]=(a[l]+a[r]+b[l]+b[r]+2)>>2;
            } else {
                ch[1]=p[x];
                ch[c==1?0:2]=(p[l]+p[r]+1)>>1;
                ch[c==1?2:0]=(a[x]+b[x]+1)>>1;
            }
            unsigned u,v;cal.map(x,y,u,v);
            auto *pixel=out.data+size_t(v)*out.stride+size_t(u)*4;
            pixel[0]=byteFromLinear(ch[2]);pixel[1]=byteFromLinear(ch[1]);
            pixel[2]=byteFromLinear(ch[0]);pixel[3]=255;
        }
    }
    if(!in.held())return PixelError::Recycled;
    if(!local.variation())return PixelError::Flat;
    stats=local;
    return PixelError::Success;
}
}
