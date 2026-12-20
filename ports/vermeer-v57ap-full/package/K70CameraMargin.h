// SPDX-License-Identifier: BSD-2-Clause-Patent
// One worker. Distinguish an address candidate from a submitted word.
// A partially issued third slot can be discarded only after STOP,
// halt, clocked idle readback and a fully known set of addresses.
#pragma once
#include "K70CameraBlank.h"
namespace K70Slot2 {
namespace Margin {
constexpr unsigned LastAddressUs=1000;
constexpr unsigned PollUs=20,Steps=360;
static_assert(LastAddressUs+700<Blank::LimitUs && PollUs*Steps==7200);
inline bool timely(unsigned age){return age && age<=LastAddressUs;}
template<class Probe> unsigned awaitDone(Probe &p,unsigned before){
    if(before!=2 && before!=4)return 0;
    unsigned count=0;
    while(count<Steps && p.healthy() && p.size()<before){
        p.wait(PollUs);
        ++count;
    }
    return count;
}
struct Cancel {
    unsigned posted,updates,gate,entry,update,issued,active,consumed;
    unsigned stop,drain,closed,idle,off,received,error,late;
    bool known()const{
        return posted==7 && updates==3 && gate==2 && entry==1 && !update &&
            timely(issued) && active==3 && (consumed==1 || consumed==2) &&
            stop==1 && drain>=7000 && drain<55000 && closed==1 && idle==1 && off==1 &&
            received==1 && !error && !late;
    }
};
}
}
