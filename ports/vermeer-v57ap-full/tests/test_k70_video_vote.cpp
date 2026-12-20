// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host control-flow tests for the Iris RPMh owner. No MMIO.
#include <cassert>
#include <cstdio>
#include <initializer_list>
#include "K70VideoVote.h"
using namespace K70VideoVote;
constexpr unsigned B=Slot*672,C=B+0x24,S=B+0x28,E=B+0x2c;
struct Port {
    unsigned reg[512]={},writes=0,issued=0,waited=0,fail=0,versionValue=0x30000,at=0,pauses=0;
    bool owned=true;
    Port(){
        w(0)=7;w(4)=2;w(S)=1;w(B+0x20)=6;w(B+0x34)=11;w(B+0x38)=30;w(B+0x3c)=17;
    }
    unsigned &w(unsigned r){assert(!(r%4) && r/4<512);return reg[r/4];}
    unsigned version(){return versionValue;}
    bool held(){return owned;}
    unsigned read(unsigned r){return w(r);}
    void write(unsigned r,unsigned val){
        ++writes;
        assert(owned && (r==8 || r==C || r==E || r==B+0x20 || (r>=B+0x34 && r<=B+0x3c)));
        if(r==8){assert(val==Bit);if(fail!=8)w(4)&=~Bit;return;}
        if(fail==1 && writes==at)return;
        if(fail==2 && r==B+0x38 && val==30)return;
        if(fail==3 && r==C && val==0 && issued)return;
        if(fail==4 && r==E && val==0)return;
        if(fail==5 && r==C && (w(C)&(1u<<24)))return;
        w(r)=val;
        if(r==C && val==0x1010000){
            assert(w(E)==1 && w(B+0x20)==1 && w(B+0x34)==0x10108);
            assert(w(S)==1 && !(w(4)&Bit) && issued<3);
            constexpr unsigned addr[]={0x300a0,0x30080,0x50034};
            constexpr unsigned args[]={5,4,Enable};
            assert(w(B+0x38)==addr[issued] && w(B+0x3c)==args[issued]);
            ++issued;w(S)=0;w(B+0x40)=0;
        }
    }
    void settle(){
        ++waited;assert(issued==waited);
        if(fail==9 && issued==at)return;
        w(S)=1;
        if(fail==10 && issued==at)return;
        w(4)|=Bit;w(B+0x40)=fail==11 && issued==at?0x10001:0x10101;
    }
    void pause(){assert(++pauses<=800);}
    bool returned(){
        return w(B+0x34)==11 && w(B+0x38)==30 && w(B+0x3c)==17 && w(B+0x20)==6 &&
            w(E)==0 && w(C)==0 && w(S)==1 && w(4)==2;
    }
};
int main(){
    QcomRpmhResource mx={0x300a0,{0,16,64,128,192,256,320,384,416,480},10};
    QcomRpmhResource mm={0x30080,{0,64,128,192,256,384},6};
    QcomRpmhResource bus={0x50034,{},0}; // BCM address for this test only
    Set set={};assert(set.bind(mx,mm,bus));assert(!set.bind(mx,mm,bus));
    for(unsigned j=0;j<16;j++){
        auto x=mx,y=mm;
        if(j<10)x.levels[j]^=1;else y.levels[j-10]^=1;
        Set t={};assert(!t.bind(x,y,bus) && !t.mx && !t.mm && !t.mm1);
    }
    for(unsigned j=0;j<6;j++){
        auto x=mx,y=mm,z=bus;
        switch(j){
            case 0:x.address^=16;break;
            case 1:y.address^=16;break;
            case 2:x.level_count=4;break;
            case 3:y.level_count=7;break;
            case 4:z.address=0x40038;break;
            case 5:z.address|=1;break;
        }
        Set t={};assert(!t.bind(x,y,z));
    }
    for(unsigned j=0;j<8;j++){
        Port p; Log q={};Owner<Port> o{p,q};Set s=set;
        switch(j){
            case 0:p.owned=false;break;case 1:p.versionValue=0x40000;break;case 2:p.w(0)&=~Bit;break;
            case 3:p.w(4)|=Bit;break;case 4:p.w(C)=1;break;case 5:p.w(S)=0;break;
            case 6:p.w(E)=2;break;case 7:s.mm1=0;break;
        }
        assert(!o.run(s) && !q.ok() && !p.writes && !p.issued);
    }
    for(unsigned j=1;j<=6;j++){
        Port p;p.fail=1;p.at=j;Log q={};Owner<Port> o{p,q};
        assert(!o.run(set) && q.item[0].rc==-3 && !p.issued && q.item[0].clean && p.returned());
    }
    for(unsigned j:{2u,3u,4u,5u,8u}){
        Port p;p.fail=j;Log q={};Owner<Port> o{p,q};
        assert(!o.run(set) && !q.ok() && !q.complete && p.issued==1 && !q.item[0].clean);
    }
    for(unsigned j=9;j<=11;j++)for(unsigned n=1;n<=3;n++){
        Port p;p.fail=j;p.at=n;Log q={};Owner<Port> o{p,q};
        assert(!o.run(set) && !q.ok() && p.issued==n && q.visited==n && q.complete==(1u<<(n-1))-1);
        assert(q.item[n-1].rc==(j==9?-7:j==10?-5:-6) && p.returned()==(j!=9));
        unsigned writes=p.writes;assert(!o.run(set) && p.writes==writes);
    }
    Port p;Log q={};Owner<Port> o{p,q};assert(o.run(set) && q.ok() && p.issued==3 && p.waited==3 && p.returned());
    unsigned writes=p.writes;assert(!o.run(set) && writes==p.writes);
    for(unsigned i=0;i<3;i++){
        for(unsigned x=0;x<6;x++){
            Log h=q;auto &item=h.item[i];
            switch(x){
                case 0:item.irq&=~Bit;break;case 1:item.status=0;break;case 2:item.clean=0;break;
                case 3:item.command=0;break;case 4:item.issued=0;break;case 5:item.rc=-1;break;
            }
            assert(!h.ok());
        }
    }
    std::puts("HOST ONLY: three Iris requests, refusal, command ACK, stale IRQ, timeout, readback and cleanup");
}
