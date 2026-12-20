// SPDX-License-Identifier: BSD-2-Clause-Patent
// GLINK consumes OPEN even if no client has been registered. Register the
// shared transport before the DSP starts, with no RPCs or PD start here.
#pragma once
#include <stdint.h>
namespace K70Rpc {
template<class Channel,class Register>
Channel *reserve(Channel *&saved,uint32_t &claim,Register add){
    Channel *ch=__atomic_load_n(&saved,__ATOMIC_ACQUIRE);
    if(ch || __atomic_exchange_n(&claim,1u,__ATOMIC_ACQ_REL))return ch;
    ch=__atomic_load_n(&saved,__ATOMIC_ACQUIRE);
    if(!ch){
        ch=add();
        if(ch)__atomic_store_n(&saved,ch,__ATOMIC_RELEASE);
    }
    __atomic_store_n(&claim,0u,__ATOMIC_RELEASE);
    return ch;
}
}
