// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host control-flow test only. No sensor data and no physical MMIO.
#include <cassert>
#include <cstdio>
#include "K70CameraBound.h"
using K70Slot2::Bound::Record;
struct Guarded {
    unsigned count=0,fail=0,numOffers=3,entered=0;
    bool complete=true;
    bool test(){return ++count!=fail;}
    bool locked(){return test();}
    bool wired(unsigned generation){return generation==17 && test();}
    bool owned(){return test();}
    bool quiet(){return test();}
    bool routes(){return test();}
    bool audit(){return test();}
    template<class Session> bool park(Session &s,unsigned gen,unsigned &blocks){
        if(!test())return false;
        assert(!s.ownsWriter(gen));
        blocks=numOffers;
        return true;
    }
};
using Trial=K70Slot2::Bound::Session<Guarded>;
static unsigned check(unsigned fail,unsigned offers,int error){
    Guarded owner{};
    Record r{};
    owner.fail=fail;owner.numOffers=offers;
    Trial trial{owner,r};
    assert(!trial.held(17));
    auto visit=[&](Trial &live){
        ++owner.entered;
        assert(!live.held(0) && !live.held(16));
        assert(!live.ownsWriter(17) && !live.ownsWriter(0));
        bool accepted=live.sample(17);
        unsigned observed=owner.count;
        assert(!live.sample(17) && owner.count==observed);
        if(!accepted)return -78;
        return error;
    };
    assert(trial.run(0,visit)==-81);
    int result=trial.run(17,visit);
    unsigned calls=owner.count;
    if(fail || offers!=3 || error)assert(result!=0);
    else assert(result==0 && r.checked && r.blocked==3 && r.returned && r.parked && !r.abandon);
    if(r.entered){
        assert(owner.entered==1 && r.returned && !trial.held(17) && !trial.held(18));
        assert(trial.run(17,visit)==-81);
        assert(!r.detached && bool(r.parked)!=bool(r.abandon));
        if(r.abandon)assert(result==-82 && !r.parked);
    }else assert(!owner.entered && !r.checked && !r.parked && !r.returned);
    return calls;
}
int main(){
    const unsigned n=check(0,3,0);
    assert(n>20);
    for(unsigned i=1;i<=n;i++)check(i,3,0);
    check(0,3,-7);
    for(unsigned i=0;i<8;i++)if(i!=3)check(0,i,0);
    Record r{};
    Guarded owner{};
    Trial t{owner,r};
    assert(t.run(17,[](Trial&){return 0;})==-83);
    assert(r.parked && !r.checked && !r.detached && !t.held(17));
    std::printf("host bound: %u ownership checks injected, 7 cardinality errors, no WM grant\n",n);
}
