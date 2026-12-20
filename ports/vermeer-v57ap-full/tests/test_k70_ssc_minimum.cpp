// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only request encoding, never a source of sensor samples.
#include "K70SscMinimum.h"
#include <cassert>
#include <cstdio>
using namespace K70Ssc;
int main(){
    for(unsigned rate=0;rate!=2;rate++)for(unsigned i=0;i<=18;i++){
        uint8_t bytes[12]={0x11,0x22,0x33},inner[5]={13};
        Attributes a{};a.mask=0x31004d;a.known=a.type=a.available=a.physical=true;
        a.rateBits=rate?0x41a00000:0x41200000;a.rateMilli=rate?20000:10000;
        memcpy(inner+1,&a.rateBits,4);
        unsigned slot=4,op=2,msg=513,n=5,pos=3,cap=9;
        switch(i){
        case 1:a.mask^=1u<<21;break;case 2:a.known=false;break;
        case 3:a.physical=false;break;case 4:a.available=false;break;
        case 5:a.type=false;break;case 6:a.stream=1;break;
        case 7:slot=0;break;case 8:op=3;break;case 9:msg=514;break;
        case 10:inner[0]=8;break;case 11:n=6;break;case 12:cap=8;break;
        case 13:pos=~0u;break;case 14:a.rateBits=0;break;
        case 15:inner[3]^=1;break;case 16:a.rateMilli=19000;break;
        case 17:a.mask^=1u<<16;break;case 18:slot=2;break;
        }
        const unsigned old=pos;
        bool good=minimumRequest(bytes,cap,pos,a,slot,Request(op),msg,inner,n);
        assert(good==!i && pos==old+6*good);
        const uint8_t expected[12]={0x11,0x22,0x33,0x2a,4,8,1,16,1};
        assert(!memcmp(bytes,expected,good?12:3));
        if(!good)for(unsigned j=3;j<12;j++)assert(!bytes[j]);
    }
    puts("HOST ONLY: verified field 5, two supported rates, 36 refusals without changing any buffer");
}
