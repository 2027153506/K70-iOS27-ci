// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only DRV2 rollback, authorization and transaction checks.
#define K70_AUX_SLOT 0
#ifndef K70_WIDE_SELECT
#define K70_WIDE_SELECT 1
#endif
#include "K70CameraWideDigital.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
struct Port {
    uint32_t r[600]={},issued=0,writes=0,op=0,fault=0;
    static constexpr unsigned base=672*2;
    Port(){r[0]=7;r[1]=2;r[(base+0x28)/4]=1;}
    void delay(){}
    uint32_t read(unsigned off){assert(off<sizeof r && !(off&3));return r[off/4];}
    bool readyDigital(RailAction action){return unsigned(action)==op && fault!=1;}
    void write(unsigned off,uint32_t v){
        ++writes;
        if(off==8){assert(v==4);r[1]&=~v;return;}
        assert(off>=base && off<=base+0x3c);
        if(off==base+0x38 && v && fault==2)return;
        if(off==base+0x24 && v==0x1010000){
            assert(!issued++);
            assert(read(base+0x38)==(op?0x41e04:0x41e00));
            assert(read(base+0x3c)==(op?unsigned(op==1):1104));
            assert(read(base+0x34)==0x10108 && read(base+0x20)==1 && read(base+0x2c)==1);
            if(fault!=3)r[1]|=4;
            if(fault!=4)r[(base+0x40)/4]=0x10101;
        }
        r[off/4]=v;
    }
};
int main(){
    struct Snap{int slot,ee,rc;unsigned ppid;Ldo ldo;};
    using namespace WideDigital;
    Snap a={208,4,0,0x2c1,{4,0xad,3,0,0xb0,4,7}},b={160,4,0,0x1d0,{4,0x93,3,0,0xf0,10,7}};
    assert(qualified(a,b) && !qualified(b,a));
    for(unsigned j=0;j<65536;j++){
        Ldo d=a.ldo;
        d.lo=j&255;d.hi=j>>8;
        assert(poweredOff(d,false)==(j==1104||j==1200));
        assert(poweredOff(d,true)==(j==1104));
        d.status=0x83;d.enable=128;
        assert(poweredOn(d)==(j==1104) && !poweredOff(d,false));
        Ldo n=b.ldo;n.lo=j&255;n.hi=j>>8;
        assert(sharedIdle(n)==(j==2800));
    }
    Survey s={};
    for(auto &p:s.pin)p={1,0,0xe2};
    for(auto &g:s.gcc)g=0x80000000;
    s.ldob8=0x41400;s.apid=686;s.cx=0x30080;s.mx=0x300a0;s.rsc=0x30000;
    s.ie=7;s.status=1;s.vio={4,0x91,3,0,0x90,11,7};
    assert(idle(s));
    for(unsigned j=0;j<4;j++)for(unsigned f=0;f<5;f++){
        Port p;p.op=j;p.fault=f;Receipt t={};
        int rc=request<true>(p,s,s,t,RailAction(j));
        const bool valid=j==0 || (K70_WIDE_SELECT==2 && j<3);
        if(!valid || f==1){assert(rc && !p.writes && !t.issued);continue;}
        assert(p.issued==(f!=2) && p.issued==t.issued);
        assert((!rc)==(!f) && t.clean && p.r[1]==2);
    }
    printf("host wide DRV2 stage %u: all selectors, 20 command cases, no shared vote\n",K70_WIDE_SELECT);
}
