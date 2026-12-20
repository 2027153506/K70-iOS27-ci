// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraWmGate.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2::WmGate;
struct Fake {
    int bad;
    unsigned v=Cold,stores=0,waits=0;
    unsigned cfg(){return v;}
    void pause(){++waits;}
    bool held(){return bad!=1 && !(bad==8 && stores==1);}
    bool inactive(){return bad!=2 && !(bad==6 && waits==1) && !(bad==9 && stores==1);}
    bool prepared(){return bad!=3;}
    bool update(unsigned from,unsigned to){
        assert(from==v && ((from==Cold && to==Run) || (from==Run && !to) || (!from && to==Cold)));
        ++stores;
        if((bad==4 && stores==1) || (bad==7 && stores==2) || (bad==10 && stores==3))return false;
        v=to;return !(bad==5 && stores==1);
    }
};
int main(){
    for(int i=0;i<=10;i++){
        Fake f{i};Log s{};Qualify<Fake> q{f,s};
        s.rc=q.start();s.close=q.stop();
        if(!i)assert(!s.rc && !s.close && s.issued==7 && s.matched==7 && s.seen==31 &&
              s.idle==5 && s.restored && f.v==Cold && f.stores==3);
        else assert(s.rc || s.close);
        if(i>=1 && i<=3)assert(!f.stores && f.v==Cold);
        if(i>=4 && i<=6)assert(f.v==Cold && s.restored);
        if(i==8)assert(f.stores==1 && !s.restored && s.close);
        if(i==9)assert(f.v==Cold && s.restored && s.rc);
        if(i==7 || i==10)assert(s.close && !s.restored);
        auto old=f.stores;
        assert(q.start() && f.stores==old);
    }
    std::puts("host WM23: five gate reads, ten refused states");
}
