// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraMargin.h"
#include <cassert>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <initializer_list>
using namespace K70Slot2::Margin;
struct Track {
    unsigned n,target,after,quit;
    bool healthy(){return n<quit;}
    unsigned size(){return n>=after?target:target-1;}
    void wait(unsigned us){assert(us==20);++n;}
};
int main(){
    for(unsigned age=0;age<=2000;age++)assert(timely(age)==(age>=1 && age<=1000));
    for(unsigned n=0;n<=500;n++)for(unsigned want:{2u,4u}){
        Track t{0,want,n,501},bad{0,want,501,n};
        assert(awaitDone(t,want)==(n>360?360:n));
        assert(awaitDone(bad,want)==(n>360?360:n));
        assert(!awaitDone(t,want-1));
    }
    Cancel exact{7,3,2,1,0,800,3,2,1,7001,1,1,1,1,0,0};
    assert(exact.known());
    unsigned invalid=0;
    for(unsigned i=0;i<sizeof(Cancel)/sizeof(unsigned);i++)for(unsigned x:{0u,1u,2u,3u,4u,7u,8u,~0u}){
        auto v=exact;std::memcpy(reinterpret_cast<char*>(&v)+i*sizeof x,&x,sizeof x);
        if(!std::memcmp(&v,&exact,sizeof v))continue;
        if((i==5 && timely(x)) || (i==7 && x==1))assert(v.known());
        else {assert(!v.known());++invalid;}
    }
    exact.issued=1709;assert(!exact.known() && !timely(exact.issued));
    std::printf("host margin: 2001 issue ages, 1002 bounded waits, %u inconsistent states rejected\n",invalid);
}
