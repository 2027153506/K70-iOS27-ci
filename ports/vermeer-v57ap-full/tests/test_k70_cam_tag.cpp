// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only metadata cases, never consumed by device trials.
#include "K70CameraFrameTag.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2::FrameTag;
int main(){
    Tag a{0,0,1},b{0,0,1};
    assert(match(a,b)==Pair::Disabled);
    assert(match(a,{})==Pair::Missing);
    unsigned n=0;
    for(unsigned i=1;i<=65535;i++){
        a.header=i;b.header=i==65535?1:i+1;
        assert(match(a,b)==Pair::Adjacent);
        assert(match(a,a)==Pair::Other);
        assert(match(a,{0,0,1})==Pair::Other);
        assert(match(a,{i+2,0,1})!=Pair::Adjacent);
        assert(match(a,{b.header,~0u,1})==Pair::Missing);
        assert(match(a,{b.header,0,2})==Pair::Missing);
        for(unsigned j=16;j<32;j++){
            assert(match(a,{b.header|(1u<<j),0,1})==Pair::Missing);
            ++n;
        }
    }
    std::printf("host CSI short tags: 65535 consecutive pairs, %u foreign or reserved bits rejected\n",n);
}
