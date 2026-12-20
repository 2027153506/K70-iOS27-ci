// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "K70CameraPhy.h"
#include <cassert>
namespace K70Slot2 {
struct CameraClockHarness {
    unsigned v[0x20000/4]={},calls=0,drop=0;
    bool receiver=false;
    explicit CameraClockHarness(bool csid=false):receiver(csid){
        v[Top/4]=0xf822f800;v[TopCfg/4]=0x4070000;
        v[Front::bank/4]=0x22f801;v[Front::bank/4+1]=0x4088000;
        for(auto x:Rx::peer)v[x/4]=ClkOff;
        for(auto x:Rx::root)v[x/4]=ClkOff;
        for(auto x:Rx::branch)v[x/4]=ClkOff;
        v[Branch[2]/4]=1;
        if(receiver){
            v[Front::bank/4]=0xf822f800;v[Front::bank/4+1]=0x4070000;
            v[0x13ca8/4]=v[0x13dd4/4]=ClkOff;
            v[0x1101c/4]=v[0x1128c/4]=v[0x11144/4]=v[0x11150/4]=1;
        }
    }
    unsigned cc(unsigned x)const{assert(!(x&3) && x<sizeof v);return v[x/4];}
    void wait(){}
    void set(unsigned x,unsigned y){
        if(++calls==drop)return;
        for(unsigned i=0;i<2;i++){
            const unsigned q=receiver?(i?0x11290:0x13ca8):Rx::root[i];
            const unsigned w=receiver?(i?0x15ab4:0x13dd4):Rx::branch[i];
            if(x==q+4){assert(y<=1 && cc(w)==ClkOff);v[x/4]=y;return;}
            if(x==q){assert(y==(ClkOff|1) && cc(w)==ClkOff);return;}
            if(x==w){
                assert(cc(q+4)==1);
                v[x/4]=y&1?1:ClkOff;v[q/4]=y&1?0:ClkOff;return;
            }
        }
        assert(false);
    }
};
}
