// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70Imx355Standby.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
// Local register transaction rejection tests only. No frame generator.
struct Trace {
    unsigned step=0,deny=0,stores=0,pattern=0;
    bool live=true;
    bool held(unsigned epoch){return epoch==4 && live;}
    int write(uint16_t r,uint8_t value){
        Commands cmd={};
        assert(prepare(r,true,value,cmd) && cmd.start==4 && cmd.load==0x510 && cmd.words[4]==0x108);
        if(++step==deny)return -1;
        ++stores;
        return 0;
    }
    int read(uint16_t r,uint8_t *out){
        Commands cmd={};
        assert(prepare(r,false,0,cmd) && cmd.start==8 && cmd.load==0x610 && cmd.words[3]==0x1a);
        if(++step==deny)return -1;
        *out=0;
        if(r==0x600)*out=uint8_t(pattern);
        lookup(r,*out);
        return 0;
    }
};
int main(){
    Commands cmd={};
    assert(prepare(0x136,true,0x13,cmd) && cmd.words[2]==0x13360139);
    assert(prepare(0x136,false,0,cmd) && cmd.words[2]==0x36012b);
    unsigned readable=0,writable=0;
    for(unsigned i=0;i<65536;i++){
        uint8_t v=0;bool allowed=lookup(i,v);
        if(prepare(i,false,0,cmd))++readable;
        assert(prepare(i,true,v,cmd)==allowed);
        if(allowed)++writable;
        for(unsigned j=0;j<8;j++)assert(!prepare(i,true,v^(1u<<j),cmd));
    }
    assert(readable==96 && writable==92);
    for(unsigned j=0;j<256;j++){
        assert(!prepare(0x100,true,j,cmd) && !prepare(0x103,true,j,cmd) && !prepare(0x104,true,j,cmd));
        for(unsigned reg=0x600;reg<=0x61f;++reg)assert(!prepare(reg,true,j,cmd));
    }
    K70Imx::Resources a={2,4,2704000,2704000,1200000,1200000,true,true,true,true};
    K70Imx::CciResult id={0,0,1,0x10070000,0x1000,0x355,2,true,true};
    Trace t;SetupLog ok={};
    assert(!setup(t,a,4,id,id,ok) && ok.complete && ok.wrote==38 && ok.checked==38 && ok.mode.wrote==54 && ok.mode.verified==54);
    for(unsigned i=1;i<=t.step;i++){
        Trace f;f.deny=i;SetupLog stop={};
        assert(setup(f,a,4,id,id,stop)<0 && !stop.complete && f.step==i);
    }
    Trace blocked;SetupLog fail={};
    blocked.pattern=1;
    assert(setup(blocked,a,4,id,id,fail)==-3 && !blocked.stores);
    blocked.pattern=0;auto bad=id;bad.value++;
    assert(setup(blocked,a,4,id,bad,fail)<0 && !blocked.stores);
    a.sharedVioLease=false;
    assert(setup(blocked,a,4,id,id,fail)<0 && !blocked.stores);
    printf("PASS: host only, %u control transactions, %u allowed byte writes, no stream or test-pattern writes, all first failures stop\n",t.step,writable);
}
