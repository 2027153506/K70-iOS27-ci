// SPDX-License-Identifier: BSD-2-Clause-Patent
// Dedicated two-entry diagnostic, not an application camera API.
// The receiver and both translated destinations precede the CCI command.
// STOP is always attempted when the START transfer might have reached the
// sensor, even if the host authorization or any receiver check later fails.
#pragma once
#include "K70CameraPulse.h"
#include "K70CameraStreamIrq.h"
namespace K70Slot2 {
namespace Capture {
constexpr unsigned BudgetUs=250000,WaitUs=128000,DrainUs=55000,IdleMs=7;
static_assert(WaitUs+DrainUs+50000<BudgetUs,"reserve CCI close margin");
struct Exposure {
    unsigned confirmed,before,loop,stopped,off,elapsed,sleep,drain,complete,timed;
    int rc,close;
};
template<class Wire,class Path> struct Pulse {
    Wire &wire;
    Path &path;
    Exposure &r;
    uint64_t start=0;
    int begin(){
        auto &s=wire.s;
        if(s.step || s.attempt || r.before || !wire.granted() || !path.ready())return -1;
        s.step=1;
        if(!wire.run(Optical::Access::VerifyStandby) || !path.ready() || !wire.granted())return -2;
        r.before=1;
        s.step=2;
        start=wire.now();
        s.attempt=1;
        if(!wire.run(Optical::Access::Start))return -3;
        s.started=1;
        if(wire.now()-start>=WaitUs || !wire.run(Optical::Access::VerifyRunning))return -4;
        s.confirmed=1;s.step=3;r.confirmed=1;
        for(unsigned n=0;n<160;n++){
            ++r.loop;
            const auto age=wire.now()-start;
            if(age>=WaitUs){r.timed=1;return -5;}
            if(!path.current())return -6;
            if(path.completion()){r.complete=1;return 0;}
            if(!path.current())return -6;
            if(!wire.wait())return -7;
            ++r.sleep;
        }
        r.timed=1;return -8;
    }
    int stop(){
        auto &s=wire.s;
        if(!s.attempt)return 0;
        if(s.stopAttempt)return -9;
        s.stopAttempt=1;
        auto sent=wire.run(Optical::Access::Stop);
        r.elapsed=unsigned(wire.now()-start);
        if(!sent)return -10;
        s.stopped=1;r.stopped=1;
        if(!wire.run(Optical::Access::VerifyOff))return -11;
        s.off=1;r.off=1;
        auto stopped=wire.now();
        unsigned prior=path.packets();
        uint64_t same=stopped;
        for(unsigned n=0;n<64;n++){
            if(!wire.wait() || !path.owned())return -12;
            const unsigned now=path.packets();
            const auto at=wire.now();
            if(at-stopped>=DrainUs)return -13;
            if(now!=prior){prior=now;same=at;continue;}
            if(at-same>=1000*IdleMs){
                r.drain=unsigned(at-stopped);
                return r.elapsed<BudgetUs?0:-14;
            }
        }
        return -15;
    }
};
}
}
