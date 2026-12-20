// SPDX-License-Identifier: BSD-2-Clause-Patent
// Worker-only, one generation of exclusive WM23 ownership. Buffer resolution
// happens under the translation lock. Cache operations happen without it.
// Returning a posted mapping to CPU access requires separate drain evidence.
#pragma once
#include "K70CameraCache.h"
#include "K70CameraBuffers.h"
namespace K70Slot2 {
namespace DmaWindow {
namespace M=K70Imx::Memory;
struct Log {
    unsigned gen,step,views,line,toDevice,toCpu,released,guarded,posted,completed,retired;
    int rc,close;
};
template<class IO> struct Session {
    IO &io; Log &s;
    K70Imx::Mapped spans[M::Buffers]{};
    M::Window windows[M::Buffers]{};
    M::Ownership slots[M::Buffers]{};
    bool live=false;
    bool held(unsigned g){return g && g==s.gen && live && io.held(g);}
    bool ownsWriter(unsigned g){return held(g) && io.owns(g);}
    bool same(unsigned i){
        return i<M::Buffers && ownsWriter(s.gen) && windows[i].matches(spans[i]) &&
            windows[i].index==i && windows[i].epoch==s.gen && io.same(windows[i],spans[i]);
    }
    int begin(unsigned g,M::Binding &b){
        if(!g || live || s.gen || s.step || s.released || !io.held(g) ||
           !b.valid || b.revoked || b.generation!=g || b.mask!=7 || b.checks!=6 ||
           !io.acquire(g))return -1;
        s.gen=g;s.step=1;live=true;
        if(!ownsWriter(g))return -2;
        for(unsigned i=0;i<M::Buffers;i++){
            K70Imx::DmaLease grant{};
            if(!b.read(*this,g,i,spans[i],grant) || !K70Imx::validLease(grant,g) ||
               !io.view(g,i,windows[i]) || !same(i))return -3;
            auto addr=reinterpret_cast<uintptr_t>(windows[i].cpu);
            for(unsigned j=0;j<i;j++){
                auto other=reinterpret_cast<uintptr_t>(windows[j].cpu);
                if(addr<other+K70Imx::Alloc && other<addr+K70Imx::Alloc)return -4;
            }
            ++s.views;
        }
        s.line=io.lineSize();
        if(!s.line || (s.line&(s.line-1)) || s.line>M::LevelPage || b.checks!=9)return -5;
        s.step=2;return 0;
    }
    int prepare(unsigned i,unsigned seq){
        if(s.step!=2 || !seq || i!=(seq-1)%M::Buffers || !same(i) ||
           !io.safeForCpu(s.gen,i) || slots[i].state!=M::Control::Free)return -6;
        auto &slot=slots[i];auto &w=windows[i];auto &m=spans[i];
        slot.state=M::Control::Preparing;
        slot.epoch=w.epoch;slot.index=i;slot.sequence=seq;slot.iova=m.iova;
        slot.cpu=reinterpret_cast<uintptr_t>(w.cpu);
        if(!io.change(slot,w,m,false) || !same(i) || !io.safeForCpu(s.gen,i))return slot.fail(-7);
        ++s.toDevice;
        slot.state=M::Control::Posted;
        return 0;
    }
    // Resolve without mutating the submission mask. A late cancellation
    // before the MMIO store must not leave a nonexistent posted slot.
    bool prepared(unsigned i,unsigned seq,unsigned &word){
        word=0;
        if(!seq || s.step!=2 || !same(i) || slots[i].state!=M::Control::Posted ||
           slots[i].sequence!=seq || !slots[i].same(windows[i],spans[i]) ||
           (s.posted&(1u<<i)))return false;
        word=unsigned(spans[i].iova>>8);
        return word && (uint64_t(word)<<8)==M::base(i);
    }
    bool candidate(unsigned i,unsigned seq,unsigned &word){
        unsigned candidateWord=0;word=0;
        if(!prepared(i,seq,candidateWord) || !io.ready(s.gen,i))return false;
        word=candidateWord;
        return true;
    }
    bool destination(unsigned i,unsigned seq,unsigned &word){
        if(!candidate(i,seq,word))return false;
        s.posted|=1u<<i;
        return true;
    }
    // A cache round trip in standby does NOT issue a completion or count a
    // frame. A real transfer must be quiescent and independently accounted.
    int recover(unsigned i){
        if(s.step!=2 || !same(i) || slots[i].state!=M::Control::Posted ||
           !io.safeForCpu(s.gen,i))return -8;
        auto &slot=slots[i];auto &w=windows[i];auto &m=spans[i];
        if(s.posted&(1u<<i)){
            if(!io.drained(s.gen,i,m))return -9;
            s.completed|=1u<<i;
        }
        slot.state=M::Control::Reading;
        if(!io.change(slot,w,m,true) || !same(i) || !io.safeForCpu(s.gen,i))return slot.fail(-10);
        ++s.toCpu;
        if(!slot.tail(w))return slot.fail(-11);
        ++s.guarded;
        slot.state=M::Control::Ready;
        return 0;
    }
    int end(){
        if(!live || s.step<1 || s.step>2 || s.posted!=s.completed || !ownsWriter(s.gen))return -12;
        for(unsigned i=0;i<M::Buffers;i++){
            if(!io.safeForCpu(s.gen,i))return -13;
            if(slots[i].state==M::Control::Ready){
                if(!same(i) || !slots[i].tail(windows[i]))return -14;
                ++s.retired;
            }else if((s.posted&(1u<<i)) || slots[i].state==M::Control::Posted)return -15;
        }
        if(!io.release(s.gen))return -16;
        live=false;s.released=1;s.step=3;return 0;
    }
};
}
}
