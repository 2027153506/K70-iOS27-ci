// SPDX-License-Identifier: BSD-2-Clause-Patent
#define K70_AUX_SLOT 1
#include "K70CameraFrontReset.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2;
struct PinIo {
    Pin pin={0x801,0,0xe2};
    unsigned changes=0,ignore=0;
    unsigned read(unsigned n){
        assert(n==0 || n==4 || n==8);
        return n==0?pin.ctl:(n==4?pin.out:pin.irq);
    }
    void wait(){}
    void write(unsigned off,unsigned value){
        assert(off==0 || (off==4 && !value));
        if(++changes==ignore)return;
        if(off==4){pin.out=value;return;}
        if(value==FrontReset::Output)assert(pin.ctl==FrontReset::Claimed && !pin.out);
        if(value==FrontReset::Idle)assert(pin.ctl==FrontReset::Claimed && !pin.out);
        if(value==FrontReset::PullDown)assert(pin.ctl==FrontReset::Output && !pin.out);
        pin.ctl=value;
    }
};
int main(){
    const Pin expected={0x801,0,0xe2};
    for(unsigned field=0;field<3;field++)for(unsigned k=0;k<32;k++){
        FrontReset r={};PinIo io;
        auto &x=field==0?io.pin.ctl:field==1?io.pin.out:io.pin.irq;
        x^=1u<<k;
        assert(!r.start(io,expected,expected) && !io.changes);
        Pin bad=io.pin;io.pin=expected;
        assert(!r.start(io,bad,expected) && !r.start(io,expected,bad) && !io.changes);
    }
    FrontReset r={};PinIo io;
    assert(r.start(io,expected,expected) && r.held && io.pin.ctl==0x1a00);
    assert(!r.start(io,expected,expected));
    io.pin.out=2;
    assert(r.forceLow(io) && !io.pin.out);
    assert(r.stop(io) && r.released && !r.held && io.pin.ctl==0x801 && !io.pin.out);
    assert(!r.forceLow(io) && r.stop(io));
    for(unsigned k=1;k<=io.changes;k++){
        PinIo b;b.ignore=k;FrontReset s={};
        bool ok=s.start(b,expected,expected);
        if(ok)assert(s.forceLow(b));
        bool closed=s.stop(b);
        if(closed)assert(b.pin.ctl==0x801 && !b.pin.out && !s.held && s.released);
        else assert(s.held && !s.released);
    }
    puts("host RST4: exact low-only handoff, 96 changed pin bits, dropped writes and restoration");
}
