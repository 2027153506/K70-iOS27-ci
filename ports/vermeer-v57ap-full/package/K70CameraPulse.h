// SPDX-License-Identifier: BSD-2-Clause-Patent
// One live metadata trial on the board's slot 2. The CCI command list is
// separate from and strictly smaller than the initialization allow-list.
// Never uses a test pattern. No application or DMA receives pixels here.
#pragma once
#include "K70Imx355Standby.h"
#include "K70CameraPacket.h"
namespace K70Slot2 {
namespace Optical {
constexpr unsigned Mode=0x0100;
enum class Access { VerifyStandby, Start, VerifyRunning, Stop, VerifyOff };
// Same single-register operation encoding as the already-retired Q0
// transactions. The only permitted register and two values are hard wired.
inline bool command(Access a,Commands &c){
    if(a==Access::VerifyStandby || a==Access::VerifyRunning || a==Access::VerifyOff)
        return prepare(Mode,false,0,c);
    if(a!=Access::Start && a!=Access::Stop)return false;
    c={{0x1a1,6,0x39u|addressWord(Mode)|(a==Access::Start?1u<<24:0u),7,0x108},0x500,0x510,4,Q0Done};
    return true;
}
struct PulseLog {
    unsigned step,attempt,started,confirmed,stopAttempt,stopped,off,reads,writes,ready,timed;
    unsigned initial[3],last[3],after[3],head,ecc,footer,rx,top,cleared,committed,finalRx,finalTop;
    unsigned refused,wire,delay,partial,action,mode,errIrq,elapsed,drained;
    int control;
    int rc,close;
};
// A successful counter or header still represents zero delivered frames.
// The callback must not hold the global SMMU mutex during a long wait.
template<class IO> struct OneShot {
    IO &io;PulseLog &s;
    bool stable(){
        return io.current() && io.csid(Packet::Control)==Packet::Select &&
               io.csid(Csid::Wires)==Csid::laneWord && !io.csid(Csid::VcDt) && !io.csid(Csid::Ctrl) &&
               io.csid(0x80)==1 && !io.csid(0xa0);
    }
    void counters(unsigned (&v)[3]){
        v[0]=io.csid(Packet::Total);v[1]=io.csid(Packet::Corrections);v[2]=io.csid(Packet::CrcErrors);
    }
    int start(){
        if(s.step || s.attempt || !io.granted() || !stable())return -1;
        s.step=1;
        counters(s.initial);
        if(s.initial[0] || s.initial[1] || s.initial[2] || io.csid(Packet::Status) || io.csid(0x7c) ||
           io.csid(Packet::Header) || io.csid(Packet::Footer) || io.csid(Packet::Ecc))return -2;
        if(!io.run(Access::VerifyStandby) || !stable() || !io.granted())return -3;
        s.step=2;
        s.attempt=1;
        if(!io.run(Access::Start))return -4;
        s.started=1;
        if(!io.run(Access::VerifyRunning))return -5;
        s.confirmed=1;s.step=3;
        auto begin=io.now();
        for(unsigned attempt=0;attempt<250;attempt++){
            if(!stable())return -6;
            const auto elapsed=io.now()-begin;
            if(elapsed>250000){s.timed=1;break;}
            s.delay=unsigned(elapsed);
            s.rx=io.csid(Packet::Status);s.top=io.csid(0x7c);
            counters(s.last);
            if((s.top&~4u) || (s.rx&K70Imx::Irq780::RxErrors) || s.last[1] || s.last[2])return -7;
            if((s.rx&Packet::Event) && s.last[0]){
                Packet::Reading record={};
                bool held=record.latch(io,1);
                if(held){
                    s.head=record.packet.header;s.ecc=record.packet.ecc;s.footer=record.packet.footer;
                    s.ready=record.valid(0);
                    if(s.ready){s.step=4;return 0;}
                    return -8;
                }
            }
            if(!io.wait())return -14;
        }
        s.timed=1;return -9;
    }
    int stop(){
        if(!s.attempt)return 0;
        if(s.stopAttempt)return -10;
        // Even a failed start exchange may have reached the module.
        s.stopAttempt=1;
        if(!io.run(Access::Stop))return -11;
        s.stopped=1;
        if(!io.run(Access::VerifyOff))return -12;
        s.off=1;
        if(!stable())return -13;
        unsigned prior=io.csid(Packet::Total);
        // A STOP can complete while the current line is still being
        // sent. Require a quiet interval and a second check after it.
        for(unsigned j=0;j<65;j++){
            if(!io.wait() || !stable())return -15;
            counters(s.after);
            if(prior==s.after[0])++s.drained;
            else{s.drained=0;prior=s.after[0];}
            if(s.drained==5)break;
        }
        return s.drained==5?0:-16;
    }
    int releaseEvents(){
        if(!s.attempt)return 0;
        if(!s.off || s.drained!=5 || !stable() || s.committed)return -17;
        auto rx=io.csid(Packet::Status),top=io.csid(0x7c);
        if(!rx && !top)return 0;
        // Only this session's lane boundaries, RAW10 long header, and
        // unmapped VC/DT notification. No IRQ error is normalized away.
        if((rx&~(0x1ffu|(1u<<22))) || !rx || (top&~4u))return -18;
        if(io.csid(Packet::Status)!=rx || io.csid(0x7c)!=top || !stable())return -19;
        if(!io.retire(rx,top))return -20;
        s.cleared=rx;s.committed=1;
        s.finalRx=io.csid(Packet::Status);s.finalTop=io.csid(0x7c);
        return (s.finalRx || s.finalTop)?-21:0;
    }
};
}
}
