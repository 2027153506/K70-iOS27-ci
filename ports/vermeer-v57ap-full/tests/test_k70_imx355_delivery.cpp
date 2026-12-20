// SPDX-License-Identifier: BSD-2-Clause-Patent
// Control flow and resource lifetimes only. No input pixels or generated frames.
#include "K70Imx355Delivery.h"
#include <cassert>
#include <cstdio>
using namespace K70Imx;
int main(){
    Delivery pipeline;
    Packet packet;
    Calibration c={};Scratch work={};RawView missing={};
    assert(!pipeline.open(1,19200000,c));
    assert(!pipeline.shutter(1,44) && !pipeline.pending());
    assert(!pipeline.copySelectedJpeg(packet));
    assert(pipeline.receive(missing,work,packet)==PixelError::NotReady);
    // Exercise pool construction and cleanup only. No raw source is present.
    for(unsigned k=0;k<4;k++){c.white[k]=1023;c.gainQ12[k]=4096;}
    c.measured=true;
    for(unsigned k=1;k<=12;k++){
        c.turn=uint8_t(k%4);c.mirror=bool(k%2);
        assert(!pipeline.open(k,0,c));
        assert(pipeline.open(k,19200000,c));
        assert(!pipeline.open(k+1,19200000,c));
        assert(!pipeline.shutter(k,10) && !pipeline.pending());
        assert(!pipeline.delivered());
        assert(pipeline.receive(missing,work,packet)==PixelError::NotReady);
        assert(!packet.preview() && !packet.selected() && !packet.statistics().variation());
        assert(!pipeline.copySelectedJpeg(packet));
        assert(!pipeline.pending());
        packet.release();pipeline.close();pipeline.close();
        assert(!pipeline.open(k,19200000,c));
    }
    Trigger key;
    assert(!key.arm(0,10,0,1) && !key.arm(1,0,0,1));
    assert(!key.arm(1,31,32,1) && !key.arm(1,32,32,0));
    assert(!key.arm(1,INT64_MAX,32,19200000));
    assert(key.arm(1,32,32,19200000) && !key.arm(2,42,32,19200000));
    assert(!key.accept({},19200000) && !key.epoch && !key.tick);
    puts("HOST ONLY: 12 pool lifetimes, stale generation and absent data refused; zero samples, JPEGs and library writes");
}
