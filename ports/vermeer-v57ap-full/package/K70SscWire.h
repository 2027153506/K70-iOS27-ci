// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
#include <string.h>
namespace K70Ssc {
struct Reader {
    const uint8_t *p;
    unsigned n;
    bool bad=false;
    bool var(uint64_t &v) {
        v=0;
        for(unsigned shift=0;shift<64;shift+=7) {
            if (!n || (shift==63 && *p>1)) return false;
            unsigned b=*p++;--n;v|=uint64_t(b&127)<<shift;
            if (!(b&128)) return true;
        }
        return false;
    }
    bool next(unsigned &tag,uint64_t &v, const uint8_t *&data,unsigned &size) {
        if(!n) return false;
        bad=true;uint64_t key;
        if(!var(key) || key<8 || key>0xffffffff) return false;
        tag=(unsigned)key;size=0;data=nullptr;v=0;
        switch(tag&7) {
        case 0: if(!var(v)) return false; break;
        case 1: size=8;break;
        case 5: size=4;break;
        case 2: if(!var(v)||v>n)return false;size=(unsigned)v;break;
        default:return false;
        }
        if(size>n)return false;
        if(size) {
            data=p;if((tag&7)!=2) memcpy(&v,p,size);
            p+=size;n-=size;
        }
        bad=false;return true;
    }
};
inline bool uid(Reader r,uint64_t &lo,uint64_t &hi) {
    unsigned tag,n,mask=0;uint64_t v;const uint8_t *p;
    while(r.next(tag,v,p,n)) {
        if(tag==9 && !(mask&1)) {lo=v;mask|=1;}
        else if(tag==17 && !(mask&2)) {hi=v;mask|=2;}
        else return false;
    }
    return !r.bad && mask==3 && (lo || hi);
}
inline bool milli(uint32_t bits,int32_t &out) {
    int e=int((bits>>23)&255)-127;
    if (e>21) return false;
    uint64_t val=e < -20?0:((0x800000ULL|(bits&0x7fffff))*1000ULL)>>(23-e);
    if(val>0x7fffffff)return false;
    out=(bits>>31)?-int32_t(val):int32_t(val);return true;
}
// Classify the bounded secondary vector but never reinterpret it as a
// Boolean, a distance or extra physical samples.
inline bool auxiliaryProx(Reader r,uint64_t time,uint64_t last){
    if(time<=last)return false;
    const uint8_t *p;uint64_t v;unsigned t,n;
    if(!r.next(t,v,p,n) || t!=10 || n!=32)return false;
    for(unsigned i=0;i<n;i+=4){
        uint32_t b;memcpy(&b,p+i,4);if(((b>>23)&255)==255)return false;
    }
    return r.next(t,v,p,n) && t==16 && v>=1 && v<=3 && !r.bad && !r.n;
}
struct Sample {int32_t value[3];unsigned count,adc,status;};
inline bool sample(unsigned i,uint32_t id,uint64_t ticks,uint64_t last,Reader r,Sample &s) {
    if(i>=5 || id!=(i==3?769u:1025u) || !ticks || ticks<=last)return false;
    s={};unsigned tag,n;uint64_t v;const uint8_t *p;bool accuracy=false,adc=false;
    unsigned fields=0;
    while(r.next(tag,v,p,n)) {
        if(i==3) {
            // vermeer libsnsapi.so, sns_proximity_event: enum, uint32, enum.
            if(tag==8 && !s.count && v<=1){s.value[0]=int32_t(v);s.count=1;}
            else if(tag==16 && !adc && v<=0xffffffffu){adc=true;s.adc=(unsigned)v;}
            else if(tag==24 && !accuracy && v>=1 && v<=3){accuracy=true;s.status=(unsigned)v;}
            else return false;
        } else if(tag==16) {
            if(accuracy || !v || v>3)return false;
            accuracy=true;
        } else if(tag==13 || tag==10) {
            unsigned limit=i==2?16:3;
            if(!n || n%4 || fields>limit || n>4*(limit-fields))return false;
            for(unsigned j=0;j<n;j+=4,++fields) {
                uint32_t bits;memcpy(&bits,p+j,4);
                if(((bits>>23)&255)==255)return false;
                // Primary ambient_light events carry an Android float[16].
                // The first entry is lux. Auxiliary entries are never axes or lux.
                if(i==2 && fields>0)continue;
                if(s.count>=3 || !milli(bits,s.value[s.count++]))return false;
            }
        } else return false;
    }
    if(r.bad || !accuracy)return false;
    if(i==3)return adc && s.count==1;
    if(i==2)return (fields==1 || fields==16) && s.count==1 && s.value[0]>=0;
    return fields==3 && s.count==3;
}
enum class Request : unsigned { Lookup=0, Attributes=1, Rate=2, Flush=3 };
struct Pending {unsigned txn,slot;Request op;};
struct QmiResult {uint64_t client;uint32_t result,code,mask,layout;};
inline bool response(const uint8_t *p,unsigned length,QmiResult &r) {
    r={};unsigned &mask=r.mask;
    if(!p)return false;
    while(length) {
        if(length<3)return false;
        unsigned tag=p[0],n=unsigned(p[1])|(unsigned(p[2])<<8);p+=3;length-=3;
        r.layout=(r.layout<<10)|((tag&31)<<5)|(n&31);
        if(n>length)return false;
        if(tag==2 && n==4 && !(mask&1)){memcpy(&r.result,p,4);mask|=1;}
        else if(tag==0x10 && n==8 && !(mask&2)){memcpy(&r.client,p,8);mask|=2;}
        else if(tag==0x11 && n==4 && !(mask&4)){memcpy(&r.code,p,4);mask|=4;}
        else return false;
        p+=n;length-=n;
    }
    // An explicitly present zero is an opaque client ID, never a wildcard.
    return mask==7 && !r.result && !r.code;
}
}
