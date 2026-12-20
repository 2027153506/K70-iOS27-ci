// SPDX-License-Identifier: BSD-2-Clause-Patent
// A 780 image address is a queue submission. Do not "restore" 0 by posting
// a null destination. Keep exact readbacks of the disabled client's last
// commands until physical shutdown and subsequent translation revocation.
#pragma once
#if defined(K70_RX_CAPTURE)
#include "K70Imx355Memory.h"
#endif
namespace K70Slot2 {
namespace Retired {
#if defined(K70_RX_CAPTURE)
struct Record {
    unsigned mask,address,consumed,stable;
    static bool allowed(unsigned mask,unsigned word){
        if(!mask || (mask&~7u))return false;
        if(!word)return true;
        for(unsigned i=0;i<K70Imx::Memory::Buffers;i++)
            if((mask&(1u<<i)) && (uint64_t(word)<<8)==K70Imx::Memory::base(i))return true;
        return false;
    }
    bool record(unsigned posted,unsigned a,unsigned c){
        if(stable>=3 || !allowed(posted,a) || !allowed(posted,c) ||
           (stable && (mask!=posted || a!=address || c!=consumed)))return false;
        mask=posted;address=a;consumed=c;++stable;
        return true;
    }
};
static Record wmEnd;
inline bool address(unsigned actual){
    return wmEnd.stable==3?actual==wmEnd.address:!actual;
}
inline bool consumed(unsigned actual){
    return wmEnd.stable==3?actual==wmEnd.consumed:!actual;
}
#else
inline bool address(unsigned actual){return !actual;}
inline bool consumed(unsigned actual){return !actual;}
#endif
}
}
