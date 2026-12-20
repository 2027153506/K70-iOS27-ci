// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only descriptor and ownership checks. No image data or bus access.
#include "K70CameraBuffers.h"
#include <cassert>
#include <cstdio>
using namespace K70Imx;
using namespace K70Imx::Memory;
struct Fixture {
    ArmSmmu4KRange entries[6]{};
    Ranges ranges{entries,0,0,0};
    Binding b{};
    bool pinned=true,active=true,walk=true,lose=false,writer=false;
    unsigned wires=0,reads=0,drop=0,corrupt=0;
    static constexpr uint64_t start(unsigned i){return 0x500000000ULL+i*2*Alloc;}
    Fixture(){
        for(unsigned i=0;i<3;i++){
            assert(ranges.add(i,start(i),Page));
            assert(ranges.add(i,start(i)+Page,Alloc-Page));
        }
        assert(ranges.ready());
    }
    bool wired(unsigned gen){return gen==19 && pinned;}
    bool held(unsigned gen){return wired(gen) && active && ++reads!=drop;}
    bool audit(unsigned gen){return gen==19 && walk;}
    bool ownsWriter(unsigned){if(lose)active=false;return writer;}
    uint64_t physical(unsigned i,uint64_t off,uint64_t &len){
        assert(i<3 && (off==0 || off==Page));
        len=off?Alloc-Page:Page;
        return start(i)+off+(++wires==corrupt?LevelPage:0);
    }
    bool prepare(){return b.verifyWires(*this,ranges,19);}
    bool commit(){return b.collect(*this,ranges,19);}
    void negative(){
        Mapped out={base(0),Alloc,19,true,true};DmaLease grant{19,0x800,0x20,true,true,true,true};
        assert(!b.read(*this,19,0,out,grant));
        assert(!out.mapped && !out.iova && !grant.translated && !validLease(grant,19));
    }
};
int main(){
    {
        Fixture f;unsigned off=0,on=0;
        assert(f.prepare() && f.commit());
        assert(f.b.inspectParked(f,19,off) && !f.b.inspectParked(f,19,off));
        assert(f.b.inspectParked(f,19,on) && on==3 && off==3 && f.b.checks==6);
        f.b.revoke();off=0;assert(!f.b.inspectParked(f,19,off));
    }
    for(unsigned i=1;i<=10;i++){
        Fixture f;unsigned n=0;
        assert(f.prepare() && f.commit());
        if(i==9)f.writer=true;
        else if(i==10)f.b.slots[2]=f.b.slots[0];
        else f.drop=f.reads+i;
        assert(!f.b.inspectParked(f,19,n));
    }
    {
        Fixture f;assert(!f.commit() && f.prepare() && !f.prepare());
        f.negative();
        assert(f.commit() && !f.commit() && f.wires==6);
        for(unsigned i=0;i<3;i++){
            DmaLease grant{};Mapped out{};
            assert(f.b.read(f,19,i,out,grant) && buffer(out,19) && out.iova==base(i));
            assert(grant.guardPagesInvalid && grant.translated && !grant.exclusiveWm && !validLease(grant,19));
            assert(!f.b.read(f,18,i,out,grant) && !out.iova && !grant.translated);
            assert(!f.b.read(f,19,3,out,grant) && !out.iova);
        }
        assert(f.b.segments==6 && f.b.checks==3 && f.b.mask==7);
        f.b.revoke();f.negative();
        assert(!f.b.valid && !f.b.checked && f.b.revoked && !f.commit());
    }
    for(unsigned i=0;i<6;i++){
        Fixture f;f.corrupt=i+1;assert(!f.prepare());f.negative();
        for(unsigned j=0;j<6;j++){
            Fixture t;
            auto &e=t.entries[i];
            switch(j){
                case 0:e.iova+=LevelPage;break;
                case 1:e.physical+=LevelPage;break;
                case 2:e.bytes+=LevelPage;break;
                case 3:e.permissions|=4;break;
                case 4:e.writeback=0;break;
                case 5:e.shareability=2;break;
            }
            assert(!t.prepare());t.negative();
        }
    }
    {
        Fixture f;f.pinned=false;assert(!f.prepare() && !f.wires);
        Fixture w;assert(w.prepare());w.walk=false;assert(!w.commit());w.negative();
        Fixture q;assert(q.prepare());q.ranges.entries++;assert(!q.commit());
        Fixture p;assert(p.prepare() && p.commit());p.lose=true;p.negative();
        Fixture g;assert(g.prepare() && g.commit());g.b.slots[0]=g.b.slots[1];g.negative();
    }
    for(unsigned i=1;i<=4;i++){
        Fixture t;t.drop=i;assert(t.prepare());
        if(i<=2){assert(!t.commit());t.negative();}
        else {assert(t.commit());t.negative();}
    }
    puts("HOST ONLY: three guarded descriptors, six altered backing segments, 36 mutations, four lease losses and stale handles");
}
