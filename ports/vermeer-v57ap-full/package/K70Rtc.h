// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
namespace K70Rtc {
// The calibration expires and must be regenerated if power is lost or SDAM is updated.
inline uint64_t initial(unsigned count,unsigned sdam,uint64_t current,unsigned seen,unsigned delta){
    if(sdam || !seen || !delta || count<seen || count-seen>86400 || current>3600)return 0;
    uint64_t result=uint64_t(count)+delta;
    if(result<1704067200 || result>0x7fffffffu)return 0;
    return result;
}
}
