// Host-only controller fault injection. No sensor pixels or test frames.
#include "K70Imx355Rdi.h"
#include <cassert>
#include <cstdio>
using namespace K70Imx;
struct Fixture {
    int invalid=-1, loseAfterSync=-1, failWrite=0, failRelease=-1;
    int disappearing=-1;
    int withheld=-1,stale=-1;
    Mapped *changeDuringSync=nullptr;
    unsigned revokeAt=0;
    unsigned writes=0, syncs=0, stopped=0;
    static Fixture &self(void *p){return *static_cast<Fixture*>(p);}
    static int lease(void *p,const Mapped *b,DmaLease *l) {
        auto &f=self(p);
        unsigned i=(b->iova-First-Page)/(Alloc+2*Page);
        *l={b->generation,0x800,0x20,true,true,true,true};
        if(f.withheld==int(i))l->exclusiveWm=false;
        if(f.stale==int(i))l->generation=0;
        if(int(i)==f.invalid || (f.syncs && int(i)==f.loseAfterSync) ||
           (f.writes>=f.revokeAt && int(i)==f.disappearing))l->translated=false;
        return 0;
    }
    static int sync(void *p,const Mapped*,bool cpu) {
        assert(!cpu);
        ++self(p).syncs;
        if(self(p).changeDuringSync)self(p).changeDuringSync->iova+=Page;
        return 0;
    }
    static int write(void *p,unsigned offset,unsigned v) {
        auto &f=self(p);
        if(!f.writes)assert(offset==0x2570 && v==0);
        if(f.writes==1)assert(offset==0x2508 && v==Bytes/256);
        if(f.writes==2)assert(offset==0x2504 && v==(First+Page)/256);
        return int(++f.writes)==f.failWrite?-1:0;
    }
    static int release(void *p,Step s) {
        auto &f=self(p);
        if(int(s)==f.failRelease)return -55;
        f.stopped|=1u<<unsigned(s);return 0;
    }
    Pipe prepare() {
        Pipe x={};
        x.epoch=1;x.acquired=unsigned(InitVfeRdi)+1;
        x.io.ctx=this;x.io.release=release;x.io.sync=sync;x.io.write=write;x.io.lease=lease;
        for(unsigned i=0;i<3;i++)x.ring[i]={First+Page+i*(Alloc+2*Page),Alloc,1,true,true};
        return x;
    }
};
int main() {
    for(int slot=0;slot<3;++slot){
        Fixture f;auto x=f.prepare();f.withheld=slot;
        assert(x.allMapped(Pipe::Phase::TranslationOnly) && !x.allMapped());
        assert(x.queue(0)<0 && !f.writes && !f.syncs && !x.armed);
        f.stale=slot;
        assert(!x.allMapped(Pipe::Phase::TranslationOnly) && !x.allMapped());
        f.stale=-1;f.withheld=-1;f.invalid=slot;
        assert(!x.allMapped(Pipe::Phase::TranslationOnly));
    }
    {
        Fixture f;auto x=f.prepare();
        // Give the first slot space to move without overlapping a peer.
        x.ring[1].iova+=2*Page;x.ring[2].iova+=2*Page;
        f.changeDuringSync=&x.ring[0];
        assert(x.queue(0)<0 && !f.writes && f.syncs==1 && !x.armed);
    }
    std::puts("Host only: translation before ownership, 3 withheld writers, 3 stale epochs, changed address during cache sync rejected.");
    for(int i=0;i<3;i++) {
        Fixture f;auto x=f.prepare();
        f.invalid=i;
        assert(x.queue(0)<0 && !f.writes && !f.syncs && !x.armed);
        f.invalid=-1;f.loseAfterSync=i;
        assert(x.queue(0)<0 && !f.writes && f.syncs==1 && !x.armed);
    }
    for(int i=1;i<=3;i++) {
        Fixture f;auto x=f.prepare();
        f.failWrite=i;f.failRelease=InitVfeRdi;
        assert(x.queue(0)<0 && x.armed==1 && !x.live);
        assert(x.queue(0)<0 && f.writes==unsigned(i));
        assert(x.stop()==-55 && x.armed==1 && x.stuck && !f.stopped);
        f.failRelease=-1;
        assert(!x.stop() && !x.armed && !x.stuck && !x.acquired);
        assert(f.stopped&(1u<<MapDma));
    }
    for(unsigned at=1;at<=3;at++)for(int slot=0;slot<3;slot++){
        Fixture f;auto x=f.prepare();
        f.disappearing=slot;f.revokeAt=at;
        assert(x.queue(0)<0 && x.armed==1 && f.writes==at);
        assert(x.queue(0)<0 && f.writes==at);
        assert(!x.stop() && !x.armed);
    }
    for(unsigned i=0;i<3;i++){
        Fixture f;auto x=f.prepare();
        x.ring[i]=x.ring[(i+1)%3];
        assert(x.queue(0)<0 && !f.writes && !f.syncs && !x.armed);
    }
    Fixture f;auto x=f.prepare();
    assert(!x.queue(0) && x.armed==1 && f.writes==3 && f.syncs==1);
    assert(x.queue(1)<0 && f.writes==3 && f.syncs==1);
    assert(!x.stop() && !x.armed);
    assert(x.queue(0)<0 && f.writes==3);
    std::puts("Host only: all 3 descriptors, 3 sync revocations, 3 partial write failures, drain refusal, retry and double queue checked. No device I/O.");
    std::puts("Host only: 9 per-write revocations and 3 descriptor overlaps rejected.");
}
