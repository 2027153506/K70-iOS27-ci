// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only register sequencing checks. No DMA, no pixels. Initial values
// from qgeometry, qdrepeat and qwrap with an idle peer fixture.
#include "K70CameraPrepare.h"
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace K70Slot2;
struct Port {
    unsigned c[0xd00/4]={},v[0x2600/4]={},w[6]={1,1,1,0,0,0};
    unsigned writes=0,fail=0;bool late=false,valid=true;
    Port(){
        c[0]=Csid::decoderVersion;c[0x80/4]=1;c[0x200/4]=Ingress::RxOff;c[0x204/4]=1;
        c[0x510/4]=Csid::cfgIdle;c[0x548/4]=1;
        v[0]=0x30010000;v[1]=0x7c80011a;v[0xc00/4]=0x30000000;
        v[0x2500/4]=16;v[0x2534/4]=v[0x253c/4]=~0u;
    }
    bool usable(){return valid;}
    bool shut(){return valid && v[0x2500/4]==16 && !v[0x2574/4];}
    unsigned csid(unsigned a){assert(valid && !(a&3) && a<sizeof c);return c[a/4];}
    unsigned vfe(unsigned a){assert(valid && !(a&3) && a<sizeof v);return v[a/4];}
    unsigned wrapper(unsigned a){assert(valid && (a==0 || a==12));return w[a/4];}
    unsigned peer(unsigned a){assert(valid && (a==4 || a==8 || a==16 || a==20));return w[a/4];}
    void pause(){}
    bool put(unsigned &dest,unsigned val){
        assert(shut() && writes<16 && !v[0x2504/4] && !v[0x2508/4] && !(c[0x500/4]&Csid::PathOn));
        if(++writes==fail && !late)return false;
        dest=val;return writes!=fail;
    }
    bool pathWrite(unsigned a,unsigned value){
        assert(Csid::mayWritePath(a,csid(a),value) && csid(0x200)==Ingress::RxOff && w[0]==1);
        return put(c[a/4],value);
    }
    bool geometryWrite(unsigned a,unsigned old,unsigned value){
        assert(Writer::selectable(a) && old==vfe(a) && old!=value && Prepare::format(*this));
        assert(csid(0x200)==Ingress::RxOff && w[0]==1);
        return put(v[a/4],value);
    }
    bool geometryReady(){return Prepare::geometry(*this);}
    bool select(unsigned i,unsigned old,unsigned value){
        assert(i<2 && Prepare::format(*this) && geometryReady());
        auto &reg=i?w[0]:c[0x200/4];
        assert(old==reg && (old^value)==(i?0x100:0x300000));
        return put(reg,value);
    }
    void idle(){
        Port other;
        assert(!memcmp(c,other.c,sizeof c) && !memcmp(w,other.w,sizeof w) && !memcmp(v,other.v,sizeof v));
    }
};
struct Trial {
    Port io;
    Writer::Log w{};
    Csid::Log d{};
    Ingress::Evidence a{};
    Prepare::Result r{};
    Csid::Setup<Port> path{io,d};
    Prepare::Disabled<Port> both{io,path,w,a,r};
    Trial(){assert(!path.snapshot());}
};
int main(){
    {
        Trial t;
        assert(!t.both.prepare() && t.r.step==4 && t.r.readbacks==2 && t.io.writes==8);
        assert(t.both.prepare()<0 && t.r.links==2 && t.r.paths==4 && t.r.geometry==8);
        assert(!t.both.restore() && t.io.writes==16 && t.r.rollback==7);
        assert(t.a.restored==2 && t.d.restored==4 && t.w.restored==8 && t.w.changed==0x53);
        assert(t.both.restore()<0);t.io.idle();
    }
    for(unsigned f=1;f<=16;f++)for(unsigned late=0;late<2;late++){
        Trial t;t.io.fail=f;t.io.late=late;
        int rc=t.both.prepare(),end=t.both.restore();
        assert((f<=8 && rc<0 && !end) || (f>8 && !rc && end<0));
        if(f<=8)t.io.idle();
    }
    for(unsigned i=0;i<Writer::Fields+Csid::Words+8;++i)for(unsigned b=0;b<32;++b){
        Trial t;assert(!t.both.prepare());unsigned &x=i<8?t.io.v[Writer::settings[i].reg/4]:
            i<12?t.io.c[Csid::pathSetup[i-8].offset/4]:t.io.v[Link::FrontIrq[i-12]/4];
        x^=1u<<b;
        assert(!t.both.ready() && t.io.writes==8 && t.both.restore()<0 && t.io.writes==8);
    }
    {
        Trial t;assert(!t.both.prepare());t.io.valid=false;
        assert(!t.both.ready() && t.both.restore()<0 && t.io.writes==8);
    }
    {
        Trial t;t.io.v[0x2500/4]=17;
        assert(t.both.prepare()<0 && !t.io.writes);
    }
    puts("HOST ONLY: disabled RAW10 chain, 32 interrupted writes, 640 drift cases, unavailable owner");
}
