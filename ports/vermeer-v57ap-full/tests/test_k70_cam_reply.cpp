// SPDX-License-Identifier: BSD-2-Clause-Patent
// Protocol checks only. No device or media access.
#define K70_IRIS_REPLY 1
#include "K70CameraWake.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
int main(){
    char good[128]="14:video-firmware.3.1-abc",plain[128]="video-firmware.3";
    char bad[128]="foo:video-firmware.3",empty[128]={};
    assert(K70Iris::version(good) && K70Iris::version(plain) && !K70Iris::version(empty) && !K70Iris::version(bad));
    for(auto &c:good)if(!c)c='z';
    assert(!K70Iris::version(good));
    volatile int32_t s[24]={6,0,0x24000106,0,0,1};
    assert(VideoState::read(s).cold() && !VideoState::read(s).running());
    int accepted=0;
    s[5]=2;s[14]=7;
    for(int i=0;i<512;i++){
        K70Iris::Protocol t;
        t.begin(i&1);t.response(i&2);t.finish(i&4);
        int irq=(i&8)?1:2;
        int worker=(i&16)?irq:0;
        s[3]=irq;s[4]=worker;
        int state=t.flags(i&32,i&64,!(i&128),irq,worker,false,i&256);
        K70Iris::publish(s,state,irq,worker,0);
        bool ok=VideoState::read(s).running();
        assert(ok==((i|8)==511));
        if(ok){
            ++accepted;assert(Wake::owner(VideoState::read(s),7,0,0));
            assert(!Wake::owner(VideoState::read(s),3,0,0) && !Wake::owner(VideoState::read(s),7,1,0));
            for(unsigned k=0;k<24;k++){
                if(k==16 || k==23)continue;
                int prior=s[k];s[k]=prior^8;
                assert(!VideoState::read(s).running());s[k]=prior;
            }
            int seq=s[23];s[23]=-1;assert(!VideoState::read(s).running());s[23]=seq;
            K70Iris::publish(s,t.flags(1,1,0,irq,worker,1,1),irq,worker,1);
            assert(!VideoState::read(s).running());
        }
    }
    assert(accepted==2);
    std::puts("HOST ONLY: two complete replies with 1 or 2 interrupts, 510 incomplete combinations rejected");
}
