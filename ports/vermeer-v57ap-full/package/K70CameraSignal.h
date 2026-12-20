// SPDX-License-Identifier: BSD-2-Clause-Patent
// A real CSID0 reset IRQ proves routing, not frame completion.
// The GIC registration is permanent for this boot. Its context may
// never point into a caller's stack or a temporary IO mapping.
#pragma once
#include <stdint.h>
namespace K70Slot2 {
namespace Signal {
constexpr unsigned Decoder=633,FrontEnd=634;
#if defined(K70_PARKED_SPI)
constexpr unsigned Readback=0xa005;
#else
constexpr unsigned Readback=0xa007;
#endif
constexpr unsigned Config=0xc,Command=0x10,Commit=0x14,Top=0x7c,Mask=0x80,Clear=0x84;
constexpr unsigned FullImmediate=0x11,Preserve=5,ResetDone=1;
// Only the IRQ and qualification threads access these words. Never
// dereference a camera register in the reset ISR. Record status on
// the owner thread, after the ISR has masked its own edge.
struct Pulse {
    unsigned count,armed,ready,unexpected;
    int masked;
    uint64_t at;
    bool available()const{
        return !__atomic_load_n(&count,__ATOMIC_ACQUIRE) && !__atomic_load_n(&armed,__ATOMIC_ACQUIRE) &&
            !__atomic_load_n(&ready,__ATOMIC_ACQUIRE) && !__atomic_load_n(&unexpected,__ATOMIC_ACQUIRE);
    }
    bool arm(){
        if(!available())return false;
        __atomic_store_n(&armed,1,__ATOMIC_RELEASE);
        return !__atomic_load_n(&count,__ATOMIC_ACQUIRE) && !__atomic_load_n(&unexpected,__ATOMIC_ACQUIRE);
    }
    void take(uint64_t tick,int rc){
        unsigned prior=__atomic_fetch_add(&count,1,__ATOMIC_ACQ_REL);
        if(prior || !__atomic_exchange_n(&armed,0,__ATOMIC_ACQ_REL)){
            __atomic_store_n(&unexpected,1,__ATOMIC_RELEASE);return;
        }
        masked=rc;at=tick;
        __atomic_store_n(&ready,1,__ATOMIC_RELEASE);
    }
    void retire(){__atomic_store_n(&armed,0,__ATOMIC_RELEASE);}
    bool complete()const{return __atomic_load_n(&ready,__ATOMIC_ACQUIRE)!=0;}
    bool qualified(uint64_t issue,uint64_t until)const{
        return complete() && !masked && issue && at>=issue && at<=until &&
               __atomic_load_n(&count,__ATOMIC_ACQUIRE)==1 && !__atomic_load_n(&unexpected,__ATOMIC_ACQUIRE);
    }
};
struct Log {
    unsigned stage,prior,again,final,flags[2],registered,issued,polls,pending,acked,returned,quiet;
    int attach[2],mask[2],unmask,rc,close;
    uint64_t issue,until,at;
};
template<class IO> struct Reset {
    IO &io;
    Pulse &irq;
    Log &s;
    bool held=false,configured=false;
    int connect(){
        if(s.stage || s.registered || !irq.available() || !io.idle())return -1;
        s.stage=1;s.prior=io.csid(Config);
        io.delay();
        s.again=io.csid(Config);
        if(s.prior!=s.again || s.prior&~FullImmediate || !io.idle())return -2;
        for(unsigned i=0;i<2;i++){
            if(!io.idle() || !irq.available() || !io.frontQuiet())return -3;
            s.attach[i]=io.attach(i,&s.flags[i]);
            if(s.attach[i])return -4;
            ++s.registered;
            s.mask[i]=io.mask(i,true);
            if(s.mask[i] || s.flags[i]!=Readback)return -5;
        }
        s.stage=2;io.delay();
        if(!io.idle() || !irq.available() || !io.frontQuiet())return -6;
        held=true;return 0;
    }
    int trigger(){
        if(!held || s.stage!=2 || s.issued || !io.idle() || !io.frontQuiet() || !irq.available())return -7;
        if(io.csid(Config)!=s.prior || io.csid(Mask)!=ResetDone || io.csid(Top))return -8;
        s.stage=3;
        if(s.prior!=FullImmediate){
            configured=true;
            if(!io.write(Config,FullImmediate) || io.csid(Config)!=FullImmediate)return -9;
        }
        s.unmask=io.mask(0,false);
        if(s.unmask || !io.idle() || !irq.available() || !irq.arm())return -10;
        // Recheck the status after unmasking to reject stale pending
        // work from the GIC. The command register is write-only.
        if(io.csid(Top) || io.csid(Mask)!=ResetDone || !io.frontQuiet())return -11;
        s.issue=io.time();
        if(!s.issue || irq.complete())return -12;
        s.stage=4;
        if(!io.write(Command,Preserve))return -13;
        s.issued=1;
        for(unsigned i=0;i<2000;i++){
            ++s.polls;
            if(irq.complete())break;
            io.delay();
        }
        s.until=io.time();
        if(!irq.qualified(s.issue,s.until) || !io.frontQuiet())return -14;
        s.at=irq.at;
        s.pending=io.csid(Top);
        if(s.pending!=ResetDone || !io.othersQuiet())return -15;
        s.stage=5;return 0;
    }
    int stop(){
        irq.retire();held=false;
        int rc=0;
        for(unsigned i=s.registered;i;i--){
            s.mask[i-1]=io.mask(i-1,true);
            if(s.mask[i-1])rc=-16;
        }
        if(!io.usable())return -17;
        if(s.issued){
            // Only clear our pending reset bit. Never acknowledge a
            // foreign, RDI or frame interrupt, including on timeout.
            if((io.csid(Top)&ResetDone) && io.othersQuiet()){
                if(!io.write(Clear,ResetDone) || !io.write(Commit,1))return -18;
                for(unsigned i=0;i<100;i++){
                    if(!(io.csid(Top)&ResetDone)){s.acked=1;break;}
                    io.delay();
                }
            }
            if(!s.acked)rc=-19;
        }
        if(configured){
            unsigned now=io.csid(Config);
            if(now!=s.prior && (now!=FullImmediate || !io.write(Config,s.prior)))return -20;
            configured=false;
        }
        s.final=io.csid(Config);
        s.returned=s.prior==s.final;
        s.quiet=io.idle() && io.frontQuiet();
        if(!s.returned || !s.quiet)return -21;
        if(s.issued && (!irq.qualified(s.issue,s.until) || s.pending!=1))return -22;
        if(!s.issued && !irq.available())return -23;
        return rc;
    }
};
}
}
