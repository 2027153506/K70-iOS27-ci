// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70Imx355Vote.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
using namespace K70Slot2;
struct Bus {
    uint32_t reg[650]={};
    unsigned count=0,issued=0,delays=0;
    int fault=0;
    unsigned target=0x41400,value=1800;
    static constexpr unsigned base=672*2;
    Bus(){
        reg[0]=7;reg[4/4]=1;reg[(base+0x28)/4]=1;
        reg[(base+0x34)/4]=0xdead;reg[(base+0x38)/4]=0xbeef;
        reg[(base+0x3c)/4]=0xfeed;reg[(base+0x20)/4]=3;
    }
    uint32_t read(unsigned n){
        assert(n%4==0 && n<sizeof reg);
        return reg[n/4];
    }
    void write(unsigned n,uint32_t data){
        ++count;
        if(n==8){assert(data==4);reg[1]&=~data;return;}
        assert(n>=base && n<=base+0x3c);
        if(fault==3 && n==base+0x38 && data==VioAddress)return;
        if(n==base+0x24 && data==0x1010000){
            ++issued;
            assert(read(base+0x24)==0x10000 && read(base+0x38)==target && read(base+0x3c)==value);
            assert(read(base+0x34)==0x10108 && read(base+0x20)==1 && read(base+0x2c)==1);
            if(fault!=1)reg[1]|=4;
            if(fault!=2)reg[(base+0x40)/4]=0x10100;
            if(fault==4)reg[(base+0x28)/4]=0;
        }
        reg[n/4]=data;
    }
    void delay(){++delays;}
};
int main(){
    Survey s={};
    for(auto &p:s.pin)p={1,0,0xe2};
    for(auto &g:s.gcc)g=0x80000000;
    s.ldob8=0x41400;s.apid=686;s.cx=0x30080;s.mx=0x300a0;s.rsc=0x30000;
    s.ie=7;s.status=1;s.vio={4,0x91,3,0,0x90,11,7};
    assert(s.vio.mv()==2960 && idle(s));
    for(unsigned i=0;i<65536;i++){
        Survey v=s;v.vio.lo=i&255;v.vio.hi=i>>8;
        assert(idle(v)==(i==1800 || i==2960));
    }
    for(unsigned i=0;i<14;i++){
        auto x=s;
        switch(i){
            case 0:x.vio.enable=128;break;case 1:x.vio.status|=128;break;
            case 2:x.vio.subtype=0;break;case 3:x.apid++;break;case 4:x.db=1;break;
            case 5:x.pin[1].ctl=7;break;case 6:x.gcc[3]|=1;break;case 7:x.ie=0;break;
            case 8:x.ldob8+=4;break;case 9:x.ctl=1;break;case 10:x.is=4;break;
            case 11:x.enabled=1;break;case 12:x.owner=1;break;case 13:x.vio.mode=0;break;
        }
        Receipt t={};Bus io;
        assert(voltage(io,s,x,t)<0 && io.count==0);
        assert(voltage(io,x,s,t)<0 && io.count==0);
    }
    for(int i=0;i<5;i++){
        Bus io,orig;io.fault=i;
        Receipt t={};
        const int rc=voltage(io,s,s,t);
        assert((rc==0)==(i==0) && t.issued==io.issued && io.issued==(i!=3));
        assert(t.clean==(i!=4));
        if(i!=4)for(unsigned off:{0u,4u,Bus::base+0x20,Bus::base+0x24,Bus::base+0x2c,Bus::base+0x34,Bus::base+0x38,Bus::base+0x3c})
            assert(io.read(off)==orig.read(off));
    }
    Bus busy;busy.reg[1]|=4;Receipt t={};
    assert(voltage(busy,s,s,t)==-2 && !busy.count);
    Bus selector;Receipt v={};assert(!voltage(selector,s,s,v));
    const Ldo disabled={4,0x91,3,0,8,7,7};
    VioLease own={};Bus r;r.target=0x41404;r.value=1;
    assert(own.stop(r,s,s)<0 && !r.count);
    assert(own.start(r,s,s,v,disabled,disabled,s.vio)<0 && !r.count);
    assert(!own.start(r,s,s,v,disabled,disabled,disabled) && own.held);
    assert(own.start(r,s,s,v,disabled,disabled,disabled)<0 && r.issued==1);
    r.value=0;
    assert(!own.stop(r,s,s) && !own.held && r.issued==2);
    assert(own.stop(r,s,s)<0 && r.issued==2);
    VioLease missed={};Bus missing;missing.fault=1;missing.target=0x41404;missing.value=1;
    assert(missed.start(missing,s,s,v,disabled,disabled,disabled)<0 && missed.held);
    missing.fault=0;missing.value=0;
    assert(!missed.stop(missing,s,s) && !missed.held && missing.issued==2);
    puts("PASS: offline voltage selection, disabled-only, busy, IRQ, timeout, command mismatch, cleanup");
}
