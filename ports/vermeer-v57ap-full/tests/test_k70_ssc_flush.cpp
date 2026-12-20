// SPDX-License-Identifier: BSD-2-Clause-Patent
// Transport-only fixtures. No physical measurements are synthesized.
#include "K70SscBatch.h"
#include <cassert>
#include <cstdio>
using namespace K70Ssc;
int main(){
    for(unsigned i=0;i<256;i++){
        uint8_t diagnostic[4]={8,uint8_t(i),8,1};
        assert(errorCode({diagnostic,2})==(i<8?int(i):-1));
        assert(errorCode({diagnostic,4})<0 && errorCode({diagnostic,1})<0);
        diagnostic[0]=16;assert(errorCode({diagnostic,2})<0);
    }
    assert(errorCode({nullptr,2})<0);
    puts("HOST ONLY: eight known SEE error codes, reject other keys, truncations and duplicate fields");
    uint8_t e[19]={13,129,0,0,0,17,31,0,0,0,0,0,0,0,26,0,26,0,0};
    EventHeader r={};
    for(unsigned n=0;n<=19;n++) {
        assert(!r.parse({e,n},false));
        assert(r.parse({e,n},true)==(n==16));
    }
    assert(r.parse({e,16},true) && r.id==129 && r.ticks==31 && !r.size && !r.payload);
    e[15]=1;assert(!r.parse({e,17},true));e[15]=0;
    e[1]=1;e[2]=4;assert(!r.parse({e,16},true));
    e[1]=128;e[2]=0;e[15]=1;
    assert(r.parse({e,17},true) && r.parse({e,17},false) && r.payload==&e[16] && r.id==128);
    e[6]=0;assert(!r.parse({e,17},true));e[6]=31;
    uint8_t missing[16]={13,129,0,0,0,17,31,0,0,0,0,0,0,0};
    assert(!r.parse({missing,14},true));
    for(unsigned order=0;order<2;order++){
        DispatchReceipt receipt={};
        assert(!receipt.begin(0,16,17) && !receipt.begin(3,0,17) && !receipt.begin(3,16,16));
        assert(!receipt.event(3,16,129,31,0) && receipt.begin(3,16,17));
        assert(!receipt.response(4,16,17,true) && !receipt.response(3,17,17,true));
        assert(!receipt.response(3,16,18,true) && !receipt.event(3,17,129,31,0));
        assert(!receipt.event(4,16,129,31,0) && !receipt.event(3,16,129,0,0));
        assert(!receipt.event(3,16,129,31,1) && !receipt.event(3,16,1025,31,0));
        if(order)assert(receipt.event(3,16,129,31,0));
        assert(!receipt.complete() && receipt.response(3,16,17,true));
        if(!order)assert(!receipt.complete() && receipt.event(3,16,129,31,0));
        assert(receipt.complete() && !receipt.response(3,16,17,true) && !receipt.event(3,16,129,32,0));
        assert(!receipt.begin(3,16,18));
        receipt={};assert(receipt.begin(3,16,17) && !receipt.response(3,16,17,false));
        assert(receipt.failed && !receipt.event(3,16,129,31,0) && !receipt.complete());
    }
    puts("HOST ONLY: flush ACK, empty event, two orders, truncation, NACK, epoch and duplicate checks");
}
