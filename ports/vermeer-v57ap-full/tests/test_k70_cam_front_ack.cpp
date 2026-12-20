// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraFrontAck.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
using namespace K70Slot2::FrontAck;
struct Model {
    unsigned v;int bad=0;unsigned n=0,w=0;
    bool halted(){return bad!=1 && !(bad==7 && n>=1);}
    bool ownsPosted(){return bad!=2;}
    unsigned read(unsigned r){assert(r==Status);return v;}
    void pause(){if(++n==1 && bad==3)v^=Begin;}
    bool clear(unsigned bits){assert(bits==v && !(bits&~Both) && !w);++w;return bad!=4;}
    bool commit(){assert(w==1);++w;if(bad!=6)v=0;return bad!=5;}
};
int main(){
    for(unsigned bits:{0u,Begin,End,Both}){
        Model p{bits};Log s{};
        assert(!retire(p,s) && !p.v && p.w==(bits?2u:0u));
        if(bits)assert(retire(p,s) && p.w==2);
    }
    for(unsigned b=0;b<32;b++){
        if((1u<<b)&Both)continue;
        Model p{Both|(1u<<b)};Log s{};
        assert(retire(p,s) && !p.w);
    }
    for(int i=1;i<=7;i++){
        Model p{Both,i};Log s{};
        assert(retire(p,s));
        if(i<=3 || i==7)assert(!p.w);
    }
    std::puts("host front W1C: four subsets, 30 foreign bits and seven failures");
}
