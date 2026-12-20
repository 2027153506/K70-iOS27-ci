// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read only measured physical configuration rows supplied by the host check.
// No HID injection, generated samples, sensor replay or device access.
#include "K70MotionReport.h"
#include <cassert>
#include <cstdio>
#include <cinttypes>
#include <climits>
#include <initializer_list>
int main() {
    using K70Motion::configuredInterval;
    for (int32_t bad : {INT_MIN, -1, 0, 1000000001, INT_MAX}) {
        for (unsigned i=0;i<7;++i)assert(!configuredInterval(i,bad));
    }
    for (unsigned i : {2u,3u,4u,6u,UINT_MAX})
        assert(!configuredInterval(i,30000));
    assert(configuredInterval(0,1)==1000000000);
    assert(configuredInterval(1,1000000000)==1);
    unsigned slot=0,seen=0,rows=0;
    int32_t milli=0;
    while(std::scanf("%u %" SCNd32, &slot,&milli)==2) {
        assert(slot<5 && milli>=0);
        const auto usec=configuredInterval(slot,milli);
        if(slot<2){
            assert(usec && milli);
            int64_t err=static_cast<int64_t>(milli)*usec-1000000000;
            assert(err*2>=-milli && err*2<=milli);
            if(slot==0)assert(configuredInterval(5,milli)==usec);
        }else assert(!usec);
        seen|=1u<<slot; ++rows;
    }
    assert(std::feof(stdin) && seen==31 && rows>=5);
    std::printf("HOST ONLY: %u recorded config rows checked, sources accel and gyro only\n",rows);
}
