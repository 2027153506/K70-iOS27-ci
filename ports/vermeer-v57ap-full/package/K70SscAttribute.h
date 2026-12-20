// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bounded subset of SscAttrResponse (ssc-common.proto). Never trust a
// registry alias to stand in for a matching physical sensor.
#pragma once
#include "K70SscWire.h"
namespace K70Ssc {
inline bool isText(const uint8_t *p,unsigned size,const char *match,bool exact) {
    if(!p || !size || !match || !*match)return false;
    if(!p[size-1])--size;
    unsigned n=(unsigned)strlen(match);
    if(size<n || size>128 || (exact && n!=size))return false;
    for(unsigned j=0;j<size;++j)if(p[j]<32 || p[j]>126)return false;
    for(unsigned k=0;k+n<=size;++k) {
        unsigned i=0;
        for(;i<n;++i) {
            char c=(char)p[k+i];
            if(c>='A' && c<='Z')c+=32;
            if(c!=match[i])break;
        }
        if(i==n)return true;
    }
    return false;
}
struct Attributes {
    uint32_t mask,rateBits,secondBits;
    int32_t rateMilli,axes[9],secondMilli;
    unsigned axisCount,stream;
    bool known,type,available,physical;
    // Attributes we do not interpret are skipped as whole bounded messages.
    bool property(unsigned id,Reader array,unsigned slot,const char *name) {
        if(id!=0 && id!=2 && id!=3 && id!=6 && id!=16 && id!=20 && id!=21)return true;
        if(mask&(1u<<id))return false;
        unsigned t,n,k=0;uint64_t v;const uint8_t *p;
        while(array.next(t,v,p,n)) {
            if(t!=10 || !n || ++k>64)return false;
            Reader one={p,n};
            if(!one.next(t,v,p,n) || one.bad || one.n)return false;
            if(id==0 || id==2) {
                if(t!=18 || k!=1)return false;
                if(id==2)type=isText(p,n,name,true);
                else known=isText(p,n,slot<2?"lsm6dsv":slot<4?"tcs3720":"qmc630",false);
            } else if(id==3 || id==21) {
                if(t!=40 || v>1 || k!=1)return false;
                if(id==3)available=v!=0;else physical=v!=0;
            } else if(id==16) {
                if(t!=33 || v>2 || k!=1)return false;
                stream=(unsigned)v;
            } else {
                int32_t m=0;if(t!=29 || !milli((uint32_t)v,m))return false;
                if(id==6 && m>0 && m<=52000) {
                    // Prefer 10 Hz. Otherwise choose nearest positive advertised rate.
                    int dist=m>=10000?m-10000:10000-m;
                    int prev=rateMilli>=10000?rateMilli-10000:10000-rateMilli;
                    if(!rateMilli || dist<prev){
                        if(rateMilli){secondMilli=rateMilli;secondBits=rateBits;}
                        rateMilli=m;rateBits=(uint32_t)v;
                    }else if(m!=rateMilli && (!secondMilli || dist<(secondMilli>=10000?secondMilli-10000:10000-secondMilli))){
                        secondMilli=m;secondBits=(uint32_t)v;
                    }
                }
                if(id==20 && axisCount<9)axes[axisCount++]=m;
            }
        }
        if(array.bad)return false;
        if(k)mask|=1u<<id;
        return true;
    }
    bool parse(Reader r,unsigned slot,const char *name) {
        if(slot>=5 || !name || !r.n)return false;
        Attributes next={};
        unsigned tag,n,items=0;uint64_t v;const uint8_t *p;
        while(r.next(tag,v,p,n)) {
            if(tag!=10 || !n || ++items>128)return false;
            Reader attr={p,n},arr={nullptr,0};bool found=false;unsigned id=0;
            while(attr.next(tag,v,p,n)) {
                if(tag==8 && v<=0xffffffffu && !found){id=(unsigned)v;found=true;}
                else if(tag==18 && !arr.p && n)arr={p,n};
                else return false;
            }
            if(attr.bad || !found || !arr.p || !next.property(id,arr,slot,name))return false;
        }
        if(r.bad || !items || !next.mask)return false;
        *this=next;return true;
    }
    bool usable()const {
        return (mask&(1u<<16)) && known && type && available && physical &&
            ((stream==0 && rateMilli>0 && rateBits) || stream==1);
    }
};
struct PhysicalConfig {
    int32_t rateMilli;
    bool parse(Reader r,bool continuous) {
        unsigned t,n;uint64_t v;const uint8_t *p;
        int32_t rate=0;
        while(r.next(t,v,p,n)) {
            if((t>>3)==1 && (t!=13 || rate || !milli((uint32_t)v,rate) || rate<=0))return false;
        }
        if(r.bad || (continuous && !rate))return false;
        rateMilli=rate;return true;
    }
};
}
