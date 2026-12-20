// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fake arbiter and identity reader for host tests. No PMIC transactions.
#include "K70CameraSupplies.h"
#include <cassert>
#include <cstdio>
using K70Slot2::Supply::Index;
namespace S=K70Slot2::Supply;
struct Reader {
    unsigned fault,bytes;
    unsigned page(unsigned j){
        if(j==140 && fault==1)return S::Pages[0];
        if(j==141 && fault==2)return 0;
        if(j==142 && bytes && fault==3)return 0;
        return j>=141 && j<145?S::Pages[j-141]:0;
    }
    unsigned owner(unsigned j){return fault==4 && j==144?3u:4u;}
    void pause(){assert(bytes==8);}
    int fetch(unsigned slot,unsigned off,uint8_t *value){
        assert(slot==141+bytes/2%4 && off==4+bytes%2);
        ++bytes;
        *value=off==4?0x1c:0x10;
        if(fault==5 && bytes==16)*value=1;
        if(fault==6 && off==4)*value=4;
        return bytes==fault-6;
    }
};
int main(){
    Index s={};assert(!s.valid());
    for(unsigned i=0;i<4096;i++)assert(s.add(i,4));
    assert(s.valid() && s.count[0]==256 && s.count[1]==256);
    for(unsigned i=0;i<2;i++)for(auto word:s.present[i])assert(word==~0u);
    auto v=s;
    assert(v.eligible());
    for(unsigned i=0;i<=22;i++){
        Reader io={i,0};S::Identity t={};
        int rc=t.inspect(io,v,768);
        if(i==3)assert(rc==-22 && t.bytes==2 && io.bytes==2);
        else if(i>0 && i<=4)assert(rc==-21 && !io.bytes);
        else if(i)assert(rc);
        else assert(!rc && t.bytes==16 && t.seen==8);
        if(i>6)assert(t.bytes==i-7);
    }
    for(auto p:S::Pages){
        auto x=v;assert(x.add(p,4) && !x.eligible());
        Reader io={};S::Identity t={};
        assert(t.inspect(io,x,768) && !io.bytes);
    }
    struct Probe {
        unsigned n=0,error=0,changed=0;
        unsigned page(unsigned j){
            for(unsigned i=0;i<4;i++)if(S::Slots[i]==j)return S::Pages[i];
            assert(false);return 0;
        }
        unsigned owner(unsigned){return error==41 && n==3?2:4;}
        void pause(){assert(n==20);}
        int fetch(unsigned slot,unsigned off,uint8_t *p){
            assert(slot==S::Slots[n/5%4] && off==S::Fields[n%5] && S::field(off));
            *p=uint8_t(off+(changed && n==35));
            return ++n==error;
        }
    };
    S::Identity id={};id.seen=8;id.bytes=16;
    for(unsigned i=0;i<4;i++){
        id.target[i]={S::Slots[i],4,1};
        for(unsigned j=0;j<2;j++){id.type[j][i]=0x1c;id.sub[j][i]=0x11;}
    }
    for(unsigned e=0;e<=48;e++){
        auto old=id;Probe bus={};S::Monitor m={};
        bus.error=e;bus.changed=e==42;
        if(e==43)old.target[2].slot++;
        if(e==44)old.target[0].hits=2;
        if(e==45)old.sub[1][3]=0;
        if(e==46)old.type[1][2]=4;
        if(e==47)old.seen=0;
        if(e==48)old.bytes=0;
        int rc=m.observe(bus,old);
        if(!e || e==42)assert(!rc && m.valid==8 && m.reads==40 && m.diff==(e==42?8u:0u) &&
                                m.log[1][3].selector()==0x4140 && m.observe(bus,old));
        else if(e<=40)assert(rc==-34 && m.reads==e-1 && m.valid==(e-1)/5);
        else if(e==41)assert(rc==-33 && bus.n==3);
        else assert(rc && !bus.n);
    }
    for(unsigned i=0;i<256;i++)assert(S::field(i)==(i==8 || i==0x46 || i==0x40 || i==0x41 || i==0x45));
    assert(s.same(v) && s.add(0x4c1,0) && !s.same(v));
    assert(s.multiple[0]==1 && s.owned[0]==1 && s.valid());
    assert(s.add(0x4c1,0) && !s.valid());
    assert(!s.add(4096,0) && !s.add(0x5c2,8));
    puts("PASS: SID4/5 metadata range, duplicate and ambiguous owners");
}
