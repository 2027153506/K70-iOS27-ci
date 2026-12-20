// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline register write and unwind injection. No IRQ delivery and no pixels.
#include "K70CameraCsid.h"
#include <cstdio>
#include <cassert>
#include <initializer_list>
using namespace K70Slot2::Csid;
struct Port {
    unsigned v[0xd00/4]={},writes=0,stop=0,drop=0,busy=0,change=0;
    bool active=true;
    Port(){v[0]=0x30000001;v[0x200/4]=0x32103;v[0x80/4]=1;v[0x510/4]=0x40000;v[0x548/4]=1;}
    bool usable(){return active;}
    unsigned csid(unsigned x){assert(!(x&3) && x<sizeof(v));return v[x/4];}
    unsigned vfe(unsigned x){
        assert(x==0x2500 || x==0xc28 || x==0x2574);
        return (x==0x2500?0x10:0)+unsigned(x==busy);
    }
    void pause(){if(change)v[change/4]^=1;}
    bool pathWrite(unsigned x,unsigned val){
        assert(x==0x500 || x==0x510);
        assert(mayWritePath(x,csid(x),val));
        assert((x==0x500 && (!val || val==0x2bf140)) || (x==0x510 && (val==0x40000 || val==0x485e0)));
        assert(!(csid(0x500)&0x80000000u) && !csid(0x504) && csid(0x200)==0x32103);
        if(++writes==drop)return true;
        v[x/4]=val;
        return writes!=stop;
    }
    bool pristine(){
        return !csid(0x500) && csid(0x510)==0x40000 && !csid(0x54c) && csid(0x548)==1 &&
            csid(0)==0x30000001 && csid(0x80)==1 && csid(0x200)==0x32103;
    }
};
int main(){
    for(unsigned err=0;err<2;err++)for(unsigned i=0;i<=4;i++){
        Port io;Log s={};Setup<Port> c={io,s};
        if(err)io.stop=i;else io.drop=i;
        assert(c.prepare()<0 && !io.writes && !c.snapshot() && s.phase==2 && c.snapshot()<0);
        int rc=c.prepare();
        if(i>=1 && i<=2)assert(rc<0);else assert(!rc && s.phase==4 && s.changed==3 && s.checked==4);
        assert(c.prepare()<0);
        int end=c.restore();
        if(i>2)assert(end<0);else assert(!end && io.pristine() && s.restored==4);
        if(!i)assert(io.writes==4);
    }
    for(unsigned x:{0x0,0x504,0x200,0x80,0x7c,0x8c,0x90,0x9c,0xa0,0xec,0xf0,0xc28,0x2500,0x2574}){
        Port io;Log s={};Setup<Port> c={io,s};
        if(x>=0xc28)io.busy=x;else io.v[x/4]^=1;
        assert(c.snapshot()<0 && !io.writes);
    }
    for(const auto &p:pathSetup){
        for(unsigned bit=0;bit<32;bit++){
            Port bad;Log state={};Setup<Port> ctrl={bad,state};
            bad.v[p.offset/4]^=1u<<bit;
            assert((ctrl.snapshot()<0 || ctrl.prepare()<0) && !bad.writes);
        }
        Port io;Log s={};Setup<Port> c={io,s};
        io.change=p.offset;
        assert(c.snapshot()<0 && !io.writes);
        s={};io.change=0;
        assert(!c.snapshot() && c.prepare()<0 && !io.writes && !c.restore());
    }
    Port io;Log s={};Setup<Port> c={io,s};
    assert(!c.snapshot() && !c.prepare());io.v[0x500/4]|=1u<<31;
    assert(c.restore()<0 && io.writes==2);
    io.v[0x500/4]=0x1200;
    assert(c.restore()<0 && io.csid(0x500)==0x1200);
    std::puts("HOST ONLY: isolated CSID path, no source, 128 wrong initial bits, 4 lost writes, 4 late errors and conflicts");
}
