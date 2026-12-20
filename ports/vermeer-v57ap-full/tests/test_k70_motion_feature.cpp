// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only descriptor checks against acknowledged SSC rates. No events.
#include "K70MotionFeature.h"
#include <cinttypes>
#include <cstdio>
#include <cassert>
#include <initializer_list>
using namespace K70Motion;
int main(){
    unsigned mask=0,rows=0,slot=0; int32_t rate=0;
    Period p={};FeatureDescriptor f={};
    for(unsigned i=0;i<16;i++){
        bool supported=i==0 || i==1 || i==5;
        assert(!f.build(i,!supported));
        if(i>5){assert(!f.build(i,false));continue;}
        Descriptor base={};assert(base.build(i) && f.build(i,supported));
        assert(!memcmp(f.data,base.data,base.n-1));
        if(!supported){assert(base.n==f.n && f.data[base.n-1]==0xc0);continue;}
        unsigned inputs=0,features=0,usage=0,count=0,bits=0,exponent=0,unit=0;
        for(unsigned j=0;j<f.n;){
            uint8_t prefix=f.data[j++];unsigned n=prefix&3;if(n==3)n=4;
            assert(j+n<=f.n && prefix!=0xfe);
            unsigned v=0;for(unsigned k=0;k<n;k++)v|=unsigned(f.data[j++])<<(8*k);
            switch(prefix&0xfc){
            case 0x08: usage=v;break;
            case 0x94: count=v;break;
            case 0x74: bits=v;break;
            case 0x54: exponent=v;break;
            case 0x64: unit=v;break;
            case 0x80: assert(bits==32 && count==3 && v==2 && unit==0);inputs++;break;
            case 0xb0: assert(bits==32 && count==1 && v==2 && usage==0x30e &&
                              exponent==10 && unit==0x1001);features++;break;
            case 0x84: case 0x90: assert(false);break;
            }
        }
        assert(f.data[f.n-1]==0xc0 && inputs==1 && features==1);
    }
    assert(!p.publish(0,0,1) && !p.publish(0,1,0) && !p.publish(0,1,1000000001));
    while(std::scanf("%u %" SCNd32,&slot,&rate)==2){
        ++rows;assert(slot<5);mask|=1u<<slot;
        auto usec=configuredInterval(slot,rate);
        if(slot>=2){assert(!p.publish(slot,3,33333) && !p.current(slot,3,0,4));continue;}
        for(unsigned k:{slot,slot==0?5u:slot}){
            assert(usec && p.publish(k,3,usec) && p.current(k,3,0,4)==usec);
            for(unsigned i=1;i<=255;i++)assert(!p.current(k,3,i,4));
            for(uint64_t n=0;n<65;n++)if(n!=4)assert(!p.current(k,3,0,n));
            assert(!p.current(k,0,0,4) && !p.current(k,2,0,4) && !p.current(k,4,0,4));
            p.revoke();assert(!p.current(k,3,0,4));
        }
    }
    assert(std::feof(stdin) && mask==31 && rows>=5);
    std::printf("HOST ONLY: %u recorded config rows checked, report size and epoch validated\n",rows);
}
