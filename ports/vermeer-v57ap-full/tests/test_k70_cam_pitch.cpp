// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only protocol tests. Not a frame source. Timing inputs copied
// from the qack serial interrupt records at lines 3352 and 3353.
#include "K70CameraArrival.h"
#include "K70CameraStreamStats.h"
#include <cstdio>
#include <cassert>
#include <cstring>
#include <initializer_list>
using namespace K70Slot2;
using namespace K70Imx;
static void arrivalOrder(){
    const Mapped span{0x10000000,Alloc,1,true,true};
    StreamIrq::Sample a{},b{};
    a.e={3321234283,0x100,0x1ff,0xe11dd0,0,0,0,0};
    a.first=2656986969;a.pre=0x100;a.written=0xb;
    b.e={3321987996,0x2100,0xff,0xee8,0x4000,0,0x100000,0};
    b.first=a.first;b.last=2657590139;b.pre=0x2100;b.written=0xf;
    for(unsigned i=0;i<=17;i++){
        Arrival::Sequence q{};
        auto start=a,end=b;
        auto m=span;
        unsigned ns=31404708;
        switch(i){
            case 1:start.e.rdi|=8;break;
            case 2:start.e.top=0;break;
            case 3:end.e.tick=start.e.tick;break;
            case 4:end.e.done=0;break;
            case 5:end.e.consumed+=0x10000;break;
            case 6:end.first++;break;
            case 7:end.last--;end.last-=600000;break;
            case 8:end.e.faults=1;break;
            case 9:end.e.rdi|=0x40000;break;
            case 10:end.e.bus=1;break;
            case 11:ns=32600000;break;
            case 12:end.written=0xb;break;
            case 13:m.generation++;break;
            case 14:start.last=1;break;
            case 15:end.post=0x100;break;
            case 16:end.e.rdi|=16;break;
            case 17:end.last=0;break;
        }
        int rc=q.observe(start,m,1,0);
        if(!rc)rc=q.observe(end,m,1,ns);
        if(i)assert(rc<0 && !q.closed());
        else{
            assert(rc==1 && q.closed() && q.together==1 && q.ticks[0]==603170);
            assert(q.observe(end,m,1,ns)<0 && !q.closed());
        }
    }
    Arrival::Sequence split{};
    auto eof=b;eof.e.top=eof.pre=0x100;eof.e.done=eof.e.consumed=0;eof.written=11;
    auto done=b;done.e.top=done.pre=0x2000;done.e.rdi=0;done.written=7;done.e.tick++;
    assert(!split.observe(a,span,1,0) && !split.observe(eof,span,1,31404708));
    assert(split.observe(done,span,1,31404750)==1 && split.closed() && split.single==1);
    Arrival::Sequence missed{};
    assert(missed.observe(b,span,1,0)<0);
}
static uint8_t space[Bytes];
static void lengths(){
    const uint8_t text[]="123456789";
    assert(Layout::crc16(text,9)==0x6f91 && Layout::crc16(text,0)==65535);
    Layout::Note empty{};
    assert(!Layout::measure(space,Bytes,0,true,empty));
    for(unsigned n: {Payload,4104u,Stride}){
        memset(space,0,Bytes);
        for(unsigned y=0;y<Height;y++){
            auto row=space+y*n;
            memset(row,17,n);
            row[0]=36;
            for(unsigned x=4;x<Payload;x+=5)row[x]=181;
        }
        const auto crc=Layout::crc16(space,Payload);
        Layout::Note good{},bad{},missing{},small{},incomplete{},solid{};
        const bool accepted=Layout::measure(space,Bytes,crc,true,good);
        assert(accepted==(n!=4104) && good.period==n && good.aligned==Height);
        assert(!Layout::measure(space,Bytes,crc^1,true,bad));
        assert(!Layout::measure(space,Bytes,crc,false,missing));
        assert(!Layout::measure(space,Bytes-1,crc,true,small));
        if(accepted){
            StreamStats::Frame stats{};
            assert(StreamStats::scan(space,Bytes,stats,&good) && stats.stride==n);
        }
        memset(space+(Height-1)*n,0,n);
        assert(!Layout::measure(space,Bytes,crc,true,incomplete));
        memset(space,7,Bytes);
        assert(!Layout::measure(space,Bytes,Layout::crc16(space,Payload),true,solid));
    }
}
int main(){
    arrivalOrder();lengths();
    puts("host pitch: qack timings, split EOF, 17 rejected IRQ cases, CRC and 3 bounds");
}
