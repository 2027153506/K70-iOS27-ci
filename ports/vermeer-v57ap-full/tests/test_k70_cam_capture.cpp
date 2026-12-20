// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only protocol & size checks. No peripheral or capture entry point.
#define K70_RX_CAPTURE 1
#include "K70CameraCapture.h"
#include "K70CameraStreamStats.h"
#include "K70CameraRetired.h"
#include <initializer_list>
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace K70Slot2;
struct Wire {
    Optical::PulseLog s{};
    unsigned n=0,mode=0,a=0,b=0;
    uint64_t time=2000;
    bool granted(){return mode!=1;}
    bool run(Optical::Access op){
        ++n;time+=120;
        if(op==Optical::Access::Start)++a;
        if(op==Optical::Access::Stop)++b;
        return mode!=n+1;
    }
    uint64_t now(){return time;}
    bool wait(){time+=1000;return mode!=7;}
    bool ready(){return mode!=8;}
    bool current(){return mode!=9;}
    bool completion(){return mode!=10 && time>=70000;}
    bool owned(){return mode!=11;}
    unsigned packets(){return mode==12?unsigned(time):2500;}
};
static void controls(){
    for(unsigned bad=0;bad<=12;bad++){
        Wire w{};w.mode=bad;
        Capture::Exposure s{};
        Capture::Pulse<Wire,Wire> t{w,w,s};
        s.rc=t.begin();s.close=t.stop();
        if(!bad)assert(!s.rc && !s.close && s.off && s.complete && s.elapsed<75000);
        else assert(s.rc || s.close);
        assert(w.a==w.b && w.a<=1);
        if(w.a)assert(t.stop() && w.b==1 && s.elapsed<150000);
    }
    Retired::Record r{};
    assert(!r.record(0,0,0) && !r.record(1,1,0));
    assert(!r.record(1,0x110000,0x100000));
    assert(!r.record(3,0x100000,0x120000));
    assert(r.record(3,0x110000,0x100000));
    assert(!r.record(3,0x110000,0) && !r.record(1,0,0));
    assert(r.record(3,0x110000,0x100000) && r.record(3,0x110000,0x100000));
    assert(!r.record(3,0x110000,0x100000));
}
static uint8_t bytes[K70Imx::Bytes];
static void layouts(){
    using namespace K70Imx;
    StreamStats::Frame invalid{};
    assert(!StreamStats::scan(nullptr,Bytes,invalid) && !StreamStats::scan(bytes,Bytes-1,invalid));
    assert(!StreamStats::scan(bytes,Bytes,invalid));
    for(unsigned step:{Payload,Stride}){
        std::memset(bytes,0,sizeof bytes);
        for(unsigned i=0;i<Height;i++)std::memset(bytes+i*step,0xff,Payload);
        StreamStats::Frame solid{};
        assert(!StreamStats::scan(bytes,Bytes,solid) && solid.mean==1023);
        for(unsigned i=0;i<Height;i++)std::memset(bytes+i*step+32,1,Payload-64);
        StreamStats::Frame varied{};
        assert(StreamStats::scan(bytes,Bytes,varied) && varied.stride==step && varied.rows==Height);
        std::memset(bytes+(Height-1)*step,0,Payload);
        StreamStats::Frame shortRow{};
        assert(!StreamStats::scan(bytes,Bytes,shortRow));
    }
}
int main(){
    controls();layouts();
    std::puts("host capture: always stop after START, 12 failures, 2 layouts and incomplete rows");
}
