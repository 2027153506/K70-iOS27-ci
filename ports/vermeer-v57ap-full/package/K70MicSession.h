// SPDX-License-Identifier: BSD-2-Clause-Patent
// No input graph start or buffer submission at boot. Only the audio
// worker may mutate the session. It rechecks HAL intent before unmuting.
#pragma once
#include <stdint.h>
namespace K70Mic {
// The HAL stop and start requests can be adjacent. Never acknowledge the
// new start from a prior graph's state bit or accept a prior completion.
struct Intent {
    uint32_t request=0,busy=0,ready=0,broken=0;
    uint32_t current()const{return __atomic_load_n(&request,__ATOMIC_ACQUIRE);}
    bool wanted(uint32_t id)const{return (id&1u) && id==current();}
    bool idle()const{return !__atomic_load_n(&busy,__ATOMIC_ACQUIRE);}
    bool healthy()const{return !__atomic_load_n(&broken,__ATOMIC_ACQUIRE);}
    uint32_t begin(){
        auto value=current();
        if((value&1u) || value==0xfffffffeu || !idle() || !healthy())return 0;
        return __atomic_compare_exchange_n(&request,&value,value+1u,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)?value+1u:0;
    }
    bool cancel(uint32_t id){
        return (id&1u) && __atomic_compare_exchange_n(&request,&id,id+1u,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
    }
    // claim/publish/finish are serialized on the audio worker.
    uint32_t claim(){
        const auto id=current();
        if(!(id&1u) || !idle() || !healthy())return 0;
        __atomic_store_n(&busy,id,__ATOMIC_RELEASE);
        if(wanted(id))return id;
        __atomic_store_n(&busy,0u,__ATOMIC_RELEASE);return 0;
    }
    bool publish(uint32_t id){
        if(!wanted(id) || __atomic_load_n(&busy,__ATOMIC_ACQUIRE)!=id)return false;
        __atomic_store_n(&ready,id,__ATOMIC_RELEASE);
        return wanted(id);
    }
    bool started(uint32_t id)const{
        return __atomic_load_n(&ready,__ATOMIC_ACQUIRE)==id && wanted(id);
    }
    void finish(uint32_t id,bool closed){
        if(!id || __atomic_load_n(&busy,__ATOMIC_ACQUIRE)!=id)return;
        if(!closed)__atomic_store_n(&broken,1u,__ATOMIC_RELEASE);
        (void)cancel(id);
        __atomic_store_n(&ready,0u,__ATOMIC_RELEASE);
        __atomic_store_n(&busy,0u,__ATOMIC_RELEASE);
    }
};
struct Session {
    uint32_t live=0;
    bool recording=false,blocked=false;
    template<class Io> bool stop(Io &io){
        recording=false;
        bool ok=io.mute(true);
        for(unsigned i=2;i>0;i--){
            const unsigned bit=1u<<(i-1);
            if(!(live&bit))continue;
            if(io.stop(i-1))live&=~bit;
            else ok=false;
        }
        if(!ok || live)blocked=true;
        return !blocked;
    }
    template<class Io> bool start(Io &io){
        if(blocked || live || recording || !io.wanted())return false;
        if(!io.mute(true)){blocked=true;return false;}
        for(unsigned i=0;i<2;i++){
            if(!io.wanted() || !io.prepare(i))return false;
        }
        for(unsigned i=0;i<2;i++){
            if(!io.wanted()){stop(io);return false;}
            // A lost acknowledgement does not prove the graph is stopped.
            live|=1u<<i;
            if(!io.start(i)){stop(io);return false;}
        }
        if(!io.wanted() || !io.mute(false) || !io.wanted()){stop(io);return false;}
        recording=true;
        return true;
    }
    bool accepts(bool wanted)const{return recording && live==3 && wanted && !blocked;}
};
// Check the response against the outstanding buffer, not an address
// wrapped modulo the ring. The worker keeps sequence numbers across starts.
struct Outstanding {
    uint32_t mask=0,tokens[8]={};
    bool issue(uint32_t n){
        const unsigned j=n%8,bit=1u<<j;
        if(mask&bit)return false;
        tokens[j]=n;mask|=bit;return true;
    }
    bool retire(uint32_t n){
        unsigned j=n%8,bit=1u<<j;
        if(!(mask&bit) || tokens[j]!=n)return false;
        mask&=~bit;return true;
    }
};
inline bool validReply(uint64_t base,uint32_t period,uint32_t token,uint64_t address,
                       uint32_t bytes,uint32_t offset,uint32_t status){
    if(!base || !period || (period&1) || status || (offset&1) || (bytes&1) ||
       offset>=period || bytes>period-offset || base>~uint64_t(0)-uint64_t(period)*8)return false;
    return address==base+uint64_t(token%8)*period;
}
inline bool usable(uint64_t base,uint32_t period,uint32_t token,uint64_t address,
                   uint32_t bytes,uint32_t offset,uint32_t status){
    return bytes && validReply(base,period,token,address,bytes,offset,status);
}
struct Progress {
    unsigned empty=0;
    bool advance(uint32_t bytes){
        if(bytes){empty=0;return true;}
        return ++empty<=3;
    }
};
}
