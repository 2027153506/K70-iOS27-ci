// Auxiliary SSC channels. Never use an opaque light vector as lux, or
// the calibration service's events as physical measurements.
#pragma once
#include "K70SscAttribute.h"
namespace K70Ssc {
// Isolate one physical stream without redirecting another channel to it.
inline bool selected(unsigned slot,bool auxiliary,bool fieldOnly,bool logicalProximity=false) {
    if(slot>=9 || unsigned(auxiliary)+unsigned(fieldOnly)+unsigned(logicalProximity)>1)return false;
    if(slot==8)return logicalProximity;
    return fieldOnly?slot==4:(slot<6 || auxiliary);
}
// The QRTR callback only enqueues packets. Dispatch and commit run on the
// same worker. Preserve outstanding requests for other sensors and the last
// usable request for this sensor when transmission fails.
inline unsigned reserveTxn(uint16_t &cursor,const Pending (&map)[16],unsigned slot) {
    if(slot>=9)return 0;
    for(unsigned n=0;n<16 && cursor;++n){
        unsigned candidate=cursor++;
        const Pending &p=map[candidate%16];
        if(!p.txn || p.slot==slot)return candidate;
    }
    return 0;
}
inline bool commitTxn(Pending (&map)[16],unsigned txn,unsigned slot,Request op) {
    if(!txn || txn>65535 || slot>=9 || (map[txn%16].txn && map[txn%16].slot!=slot))return false;
    for(auto &v:map)if(v.txn && v.slot==slot)v.txn=0;
    map[txn%16]={txn,slot,op};return true;
}
// The OEM proximity algorithm is a logical on-change producer. Keep its
// timestamps and counters outside the five physical sample streams.
struct ProximityComparison {
    uint64_t last;
    unsigned observations,changes,invalid;
    int32_t state;
    bool accept(unsigned id,Reader payload,uint64_t tick,bool &transition) {
        transition=false;
        Sample logical={};
        if(!sample(3,id,tick,last,payload,logical) || logical.status!=3){
            ++invalid;return false;
        }
        transition=!observations || state!=logical.value[0];
        if(observations && transition)++changes;
        last=tick;state=logical.value[0];++observations;
        return true;
    }
};
inline unsigned fieldClass(unsigned id) {
    return id==768 ? 0 : id==1022 ? 1 : id==1025 ? 2 : 3;
}
inline bool requestCalEvents(const Attributes &a) {
    return a.type && a.available && !a.physical && (a.mask&(1u<<16)) && a.stream==1;
}
struct LightVector {
    unsigned dims,status;
    int32_t field0;
    bool decode(Reader r){
        unsigned key,n;uint64_t b;const uint8_t *v;
        LightVector ok={};
        while(r.next(key,b,v,n)){
            if(key==16 && !ok.status && b>0 && b<=3){ok.status=(unsigned)b;continue;}
            if((key!=10 && key!=13) || !n || n%4 || n>(16-ok.dims)*4)return false;
            for(unsigned j=0;j<n;j+=4){
                unsigned bits;memcpy(&bits,v+j,4);
                if(((bits>>23)&255)==255 || (!ok.dims && !milli(bits,ok.field0)))return false;
                ++ok.dims;
            }
        }
        if(r.bad || ok.dims!=16 || !ok.status)return false;
        *this=ok;return true;
    }
};
}
