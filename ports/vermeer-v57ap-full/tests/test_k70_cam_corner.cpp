// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host state-machine test only. No phone, clock or PMIC attached.
#include "K70CameraCorner.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
struct Host {
    QcomRpmhResource db[4];
    unsigned now[4]={0,0,3,4},count=0,writes=0,fail=0,bad=0,order=0;
    bool held=true,off=true,issued=false;
    Host(){
        for(unsigned i=0;i<4;i++)db[i]={Arc::ids[i],{0,16,48,64,128,192,256,384},8};
    }
    bool exclusive(){return held;}
    bool parked(){return off;}
    const QcomRpmhResource &table(unsigned i){assert(i<4);return db[i];}
    bool observe(unsigned i,unsigned &out){
        assert(held && i<4);
        out=now[i];return ++count!=fail;
    }
    bool place(unsigned i,Arc::Line &x,bool release){
        assert(i<2 && held && off);
        assert(!release?(x.requested>x.previous && x.previous==now[i] && x.minimum==x.requested):
            (x.vote.issued && x.changed && x.requested==now[i]));
        auto &p=release?x.drop:x.vote;
        bool miss=++writes==bad;
        if(!miss || issued){
            ++p.issued;now[i]=release?x.previous:x.requested;
            order=order*10+1+i+2*unsigned(release);
        }
        p.rc=miss?-7:0;p.clean=1;
        return !miss;
    }
};
int main(){
    using Lease=Arc::ClockLease<Host>;
    for(unsigned a=0;a<8;a++)for(unsigned b=0;b<8;b++){
        Host h;h.now[0]=a;h.now[1]=b;
        Arc::Summary s={};Lease u={h,s};
        assert(!u.start() && s.ready && u.check());
        assert(h.now[0]==(a>3?a:3) && h.now[1]==(b>5?b:5) && h.now[2]==3 && h.now[3]==4);
        assert(!u.change(4) && !u.undo(4));
        assert(!u.stop() && s.released && !s.ready && !s.stranded && !u.check());
        assert(a==h.now[0] && b==h.now[1]);
        assert(h.writes==2u*((a<3)+(b<5)));
        if(a<3 && b<5)assert(h.order==2134);
    }
    for(unsigned step=0;step<7;step++){
        Host h;Arc::Summary s={};Lease u={h,s};
        if(!step)h.held=false;
        if(step==1)h.off=false;
        if(step==2)h.now[2]=2;
        if(step==3)h.now[1]=8;
        if(step==4)h.db[1].level_count=5;
        if(step==5)h.db[0].address^=1;
        if(step==6)h.now[3]=2;
        assert(u.start() && !s.ready && !h.writes);
    }
    for(unsigned k=1;k<=4;k++)for(unsigned j=0;j<2;j++){
        Host h;Arc::Summary s={};Lease u={h,s};h.bad=k;h.issued=j;
        int rc=u.start();int close=u.stop();
        if(k<=2)assert(rc && !close && !h.now[0] && !h.now[1]);
        else assert(!rc && close && !s.released && s.stranded);
    }
    for(unsigned k=1;k<27;k++){
        Host h;Arc::Summary s={};Lease u={h,s};h.fail=k;
        int rc=u.start();int close=u.stop();
        if(k<=h.count)assert(rc || close);
        if(!close)assert(!h.now[0] && !h.now[1]);
    }
    {
        Host h;Arc::Summary s={};Lease u={h,s};
        assert(!u.start());
        h.now[0]=s.line[0].previous;
        assert(u.stop()==-10 && s.stranded==3 && h.writes==2 && !s.released);
        assert(s.line[0].changed && !s.line[0].restored && !s.line[0].drop.issued);
    }
    for(unsigned k=0;k<3;k++){
        Host h;Arc::Summary s={};Lease u={h,s};
        assert(!u.start());
        if(!k)h.now[0]=7;
        if(k==1)h.off=false;
        if(k==2)h.held=false;
        assert(u.stop() && h.writes==2 && s.stranded==3 && !s.released);
    }
    puts("host camera votes: 64 floors, TCS failures, lost replies, changed owners, reverse order, no CX/MX writes");
}
