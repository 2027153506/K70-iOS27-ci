// SPDX-License-Identifier: BSD-2-Clause-Patent
// Write policy for one driver-owned, isolated stage-1 context. Values
// come from the native 4 KiB table encoder and the verified FDT only.
#pragma once
#include "K70CameraReservation.h"
#include "ArmSmmu4KProgram.h"
namespace K70Slot2 {
namespace IFE {
enum class Access : unsigned { None=0,Install,Stop,Remove,Done };
struct ContextWrites {
    Access phase;
    unsigned count,completed,rollback;
    ArmSmmu4KContextImage image;
    bool start(const ArmSmmu4KContextImage &x,uint64_t root){
        if(phase!=Access::None || count || x.cbar!=Stage1 || x.cba2r!=Wide ||
           x.sctlr!=0x1067 || x.tcr!=0x8080201c || x.tcr2!=0x38011 ||
           x.mair0!=0xff44 || x.mair1 || x.reserved_zero ||
           !root || (root&16383) || root>(1ull<<36)-K70Imx::Memory::TableSize ||
           x.ttbr1!=(uint64_t(Asid)<<48) || x.ttbr0!=(x.ttbr1|root))return false;
        image=x;phase=Access::Install;return true;
    }
    bool stopping(){
        if(phase!=Access::Install || count!=13 || rollback)return false;
        phase=Access::Stop;count=0;return true;
    }
    bool remove(){
        if(phase!=Access::Stop || count!=3 || rollback)return false;
        phase=Access::Remove;count=0;return true;
    }
    bool accept(unsigned o,uint64_t value,unsigned width){
        if(phase==Access::Install && count && o==BankOffset && !value && width==4){
            // The platform helper tries a bounded disable on error. Permit
            // this even after a partial install, but never retry the install.
            rollback=1;phase=Access::Stop;count=0;
        }
        bool match=false;
        if(phase==Access::Install && count<13){
            const unsigned off[]={BankOffset,FormatReg,TypeReg,BankOffset+0x10,BankOffset+0x30,
                BankOffset+0x20,BankOffset+0x28,BankOffset+0x38,BankOffset+0x3c,
                BankOffset+0x58,Invalidate,Sync,BankOffset};
            const uint64_t want[]={0,Wide,Stage1,image.tcr2,image.tcr,image.ttbr0,image.ttbr1,image.mair0,
                image.mair1,~0u,Asid,~0u,image.sctlr};
            match=o==off[count] && value==want[count] && width==(count==5 || count==6?8u:4u);
        }else if(phase==Access::Stop && count<3 && width==4){
            match=count?localCommand(count-1,o,unsigned(value)) && value<=~0u:(!value && o==BankOffset);
        }else if(phase==Access::Remove && count<2 && width==8){
            match=!value && o==BankOffset+0x20+count*8;
        }
        if(!match)return false;
        ++completed;++count;return true;
    }
    bool complete(){
        if(phase!=Access::Remove || count!=2 || completed!=18 || rollback)return false;
        phase=Access::Done;return true;
    }
};
}
}
