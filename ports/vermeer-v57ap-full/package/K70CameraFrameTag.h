// SPDX-License-Identifier: BSD-2-Clause-Patent
// CSID780: latch the first short packet on VC0. A software sequence
// number or a frame-end packet must never be used as a frame-start tag.
#pragma once
#include "K70CameraPacket.h"
namespace K70Slot2 {
namespace FrameTag {
constexpr unsigned Head=0x218,Parity=0x21c,Status=1u<<9;
constexpr unsigned Select=Packet::Select|2u|(K70Imx::spec.vc<<15);
constexpr unsigned Rearm=3;
static_assert(Select==0x2b3 && K70Imx::spec.vc==0 && Head+8==Packet::Header);
static_assert(!(Status&K70Imx::Irq780::RxErrors));
struct Tag {
    unsigned header,ecc,seen;
    unsigned vc()const{return (header>>22)&31;}
    unsigned type()const{return (header>>16)&63;}
    unsigned id()const{return header&65535;}
    bool start()const{
        return seen==1 && vc()==0 && !type() && !(header>>27) && ecc!=~0u;
    }
};
enum class Pair:unsigned {Missing,Disabled,Adjacent,Other};
inline Pair match(const Tag &a,const Tag &b){
    if(!a.start() || !b.start())return Pair::Missing;
    if(!a.id() && !b.id())return Pair::Disabled;
    // Never count a repeated number or masked frame as continuous.
    if(a.id() && b.id() && b.id()==(a.id()==65535?1:a.id()+1))return Pair::Adjacent;
    return Pair::Other;
}
}
}
