// SPDX-License-Identifier: MIT
#include "K70GoodixDigest.h"
#include <cassert>
#include <cstdio>
int main(int argc,char **){
    using namespace K70Goodix;
    Digest d{};
    const uint8_t v[]={'a','b','c'};
    const uint8_t want[]={0xba,0x78,0x16,0xbf,0x8f,0x01,0xcf,0xea,0x41,0x41,0x40,0xde,0x5d,0xae,0x22,0x23,
                          0xb0,0x03,0x61,0xa3,0x96,0x17,0x7a,0x9c,0xb4,0x10,0xff,0x61,0xf2,0x00,0x15,0xad};
    uint8_t actual[32];
    assert(!d.add(v,3,3,false,actual) && !d.add(v,3,4,false,actual) && !d.add(v,3,3,true,nullptr));
    assert(d.add(v,3,3,true,actual) && !memcmp(actual,want,32));
    assert(!d.add(v,3,3,true,actual));
    if(argc==1)return 0;
    uint8_t buf[128*1024];
    for(auto &part:parts){
        Digest dig{};
        while(dig.pos<part.bytes){
            size_t n=part.bytes-dig.pos;
            if(n>sizeof buf)n=sizeof buf;
            assert(fread(buf,1,n,stdin)==n);
            assert(dig.add(buf,n,part.bytes,dig.pos+n==part.bytes,actual));
        }
        if(memcmp(actual,part.hash,32))return 2;
    }
    assert(fgetc(stdin)==EOF);
    puts("PASS signed OTA segments 9/9 plus MDT");
}
