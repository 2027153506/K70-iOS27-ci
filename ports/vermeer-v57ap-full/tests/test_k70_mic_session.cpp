// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host checks for input gating. These do not prove capture or playback.
#include "K70MicSession.h"
#include <cstdio>
#include <cassert>
using namespace K70Mic;
struct Ops {
    unsigned runs=0,prepared=0,starts=0,stops=0,action=0,fail=0,queries=0,cancel=0;
    bool muted=true;
    bool wanted(){return !cancel || ++queries<cancel;}
    bool mute(bool m){
        if(!m)assert(runs==3);
        if(++action==fail)return false;
        muted=m;return true;
    }
    bool prepare(unsigned i){
        assert(i<2 && !runs && muted);
        if(++action==fail)return false;
        prepared|=1u<<i;return true;
    }
    bool start(unsigned i){
        assert(i<2 && muted && prepared==3 && runs==(1u<<i)-1);
        ++starts;runs|=1u<<i;
        // A start may have reached the DSP when the response is lost.
        return ++action!=fail;
    }
    bool stop(unsigned i){
        assert(i<2 && (runs&(1u<<i)) && (i || stops || runs==1));
        ++stops;
        if(++action==fail)return false;
        runs&=~(1u<<i);return true;
    }
};
int main(){
    Intent i;
    assert(!i.claim() && !i.started(0) && !i.cancel(0));
    auto first=i.begin();assert(first && !i.begin());
    assert(i.claim()==first && !i.claim() && !i.idle() && i.publish(first) && i.started(first));
    assert(i.cancel(first) && !i.begin() && !i.started(first) && !i.publish(first));
    i.finish(first,true);
    const auto second=i.begin();assert(second!=first && second);
    assert(!i.started(second) && !i.cancel(first) && i.claim()==second);
    i.finish(first,false);assert(!i.idle() && i.healthy());
    assert(i.cancel(second));i.finish(second,false);
    assert(i.idle() && !i.healthy() && !i.begin());
    Intent t;auto early=t.begin();
    assert(t.cancel(early) && !t.claim() && t.begin()!=early);
    t.request=0xfffffffeu;assert(!t.begin());
    Progress z;assert(z.advance(0) && z.advance(0) && z.advance(0) && !z.advance(0));
    assert(z.advance(20) && !z.empty);
    assert(validReply(0x80000000,960,0,0x80000000,0,0,0));
    Session idle;Ops no;no.cancel=1;
    assert(!idle.start(no) && !no.action && !idle.live && !idle.accepts(true));
    for(unsigned i=1;i<=7;i++){
        Session s;Ops o;o.cancel=i;
        assert(!s.start(o) && !s.accepts(true) && !s.recording);
        assert(o.muted && !o.runs && !s.live && o.starts==o.stops);
    }
    for(unsigned i=0;i<=9;i++){
        Session s;Ops o;o.fail=i;
        if(i && i<=6){
            assert(!s.start(o) && !s.accepts(true) && !o.runs && !s.live && o.muted);
            assert(o.starts==o.stops);continue;
        }
        assert(s.start(o) && !s.start(o) && s.live==3 && !o.muted);
        assert(s.accepts(true) && !s.accepts(false));
        const bool ok=s.stop(o);
        assert(!s.accepts(true) && ok==!i);
        if(i)assert(s.blocked && !s.start(o));
        else assert(!o.runs && o.muted && s.start(o) && s.stop(o));
    }
    Outstanding q;
    for(unsigned n=0;n<8;n++)assert(q.issue(n) && !q.issue(n) && !q.issue(n+8));
    for(unsigned n=0;n<8;n++){
        assert(!q.retire(n+8) && q.retire(n) && !q.retire(n) && q.issue(n+8));
        assert(!q.retire(n) && q.retire(n+8));
    }
    assert(!q.mask);
    const uint64_t base=0x80004000;
    for(unsigned n=0;n<32;n++){
        const auto at=base+960*(n%8);
        assert(usable(base,960,n,at,960,0,0));
        assert(usable(base,960,n,at,956,4,0));
        assert(!usable(base,960,n,at+960,10,0,0));
        assert(!usable(base,960,n,at,960,0,1));
        assert(!usable(base,960,n,at,0,0,0));
        assert(!usable(base,960,n,at,960,2,0));
        assert(!usable(base,960,n,at,1,3,0));
        assert(!usable(base,960,n,at,UINT32_MAX-1,2,0));
        assert(!usable(base,960,n,at,4,UINT32_MAX-1,0));
    }
    assert(!usable(UINT64_MAX-1,960,0,UINT64_MAX-1,2,0,0));
    puts("PASS host input request gating, lost graph responses, cancel, stale replies and range checks");
}
