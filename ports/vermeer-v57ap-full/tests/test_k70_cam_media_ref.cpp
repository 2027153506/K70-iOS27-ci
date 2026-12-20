// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraMediaRef.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2::MediaRef;
struct Core {
    bool powered=true,suspended=false;
    unsigned usage=0, recoveries=0;
    int last_error=0;
    uint64_t last_busy_ms=500;
};
struct Port {
    using Handle=Core*;
    Core a,b;
    Handle h=&a;
    uint64_t time=600,delayValue=1500;
    bool state=true,receipt=true,denied=false,in=false,late=false,breakAck=false,stall=false;
    unsigned gets=0,puts=0,expired=0;
    template<class Fn> int locked(Fn f){
        assert(!in);in=true;
        int rc=f(h);
        in=false;
        return rc;
    }
    bool ready(Core *v){assert(in && v==h);return state;}
    bool ack(){assert(in);return receipt;}
    unsigned delay(){return unsigned(delayValue);}
    uint64_t now(){return time;}
    int get(Core *v){
        assert(in && v==h && !v->suspended && v->powered && v->usage==0);
        if(denied)return -1;
        ++gets;++v->usage;
        if(breakAck)receipt=false;
        return 0;
    }
    void put(Core *v){
        assert(in && v==h && v->usage>0);
        ++puts;--v->usage;
        v->last_busy_ms=time;
    }
    void pause(unsigned n){
        assert(!in && !late && n>0 && n<=delay()+30);
        if(!stall)time+=n;
        if(time>=a.last_busy_ms+delay()){
            ++expired;
            if(!a.usage)a.suspended=true;
        }
    }
};
struct Case {
    Port p;
    Report r{};
    Hold<Port> k{p,r};
};
int main(){
    for(unsigned i=0;i<13;i++){
        Case x;auto &p=x.p;
        switch(i){
          case 0:p.h=nullptr;break;
          case 1:p.a.powered=false;break;
          case 2:p.a.suspended=true;break;
          case 3:p.a.recoveries=1;break;
          case 4:p.receipt=false;break;
          case 5:p.a.usage=1;break;
          case 6:p.a.last_error=-1;break;
          case 7:p.state=false;break;
          case 8:p.time=2000;break;
          case 9:p.time=499;break;
          case 10:p.denied=true;break;
          case 11:p.delayValue=0;break;
          case 12:p.time=p.a.last_busy_ms=UINT64_MAX-20;break;
        }
        assert(x.k.take()<0 && !x.k.cover() && x.k.drop()<0);
        assert(!p.gets && !p.puts);
    }
    for(unsigned i=0;i<10;i++){
        Case x;auto &p=x.p;
        p.breakAck=i==0;
        int a=x.k.take();
        assert((i==0)==(a<0));
        x.r.rc=a;
        assert(x.k.take()<0);
        switch(i){
          case 0:break;
          case 1:p.a.powered=false;break;
          case 2:++p.a.recoveries;break;
          case 3:p.a.suspended=true;break;
          case 4:++p.a.last_busy_ms;break;
          case 5:p.time=450;break;
          case 6:++p.a.usage;break;
          case 7:p.h=&p.b;break;
          case 8:p.a.usage=0;break;
          case 9:p.a.last_error=-1;break;
        }
        assert(x.k.drop()<0 && !x.r.crossed);
        assert(x.k.drop()<0 && p.puts==unsigned(i!=7 && i!=8) && !p.b.usage);
    }
    for(unsigned i=0;i<=1600;i++){
        Case x;auto &p=x.p;
        assert(!x.k.take());
        p.time+=i;
        assert(x.k.cover() && !p.a.suspended && p.a.usage==1);
        assert((i>=1430 || p.expired==1) && !x.k.drop());
        assert(!p.in && x.r.crossed && p.gets==1 && p.puts==1 && !p.a.usage);
        assert(!x.k.cover() && x.k.drop()<0 && x.k.take()<0);
        p.pause(1500);
        assert(p.a.suspended && p.puts==1);
    }
    Case y;
    assert(!y.k.take());y.p.stall=true;
    assert(!y.k.cover() && !y.k.drop() && !y.r.crossed);
    puts("runtime owner: 13 denied takes, 10 broken holds, 1601 timings, early wake rejected");
}
