// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bridge between wired kernel descriptors and the RDI worker. The gate
// checks both the active capture request and the hardware drain state.
// Do not do memory descriptor calls under the platform register lock.
#pragma once
#include "K70CameraBuffers.h"
#include "K70CameraTransfer.h"
namespace K70Imx {
namespace Memory {
template<class Pool,class Owner,class Gate,class Lines>
struct WirePort:Lines {
    Pool &pool;
    Binding &binding;
    Owner &owner;
    Gate &gate;
    bool permitted(unsigned gen){
        return gen && gate.foreground(gen) && gate.cameraAccess(gen) && gate.exclusive(gen) &&
               gate.worker(gen) && !gate.inInterrupt() && !gate.platformLocked() && pool.retain &&
               binding.valid && binding.generation==gen && !binding.revoked &&
               pool.ranges.ready() && pool.ranges.entries==binding.checked;
    }
    bool drained(unsigned gen){
        return gen && gate.worker(gen) && !gate.inInterrupt() && !gate.platformLocked() &&
               gate.drained(gen) && !owner.ownsWriter(gen);
    }
    bool mapping(unsigned gen,unsigned i,Mapped &m,DmaLease &l){
        m={};l={};
        if(!permitted(gen) || i>=Buffers)return false;
        Mapped out={};DmaLease rights={};
        if(!binding.read(owner,gen,i,out,rights) || !permitted(gen) || !translationHeld(rights,gen) ||
           !buffer(out,gen) || out.iova!=base(i))return false;
        m=out;l=rights;return true;
    }
    bool valid(const Window &w,const Mapped &m){
        if(!w.matches(m) || !permitted(w.epoch) || !owner.held(w.epoch) || !owner.ownsWriter(w.epoch))return false;
        const auto &wire=pool.frame[w.index];
        return wire.mem && wire.wired && wire.cpu==w.cpu &&
               binding.slots[w.index].iova==m.iova && buffer(binding.slots[w.index],w.epoch) &&
               owner.held(w.epoch) && permitted(w.epoch);
    }
    bool window(unsigned gen,unsigned i,Window &w){
        w={};
        if(!permitted(gen) || i>=Buffers || !owner.held(gen) || !owner.ownsWriter(gen))return false;
        uintptr_t starts[Buffers]={};
        for(unsigned j=0;j<Buffers;j++){
            const auto &wire=pool.frame[j];
            if(!wire.mem || !wire.wired || !wire.cpu || wire.mem->getLength()!=Alloc ||
               wire.mem->getBytesNoCopy()!=wire.cpu)return false;
            const auto start=reinterpret_cast<uintptr_t>(wire.cpu);
            if(start&(LevelPage-1) || start>UINTPTR_MAX-Alloc)return false;
            for(unsigned k=0;k<j;k++)if(start<starts[k]+Alloc && starts[k]<start+Alloc)return false;
            starts[j]=start;
        }
        Window view={static_cast<uint8_t*>(pool.frame[i].cpu),Alloc,gen,i,true};
        if(!valid(view,binding.slots[i]))return false;
        w=view;return true;
    }
};
}
}
