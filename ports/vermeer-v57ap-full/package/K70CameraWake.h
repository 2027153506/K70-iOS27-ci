// SPDX-License-Identifier: BSD-2-Clause-Patent
// A checked vote by the existing Iris owner is held until reset.
// Observe the independently read, post-init PMIC control words as a
// second condition. They are not voltage measurements and never select
// a new voltage. No camera RPMh write is allowed in this profile.
#pragma once
#include "K70CameraMedia.h"
#include "K70CameraSupplies.h"
namespace K70Slot2 {
namespace Wake {
static_assert(Supply::Count==4 && Supply::Pages[0]==0x49b && Supply::Pages[1]==0x4a1 &&
              Supply::Pages[2]==0x4aa && Supply::Pages[3]==0x5a7,"board mismatch");
constexpr unsigned afterInit[4]={776,824,788,752};
inline int control(const Supply::Monitor &m){
    if(m.valid!=8 || m.reads!=40)return -1;
    for(unsigned p=0;p<2;p++)for(unsigned i=0;i<4;i++){
        const auto &v=m.log[p][i];
        if((v.raw[0]!=0x87 && v.raw[0]!=0x8f) || v.raw[1]!=0x80 || v.raw[4]!=7 ||
           v.selector()!=afterInit[i])return -int(2+4*p+i);
    }
    return 0;
}
inline bool owner(const VideoState &v,unsigned completed,unsigned suspends,unsigned resumes){
    return completed==7 && v.running() && !suspends && !resumes;
}
}
}
