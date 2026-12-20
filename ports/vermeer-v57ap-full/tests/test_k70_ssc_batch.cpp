// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cstdint>
#include <cstring>
#include <cassert>
#include <cstdio>
#include "K70SscBatch.h"
using namespace K70Ssc;
int main(){
    for(unsigned p=0;p<=2;p++)for(unsigned slot=0;slot<9;slot++)
    for(unsigned o=0;o<3;o++)for(unsigned id=512;id<=514;id++)for(unsigned cap=0;cap<=5;cap++){
        uint8_t out[7];memset(out,0xcc,sizeof(out));
        unsigned n=batchPrefix(p,slot,Request(o),id,out+1,cap);
        if(!p || slot!=4 || o!=2)assert(!n);
        else if(p!=1 || cap<4 || id!=513)assert(n==~0u);
        else{
            assert(n==4);
            Reader envelope={out+1,n};unsigned tag,size;const uint8_t *data;uint64_t v;
            assert(envelope.next(tag,v,data,size) && tag==10 && size==2 && !envelope.n);
            Reader period={data,size};
            assert(period.next(tag,v,data,size) && tag==8 && v==0 && !period.n);
        }
        for(unsigned k=0;k<7;k++)if(n!=4 || k==0 || k>4)assert(out[k]==0xcc);
    }
    assert(batchPrefix(1,4,Request::Rate,513,nullptr,4)==~0u);
    puts("HOST: 1458 SSC cases, scoped zero-latency request and 1 null destination");
}
