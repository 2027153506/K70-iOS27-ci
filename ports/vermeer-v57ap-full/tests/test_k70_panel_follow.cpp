// SPDX-License-Identifier: BSD-2-Clause-Patent
// Test ordering and bounded reads only. No inferred screen performance.
#include "K70PanelTrace.h"
#include <cassert>
#include <cstdio>
using namespace K70Panel;
static uint64_t add(Store &s,uint64_t base){
    s.event(Accept,44,base+1);
    s.event(Prepare,44,base+2);
    s.event(GpuDone,44,base+3);
    s.event(Command,44,base+4);
    s.event(Submit,44,base+5);
    s.event(Retire,44,base+6);
    return s.ticket();
}
int main(){
    Row rows[4]={};Store s{};s.rows=rows;s.capacity=4;
    assert(s.start(9,10));
    auto first=add(s,10);
    assert(first==((9ull<<32)|1));
    s.monitor(first,true,false,3100,3102,0,0);
    s.monitor(first,false,false,3900,3910,0,0);
    s.monitor(first,false,true,4200,4201,123,3200);
    assert(!s.ticket() && s.window.done==1 && s.get(1)->bracket());
    assert(s.get(1)->low==3100 && s.get(1)->high==4201 && s.window.polls==3);
    s.monitor(first,false,true,4500,4501,124,3200);
    s.event(Done,0,1530000);
    assert(s.window.confirmed==1 && !s.window.unmapped && s.window.done==1 && s.get(1)->high==4201);
    const auto last=add(s,1600000);
    s.monitor(first,true,false,1700000,1800000,0,0);
    assert(s.ticket()==last && s.get(2)->low==1600004 && s.window.polls==3);
    s.monitor(last,false,true,1603600,1603601,126,3200);
    s.freeze();
    assert(!s.window.missing && s.window.observed==2 && s.window.done==2 && s.get(2)->bracket());
    for(unsigned i=0;i<6;i++){
        assert(s.start(10+i,1));
        auto key=add(s,10);
        s.monitor(first,false,true,20,21,120,0);
        assert(s.ticket()==key && !s.window.done);
        if(i<2){
            s.monitor(key,false,true,20,21,123,3200);
            s.event(i?Timeout:Busy,0,22);
            assert(s.window.contradictions==1);
        }else s.monitor(key,i==2,true,i==3?14:i==4?22:15,21,124,0);
        assert(!s.get(1)->bracket() && s.window.dropped==1);
    }
    Follow f{};
    assert(!f.next(1,2,3));
    f.arm(1,2,3);
    assert(f.next(1,2,3)==3000 && f.live(1,2,3003) && !f.live(1,3,3003) && !f.live(2,2,3003));
    assert(!f.live(1,2,2) && !f.live(1,2,35003));
    for(unsigned i=0;i<60;i++)assert(bool(f.next(1,2,4096))==(i<47));
    f.arm(5,6,7);
    assert(!f.next(6,6,8) && !f.key);
    puts("HOST ONLY: early PP confirmation, delayed observer, final command, stale epochs, contradictions and finite timeout");
}
