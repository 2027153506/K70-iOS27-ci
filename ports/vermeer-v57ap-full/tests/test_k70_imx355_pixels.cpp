// Only arithmetic and absent / invalid input. No images, no device I/O.
#include "K70Imx355Surface.h"
#include <cassert>
#include <cstdio>
using namespace K70Imx;
int main(){
    SurfaceSession q;
    Calibration c={};
    assert(!c.valid() && !q.open(1,1,c));
    Scratch buf={};
    FrameStats stats={};
    CVPixelBufferRef out=nullptr;CMTime when=kCMTimeZero;
    RawView none={};
    assert(q.copy(none,nullptr,buf,out,when,stats)==PixelError::NotReady);
    assert(!out && !CMTIME_IS_VALID(when));
    assert(convert(none,c,{},buf,stats)==PixelError::NotReady);
    for(unsigned bit=0;bit<4;bit++){
        assert(site(0,0,bit)==bit && site(1,0,bit)==(1^bit));
        assert(site(0,1,bit)==(2^bit) && site(1,1,bit)==(3^bit));
    }
    for(unsigned i=0;i<4;i++){c.black[i]=64;c.white[i]=1023;c.gainQ12[i]=4096;}
    assert(!c.valid()); c.measured=true;
    assert(c.valid() && !q.open(0,1,c) && !q.open(1,0,c));
    assert(q.open(1,1,c) && !q.open(2,1,c));q.stop();
    assert(!q.open(1,1,c) && q.open(2,1,c));
    for(unsigned t=0;t<4;t++)for(unsigned mir=0;mir<2;mir++){
        c.turn=t;c.mirror=mir;
        unsigned seen=0;
        for(unsigned i=0;i<4;i++){
            unsigned x=i&1?Width-1:0,y=i&2?Height-1:0,u,v;
            c.map(x,y,u,v);
            assert((u==0 || u==c.width()-1) && (v==0 || v==c.height()-1));
            seen|=1u<<((!!v)*2+(!!u));
        }
        assert(seen==15);
        unsigned u,v;c.map(0,0,u,v);
        assert(u==(((t==1 || t==2)!=bool(mir))?c.width()-1:0));
        assert(v==(t>=2?c.height()-1:0));
    }
    c.turn=4;assert(!c.valid());c.turn=0;
    for(unsigned i=0;i<4;i++){
        unsigned last=0;
        for(unsigned n=0;n<1024;n++){
            unsigned v=byteFromLinear(c.linear(i,n));
            assert(v>=last && v<=255 && (n>64 || v==0));last=v;
        }
        assert(last==255);c.gainQ12[i]=0;assert(!c.valid());c.gainQ12[i]=4096;
    }
    assert(!stats.variation() && !geometry({},c));
    assert(!separate(&stats,sizeof stats,&stats.low[1],2));
    std::puts("Host only: no source -> no output, calibration bounds, 4096 site codes, 4 Bayer parities and 8 coordinate transforms. No frame supplied or generated.");
}
