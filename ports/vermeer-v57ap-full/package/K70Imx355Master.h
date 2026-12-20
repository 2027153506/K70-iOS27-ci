// SPDX-License-Identifier: BSD-2-Clause-Patent
// Titan on vermeer. Follow cam_cci_hwreg.h and the standard mode
// counts for this exact board. At 19.2 MHz XO this runs at 51.2 kHz.
#pragma once
#include "K70Imx355Cci.h"
namespace K70Slot2 {
constexpr unsigned M1Mask=0xc04,Irq=0xc0c,Clear=0xc08;
constexpr unsigned ResetDone=1u<<24,HaltDone=1u<<26,Q0Done=1u<<16,Q1Done=1u<<20;
constexpr unsigned M1Reset=0x3f001,OwnedEvents=K70Imx::M1Done|K70Imx::M1Error|ResetDone|HaltDone|Q0Done|Q1Done;
constexpr unsigned Standard[]={201u<<16|174,204u<<16|231,22u<<16|162,227,6u<<4|3};
struct MasterLog {
    uint32_t before[5],program[5],reset,irq,halt,recover,final,retained,initialMask;
    uint32_t wire[2],words[2],usec[2];
    K70Imx::CciResult id[2];
    K70Imx::Drain retirement[2];
    int rc,close;
    unsigned tries;
    bool started,done;
};
template<class Io,unsigned Index=1> struct Master {
    static_assert(Index<2,"unsupported CCI master");
    static constexpr unsigned Timings=Index?0x200:0x100;
    static constexpr unsigned DoneHalt=1u<<(25+Index);
    static constexpr unsigned Reset=Index?M1Reset:0x3f1;
    static constexpr unsigned Events=Index?OwnedEvents:(0x18000ee6u|1u|0x110u|ResetDone|DoneHalt);
    Io &io;MasterLog &log;
    bool maskHeld=false,resetIssued=false,live=false;
    bool clear(unsigned events){
        if(events&~Events)return false;
        if(!events)return true;
        io.cwrite(Clear,events);io.cwrite(0xc00,1);
        return !(io.cci(Irq)&events);
    }
    bool wait(unsigned event,unsigned &last){
        for(unsigned i=0;i<500;++i){
            last=io.cci(Irq);
            if(last&event)return !(last&~Events);
            io.wait();
        }
        return false;
    }
    bool empty(){
        const unsigned check[]={0x304,0x404,0x504,0x604,0x11c,0x21c,0xc18};
        for(unsigned off:check)if(io.cci(off))return false;
        return true;
    }
    int begin(){
        if(maskHeld || log.started || io.cci(0)!=0x10070000 ||
           io.cci(0xc10) || io.cci(Irq) || !empty())return -1;
        log.initialMask=io.cci(M1Mask);
        if(log.initialMask&~ResetDone)return -1;
        for(unsigned i=0;i<5;i++)log.before[i]=io.cci(Timings+i*4);
        maskHeld=true;log.started=true;
        io.cwrite(M1Mask,Events);
        if(io.cci(M1Mask)!=Events)return -2;
        resetIssued=true;
        io.cwrite(4,Reset);
        if(!wait(ResetDone,log.reset) || log.reset!=ResetDone)return -3;
        if(!clear(ResetDone) || !empty())return -4;
        if(io.cci(M1Mask)!=Events){
            if(io.cci(M1Mask)&~ResetDone)return -5;
            io.cwrite(M1Mask,Events);
            if(io.cci(M1Mask)!=Events)return -5;
        }
        for(unsigned i=0;i<5;i++){
            io.cwrite(Timings+i*4,Standard[i]);
            log.program[i]=io.cci(Timings+i*4);
            if(log.program[i]!=Standard[i])return -6;
        }
        live=true;return 0;
    }
    int release(bool dirty){
        if(!maskHeld)return 0;
        live=false;
        int rc=0;log.irq=io.cci(Irq);
        if(dirty || !empty() || (log.irq&Events)){
            if((log.irq&~Events) || !clear(log.irq&Events))rc=-8;
            if(!rc && dirty && resetIssued){
                io.cwrite(0x34,1u<<Index);
                const bool halted=wait(DoneHalt,log.halt);
                if(halted && !clear(log.halt&Events))rc=-9;
                // Controller documents a per-master reset on HALT timeout.
                if(!halted && (log.halt&~Events))rc=-10;
                if(!rc){
                    io.cwrite(4,Reset);
                    if(!wait(ResetDone,log.recover) || !clear(log.recover&Events))rc=-11;
                    if(!halted && !rc)rc=-12;
                }
            }
        }
        if(resetIssued){
            for(unsigned i=0;i<5;i++){
                io.cwrite(Timings+i*4,log.before[i]);
                if(io.cci(Timings+i*4)!=log.before[i])rc=-13;
            }
        }
        auto mask=io.cci(M1Mask);
        io.cwrite(M1Mask,(mask&~Events)|log.initialMask);
        log.retained=io.cci(M1Mask);log.final=io.cci(Irq);
        if(log.retained!=log.initialMask || log.final || !empty())rc=-14;
        maskHeld=false;log.done=!rc;
        return rc;
    }
};
}
