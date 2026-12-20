// SPDX-License-Identifier: BSD-2-Clause-Patent
// APID metadata for the two camera clock supply PMICs selected by
// vermeer. Stage 1 reads only the arbiter and its configuration table.
// Stage 2 only checks the identity bytes on the four scoped pages
// via the observer interface previously used by K70WifiProbe.
#pragma once
#include <stdint.h>
namespace K70Slot2 {
namespace Supply {
constexpr unsigned First=4,Last=5,Words=8;
constexpr unsigned Pages[]={0x49b,0x4a1,0x4aa,0x5a7};
constexpr unsigned Slots[]={284,290,299,340};
constexpr unsigned Count=sizeof(Pages)/sizeof(Pages[0]);
struct Index {
    uint32_t present[2][Words],local[2][Words],duplicate[2][Words];
    unsigned count[2],multiple[2],owned[2],ambiguous[2];
    bool add(unsigned id,unsigned owner){
        if(id>=4096 || owner>7)return false;
        const unsigned sid=id>>8;
        if(sid<First || sid>Last)return true;
        unsigned i=sid-First,w=(id&255u)>>5,bit=1u<<(id&31);
        if(present[i][w]&bit){
            if(!(duplicate[i][w]&bit))++multiple[i];
            duplicate[i][w]|=bit;
        }else{present[i][w]|=bit;++count[i];}
        if(!owner){
            if(local[i][w]&bit)++ambiguous[i];
            else{local[i][w]|=bit;++owned[i];}
        }
        return true;
    }
    bool valid()const{
        return count[0] && count[1] && !ambiguous[0] && !ambiguous[1] &&
            (present[0][6]&0xau)==0xau; // independently observed L1 and L3
    }
    bool eligible()const{
        if(!valid())return false;
        for(auto page:Pages){
            const unsigned i=(page>>8)-First,w=(page&255)>>5,b=1u<<(page&31);
            if(!(present[i][w]&b) || ((duplicate[i][w]|local[i][w])&b))return false;
        }
        return true;
    }
    bool same(const Index &other)const{
        for(unsigned i=0;i<2;i++){
            if(count[i]!=other.count[i] || multiple[i]!=other.multiple[i] ||
               owned[i]!=other.owned[i] || ambiguous[i]!=other.ambiguous[i])return false;
            for(unsigned j=0;j<Words;j++)
                if(present[i][j]!=other.present[i][j] || local[i][j]!=other.local[i][j] ||
                   duplicate[i][j]!=other.duplicate[i][j])return false;
        }
        return true;
    }
};
struct Route {
    unsigned slot,owner,hits;
    void identify(unsigned i,unsigned id,unsigned idx,unsigned ee){
        if(i>=Count || id!=Pages[i])return;
        ++hits;slot=idx;owner=ee;
    }
    bool verified(unsigned n)const{return n==768 && hits==1 && slot<n && owner==4;}
};
struct Identity {
    Route target[Count];
    uint8_t type[2][Count],sub[2][Count];
    unsigned bytes,seen;
    template<class T> int inspect(T &io,const Index &map,unsigned n){
        if(n!=768 || !map.eligible() || bytes || seen)return -20;
        for(unsigned j=0;j<n;j++){
            unsigned v=io.page(j);
            for(unsigned i=0;i<Count;i++)if(v==Pages[i])target[i].identify(i,v,j,io.owner(j));
        }
        for(auto t:target)if(!t.verified(n))return -21;
        for(unsigned p=0;p<2;p++){
            if(p)io.pause();
            for(unsigned i=0;i<Count;i++){
                auto t=target[i];
                if(io.page(t.slot)!=Pages[i] || io.owner(t.slot)!=t.owner)return -22;
                if(io.fetch(t.slot,4,&type[p][i]))return -23;
                ++bytes;
                if(io.fetch(t.slot,5,&sub[p][i]))return -24;
                ++bytes;++seen;
                if(p && (type[0][i]!=type[1][i] || sub[0][i]!=sub[1][i]))return -25;
            }
        }
        for(auto v:type[0])if(v!=0x1c && v!=3)return -26;
        return 0;
    }
};
// An enable bit, a mode, and a voltage selector are not a voltage
// measurement or a per-client vote. Compare both complete reads.
constexpr unsigned Fields[]={8,0x46,0x40,0x41,0x45};
constexpr unsigned Width=sizeof(Fields)/sizeof(Fields[0]);
inline bool field(unsigned off){
    for(auto f:Fields)if(off==f)return true;
    return false;
}
struct Reading {
    uint8_t raw[Width];
    unsigned selector()const{return raw[2]+(unsigned(raw[3])<<8);}
    bool equal(const Reading &r)const{
        for(unsigned i=0;i<Width;i++)if(raw[i]!=r.raw[i])return false;
        return true;
    }
};
struct Monitor {
    Reading log[2][Count];
    unsigned reads,valid,diff;
    template<class T> int observe(T &io,const Identity &v){
        if(v.seen!=2*Count || v.bytes!=4*Count || reads || valid)return -30;
        for(unsigned i=0;i<Count;i++){
            if(!v.target[i].verified(768) || v.target[i].slot!=Slots[i])return -31;
            for(unsigned j=0;j<2;j++)
                if(v.type[j][i]!=0x1c || v.sub[j][i]!=0x11)return -32;
        }
        for(unsigned j=0;j<2;j++){
            if(j)io.pause();
            for(unsigned i=0;i<Count;i++){
                auto &w=log[j][i];
                for(unsigned k=0;k<Width;k++){
                    const unsigned slot=Slots[i];
                    if(io.page(slot)!=Pages[i] || io.owner(slot)!=4)return -33;
                    if(io.fetch(slot,Fields[k],&w.raw[k]))return -34;
                    ++reads;
                }
                ++valid;
                if(j && !log[0][i].equal(w))diff|=1u<<i;
            }
        }
        return 0;
    }
};
}
}
