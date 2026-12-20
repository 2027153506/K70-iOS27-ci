// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraWake.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
int main(){
    int32_t t[24]={6,0,0x24000106,2,0,2,0,0,0,0,0,0,0,0,7};
    VideoState v=VideoState::read(t);
    for(unsigned n=0;n<16;n++){
        assert(Wake::owner(v,n,0,0)==(n==7));
        assert(!Wake::owner(v,n,1,0) && !Wake::owner(v,n,0,1));
    }
    for(unsigned i=0;i<=14;i++){
        if(i==4 || i==8 || i==9)continue;
        t[i]^=i==3?2:1;
        assert(!Wake::owner(VideoState::read(t),7,0,0));
        t[i]^=i==3?2:1;
    }
    Supply::Monitor m={};m.reads=40;m.valid=8;
    constexpr unsigned codes[]={776,824,788,752};
    for(unsigned j=0;j<2;j++)for(unsigned i=0;i<4;i++){
        auto &v=m.log[j][i];v.raw[0]=(j==1 && i==2)?0x87:0x8f;
        v.raw[1]=128;v.raw[2]=codes[i]&255;v.raw[3]=codes[i]>>8;v.raw[4]=7;
    }
    assert(!Wake::control(m));
    for(unsigned j=0;j<2;j++)for(unsigned i=0;i<4;i++)for(unsigned k=0;k<5;k++)for(unsigned b=0;b<8;b++){
        auto copy=m;copy.log[j][i].raw[k]^=1u<<b;
        assert((!Wake::control(copy))==(k==0 && b==3));
    }
    for(unsigned i=0;i<40;i++){m.reads=i;assert(Wake::control(m)<0);}
    m.reads=40;
    for(unsigned i=0;i<8;i++){m.valid=i;assert(Wake::control(m)<0);}
    std::puts("HOST ONLY: reject incomplete Iris owner, suspend, read gaps and control changes, 320 single-bit checks");
}
