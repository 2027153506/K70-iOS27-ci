// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraMedia.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
int main(){
    using K70Slot2::VideoState;
    volatile int32_t p[24]={};
    p[0]=6;p[2]=0x24000106;p[5]=1;
    assert(VideoState::read(p).cold() && !VideoState::read(p).running());
    p[14]=7;
    assert(!VideoState::read(p).cold() && !VideoState::read(p).running());
    p[5]=2;p[3]=1;
    assert(!VideoState::read(p).running());
    p[3]=2;
    assert(VideoState::read(p).running());
    for(int i:{0,1,2,3,5,6,7,10,11,12,13,14}){
        const int32_t v=p[i];p[i]=i==3?1:v^1;
        assert(!VideoState::read(p).running());
        p[i]=v;
    }
    std::puts("HOST ONLY: passive Iris state, incomplete init and twelve disqualifying observations");
}
