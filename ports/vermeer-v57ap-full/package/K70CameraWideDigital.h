// SPDX-License-Identifier: BSD-2-Clause-Patent
// The reference is the CPHY5 runs in wideowner. L1C is owned by EE4.
// Use only DRV2, never a SPMI write or a vote on the NFC supply.
#pragma once
#include "K70Imx355Vote.h"
namespace K70Slot2 {
namespace WideDigital {
constexpr int Apid=208,SharedApid=160;
inline bool poweredOff(const Ldo &v,bool selected){
    return v.off() && v.subtype==0xad && v.mode==7 && v.status==3 && !v.enable &&
           (v.mv()==WideDigitalMv || (!selected && v.mv()==1200));
}
inline bool poweredOn(const Ldo &v){
    return v.type==4 && v.subtype==0xad && v.mode==7 && v.enable==0x80 &&
        (v.status&0xf0)==0x80 && v.mv()==WideDigitalMv;
}
inline bool sharedIdle(const Ldo &v){
    return v.off() && v.mv()==2800 && v.subtype==0x93 && v.mode==7 && v.status==3 && !v.enable;
}
template<class Snapshot> inline bool qualified(const Snapshot &d,const Snapshot &n){
    return !d.rc && !n.rc && d.ppid==0x2c1 && n.ppid==0x1d0 &&
        d.ee==4 && n.ee==4 && d.slot==Apid && n.slot==SharedApid &&
        poweredOff(d.ldo,false) && sharedIdle(n.ldo);
}
struct Log {
    Receipt vote[3];
    Ldo sample[10];
    unsigned count,step;
    int rc;
    bool valid,owned;
};
}
}
