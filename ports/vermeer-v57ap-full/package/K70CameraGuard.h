// SPDX-License-Identifier: BSD-2-Clause-Patent
// A camera session may briefly need the shared lock for clock setup, but
// sensor power and CCI have their own independent lock scopes. Never call
// into a second lock owner or sleep on the imaging setup critical section.
#pragma once
namespace K70Slot2 {
namespace Receiver {
template<class Lock> class SessionLock {
    Lock &ops;
    bool held,used=false,dispatched=false,entered=false;
public:
    explicit SessionLock(Lock &b):ops(b),held(b.acquire()){}
    ~SessionLock(){if(held)ops.release();}
    SessionLock(const SessionLock&)=delete;
    SessionLock& operator=(const SessionLock&)=delete;
    bool ready()const{return held;}
    template<class Action> int outside(Action action){
        if(used || !held)return -901;
        used=true;
        held=false;
        ops.release();
        dispatched=true;
        const int result=action();
        dispatched=false;
        held=ops.acquire();
        return held?result:-902;
    }
    // The sensor has its own short lock sections for RPMh. This second
    // section is allowed only between those votes, during steady standby.
    template<class Action> int during(Action action){
        if(!dispatched || !used || entered || held)return -903;
        entered=true;
        held=ops.acquire();
        if(!held)return -904;
        const int result=action();
        if(!held)return -905;
        held=false;
        ops.release();
        return result;
    }
    template<class Delay> bool gap(Delay delay){
        if(!dispatched || !entered || !held)return false;
        held=false;
        ops.release();
        delay();
        held=ops.acquire();
        return held;
    }
};
} // namespace Receiver
} // namespace K70Slot2
