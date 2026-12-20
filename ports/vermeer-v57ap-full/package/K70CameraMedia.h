// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read-only observation of the existing Iris driver. No media control
// commands. The resource lookup mask by itself never grants readiness.
#pragma once
#include <stdint.h>
#if defined(K70_IRIS_REPLY)
#include "K70IrisReceipt.h"
#endif
namespace K70Slot2 {
struct VideoState {
    int32_t phase,err,bank,interrupts,core,system,faults,firmware,clock,scm0,scm1,lookup;
#if defined(K70_IRIS_REPLY)
    bool acknowledged;
#endif
    static VideoState read(volatile int32_t (&p)[24]){
        const int32_t irq=p[3];
        return {p[0],p[1],p[2],irq,p[5],p[6],p[7],p[10],p[11],p[12],p[13],p[14]
#if defined(K70_IRIS_REPLY)
            ,K70Iris::current(p,irq)
#endif
        };
    }
    bool stable()const{
        return phase==6 && !err && bank==0x24000106 && !system && !faults && !firmware && !clock && !scm0 && !scm1;
    }
    bool cold()const{return stable() && core==1 && interrupts==0 && lookup==0;}
#if defined(K70_IRIS_REPLY)
    bool running()const{return stable() && core==2 && acknowledged && interrupts>0 && lookup==7;}
#else
    bool running()const{return stable() && core==2 && interrupts>=2 && lookup==7;}
#endif
};
}
