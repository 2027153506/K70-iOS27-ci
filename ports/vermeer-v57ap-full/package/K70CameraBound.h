// SPDX-License-Identifier: BSD-2-Clause-Patent
// Hold the audited route for exactly one receiver session. No writer lease.
// Only the camera worker calls this code, never an interrupt handler.
#pragma once
namespace K70Slot2 {
namespace Bound {
struct Record {
    unsigned epoch,entered,attempted,checked,returned,parked,detached,blocked,abandon;
    int result;
};
template<class Owner> struct Session {
    Owner &owner;
    Record &r;
    bool held(unsigned gen){
        return gen && r.entered && !r.returned && !r.abandon && gen==r.epoch &&
               owner.locked() && owner.wired(gen) && owner.owned() && owner.routes();
    }
    bool ownsWriter(unsigned)const{return false;}
    bool sample(unsigned gen){
        if(r.attempted || r.checked || r.blocked)return false;
        r.attempted=1;
        if(!held(gen) || !owner.audit() || !held(gen) ||
           !owner.park(*this,gen,r.blocked) || r.blocked!=3 || !held(gen))return false;
        r.checked=1;
        return true;
    }
    template<class F> int run(unsigned gen,F visit){
        if(!gen || r.epoch || r.entered || r.abandon || r.returned || r.attempted || r.checked ||
           r.blocked || r.parked || r.detached || !owner.locked() ||
           !owner.wired(gen) || !owner.owned() || !owner.quiet() || !owner.routes())return -81;
        r.epoch=gen;
        r.entered=1;
        r.result=visit(*this);
        r.returned=1;
        // No detach or table release on ambiguous ownership. An early
        // receiver error still needs a checked detach when ownership is known.
        if(!owner.locked() || !owner.wired(gen) || !owner.owned() || !owner.quiet() ||
           !owner.routes() || !owner.audit() || !owner.routes() || !owner.quiet()){
            r.abandon=1;
            return -82;
        }
        r.parked=1;
        if(r.result)return r.result;
        return r.checked && r.blocked==3?0:-83;
    }
};
}
}
