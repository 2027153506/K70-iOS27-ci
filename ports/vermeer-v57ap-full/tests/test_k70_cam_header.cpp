// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host only. Verify disjoint wrapper/decoder banks with no packet generator.
#include "K70CameraHeaderPort.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
using namespace K70Slot2::Packet;
struct Registers {
    unsigned w[6]={1,1,1,0,0,0},c[0xd00/4]={},v[0x2600/4]={};
    unsigned calls=0,lost=0,after=0;
    bool online=true;
    Registers(){
        c[0]=0x30000001;c[0x80/4]=1;c[0x200/4]=0x32103;c[0x204/4]=1;
        c[0x510/4]=0x40000;c[0x548/4]=1;v[0x2500/4]=16;
    }
    bool valid(){return online;}
    void pause(){}
    unsigned read(Bank b,unsigned r){
        assert(online && !(r&3) && r<(b==Bank::Vfe?sizeof v:b==Bank::Wrapper?sizeof w:sizeof c));
        return (b==Bank::Decoder?c:b==Bank::Wrapper?w:v)[r/4];
    }
    bool set(Bank b,unsigned r,unsigned from,unsigned to){
        assert(b!=Bank::Vfe && read(b,r)==from);
        assert((b==Bank::Wrapper && !r && (from^to)==0x100) ||
               (b==Bank::Decoder && ((r==0x200 && (from^to)==0x300000) || (r==0x208 && (from^to)==0x2b1))));
        if(++calls==lost)return false;
        (b==Bank::Wrapper?w:c)[r/4]=to;
        return calls!=after;
    }
    void released(){assert(!c[0x208/4] && w[0]==1 && c[0x200/4]==0x32103 && !c[0x500/4] && v[0x2500/4]==16);}
};
struct Check {
    Registers hw;
    HeaderPort<Registers> io{hw};
    Selection s={};Filter<decltype(io)> f{io,s};
    void cycle(){s.rc=f.start();s.close=f.stop();}
};
int main(){
    Check before;
    assert(!before.f.released());
    before.s.rc=before.f.start();
    assert(!before.s.rc && !before.f.released() && before.hw.c[Control/4]==Select);
    before.s.close=before.f.stop();
    assert(before.f.released() && !before.hw.c[Control/4]);
    before.hw.c[Control/4]=Select;
    assert(!before.f.released());
    before.hw.c[Control/4]=0;
    before.hw.w[0]=0x101;
    assert(!before.f.released());
    before.hw.w[0]=1;
    before.hw.c[0x200/4]=0x332103;
    assert(!before.f.released());
    puts("HOST ONLY: selector active, released, 3 changed selectors checked");
    Check a;a.cycle();a.hw.released();
    assert(!a.s.rc && !a.s.close && a.s.verified && a.s.back==1 && a.s.stores==2 && a.hw.calls==6);
    assert(a.s.armed==0x2b1 && a.s.input.verified==2 && a.s.input.restored==2 && a.f.start()<0);
    for(unsigned i=1;i<=6;i++)for(unsigned j=0;j<2;j++){
        Check k;(j?k.hw.after:k.hw.lost)=i;k.cycle();
        assert(k.s.rc<0 || k.s.close<0);
        if(i<=3){assert(!k.s.close);k.hw.released();}
    }
    for(unsigned reg:Link::Paths){
        Check k;k.hw.c[reg/4]=Csid::PathOn;k.cycle();assert(k.s.rc<0 && !k.hw.calls);
        Check t;t.hw.c[reg/4+1]=1;t.cycle();assert(t.s.rc<0 && !t.hw.calls);
    }
    for(unsigned bit=0;bit<32;bit++){
        Check p;p.hw.c[Control/4]=1u<<bit;p.cycle();assert(p.s.rc<0 && !p.hw.calls);
        Check b;b.hw.v[0x2504/4]=1u<<bit;b.cycle();assert(b.s.rc<0 && !b.hw.calls);
    }
    Check k;assert(!k.f.start());k.hw.c[Control/4]=0x800002b1;
    assert(k.f.stop()==-8 && k.hw.calls==3 && k.hw.c[Control/4]==0x800002b1);
    Check r;assert(!r.f.start());r.hw.online=false;assert(r.f.stop()==-7 && r.hw.calls==3);
    assert(a.io.csid(0x1000)==~0u && a.io.peer(0)==~0u && a.io.wrapper(0x200)==~0u);
    std::puts("HOST ONLY: CSID packet latch, six bank-specific writes, 12 faults, 78 busy states");
}
