// SPDX-License-Identifier: BSD-2-Clause-Patent
// K70 libsnsapi sns_std_request field 1 is a length-delimited
// sns_std_request_batch_spec. batch_period is required uint32 in us.
// Keep a zero-latency physical subscription separate from the default
// missing batch spec. Do not send a calibration command or change bias.
#pragma once
#include "K70SscWire.h"
namespace K70Ssc {
// Flush the already subscribed physical stream once per binding. The ACK
// and the empty event can arrive in either order. Neither is a sample.
constexpr unsigned FlushRequest=2,FlushEvent=129;
// sns_std_error_event field 1 is an enum, not a physical vector.
// Reject duplicates, unknown codes and any trailing fields.
inline int errorCode(Reader r){
    if(!r.p || !r.n)return -1;
    unsigned key,n;uint64_t code;const uint8_t *p;
    if(!r.next(key,code,p,n) || key!=8 || code>=8 || r.bad || r.n)return -1;
    return int(code);
}
struct DispatchReceipt {
    unsigned requested,generation,rateTxn,flushTxn;
    uint64_t ticks;
    bool ack,failed;
    bool begin(unsigned epoch,unsigned subscription,unsigned serial) {
        if(requested || !epoch || !subscription || !serial || serial>65535 || serial==subscription)return false;
        requested=1;generation=epoch;rateTxn=subscription;flushTxn=serial;
        return true;
    }
    bool response(unsigned epoch,unsigned subscription,unsigned serial,bool ok) {
        if(!requested || ack || failed || epoch!=generation || subscription!=rateTxn || serial!=flushTxn)return false;
        failed=!ok;ack=ok;return ok;
    }
    bool event(unsigned epoch,unsigned subscription,unsigned id,uint64_t stamp,unsigned bytes) {
        if(id!=FlushEvent || bytes || !requested || failed || generation!=epoch || subscription!=rateTxn ||
           ticks || !stamp)return false;
        ticks=stamp;return true;
    }
    bool complete()const{return requested && ticks && ack && !failed;}
};
// A present empty field 3 is legal for a flush notification only.
// Missing, duplicate or zero-width measurement fields are malformed.
struct EventHeader {
    unsigned id,size;
    uint64_t ticks;
    const uint8_t *payload;
    bool parse(Reader r,bool allowFlush){
        unsigned tag,n,mask=0;uint64_t v;const uint8_t *part;
        *this={};
        if(!r.p || !r.n)return false;
        while(r.next(tag,v,part,n)){
            if(tag==13 && !(mask&1)){id=unsigned(v);mask|=1;}
            else if(tag==17 && !(mask&2)){ticks=v;mask|=2;}
            else if(tag==26 && !(mask&4)){payload=part;size=n;mask|=4;}
            else return false;
        }
        if(r.bad || mask!=7 || !id || !ticks)return false;
        return id==FlushEvent ? allowFlush && !size : size && payload;
    }
};
inline unsigned batchPrefix(unsigned profile,unsigned slot,Request op,uint32_t msg,
                            uint8_t *out,unsigned capacity){
    if(profile==0 || slot!=4 || op!=Request::Rate)return 0;
    if(!out || profile!=1 || capacity<4 || msg!=513)return ~0u;
    out[0]=10;out[1]=2;out[2]=8;out[3]=0;
    return 4;
}
}
