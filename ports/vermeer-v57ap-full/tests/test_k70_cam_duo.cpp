// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only failure injection. Interrupt words and ticks are from the
// qspan2 boot, lines 3579-3580. No hardware input or scene is generated.
#include "K70CameraDuo.h"
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace K70Slot2;
using namespace K70Imx;
static StreamIrq::Journal first(){
    StreamIrq::Journal j{};
    assert(j.open(1));j.count=2;
    auto &a=j.records[0],&b=j.records[1];
    a.e={3326267543,0x100,0x1ff,0xe11dd0,0,0,0,0};
    a.first=2661013790;a.pre=256;a.written=11;a.count=5;
    a.header=(43u<<16)|Payload;
    a.footer=0xa531a531; // CRC equality check fixture only
    b.e={3327021506,0x2100,0xff,0xee8,0x4000,0,0x100000,0};
    b.first=a.first;b.last=2661616960;b.pre=0x2100;b.written=15;b.count=2467;
    return j;
}
struct WriterModel {
    unsigned failure,n=0,posts=0,updates=0,resets=0;
    bool ok(){return ++n!=failure;}
    bool between(){return ok();}
    bool address(){++posts;return ok();}
    bool readback(){return ok();}
    bool update(){++updates;return ok();}
    bool resetPacket(){++resets;return ok();}
};
static void tests(){
    for(unsigned i=0;i<=16;i++){
        auto j=first();Duo::Gate g{};
        auto &a=j.records[0],&b=j.records[1];
        switch(i){
            case 1: j.count=0;break;
            case 2: j.count=1;break;
            case 3: j.count=3;break;
            case 4: j.error=-1;break;
            case 5: j.late++;break;
            case 6: j.close();break;
            case 7: a.e.rdi|=8;break;
            case 8: a.footer++;break;
            case 9: a.header++;break;
            case 10: b.e.consumed+=65536;break;
            case 11: b.first++;break;
            case 12: b.count--;b.count--;break;
            case 13: a.count=0;break;
            case 14: b.written=11;break;
            case 15: b.e.faults=1;break;
            case 16: a.result=-4;break;
        }
        assert(g.crossing(j,0x100000)==!i);
    }
    for(unsigned n=0;n<=8;n++){
        WriterModel port{n};Duo::Gate g{};
        assert(Duo::advance(port,g)<0 && !port.posts && !port.updates && !port.resets);
        auto j=first();
        assert(g.crossing(j,0x100000));
        g.rc=Duo::advance(port,g);
        assert(bool(g.rc)==bool(n) && g.ready()==!n);
        assert(port.n==(n?n:8));
        assert(port.posts<=1 && port.updates<=1 && port.resets<=1);
        assert(!g.crossing(j,0x100000));
        assert(Duo::advance(port,g)<0 && port.n==(n?n:8));
    }
}
static uint8_t cells[2][Bytes];
static void padding(){
    Duo::Difference d{};
    assert(!Duo::compare(cells[0],cells[0]+1,Bytes,Stride,d));
    assert(!Duo::compare(cells[0],cells[1],Bytes-1,Stride,d));
    assert(!Duo::compare(cells[0],cells[1],Bytes,Payload,d));
    for(unsigned y=0;y<Height;y++)
        memset(cells[1]+y*Stride+Payload,0xff,Stride-Payload);
    assert(Duo::compare(cells[0],cells[1],Bytes,Stride,d));
    assert(d.count==Width*Height && !d.absolute && !d.changed);
    cells[1][0]=0xff;cells[1][4]=3;cells[1][Bytes-Stride+Payload-1]=0x80;
    assert(!Duo::compare(cells[0],cells[1],Bytes,Stride,d));
    d={};
    assert(Duo::compare(cells[0],cells[1],Bytes,Stride,d));
    assert(d.count==Width*Height && d.absolute==1025 && d.changed==2);
}
int main(){
    tests();padding();
    Duo::Gate gate{};
    for(unsigned k=0;k<=10000;k++)assert(Duo::near(k,gate)==(k>=1950 && k<=2468));
    gate.step=4;gate.entry=gate.readback=gate.update=gate.strobe=1;gate.words=2467;
    assert(gate.ready() && !Duo::near(UINT32_MAX,gate));
    for(unsigned k=0;k<=10000;k++)assert(Duo::near(k,gate)==(k>=4417 && k<=4935));
    gate.rc=-1;assert(!Duo::near(2111,gate) && !Duo::near(4523,gate));
    assert(!Duo::number(0) && Duo::number(0x100000)==1 && Duo::number(0x110000)==2 &&
        Duo::number(0x120000)==3 && Duo::number(0x100001)==4);
    puts("host blank: 20002 packet positions and 5 address classifications");
    puts("host dual buffer: 16 rejected IRQ sequences, 8 failed transitions, padding excluded");
}
