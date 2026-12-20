// SPDX-License-Identifier: BSD-2-Clause-Patent
// Single, serialized IFE worker. The ISR only latches hardware status.
// DMA writes a whole, dedicated mapping. Tail bytes never enter RawView.
#pragma once
#include "K70Imx355Memory.h"
namespace K70Imx {
namespace Memory {
static_assert(MapBytes-Bytes==1536 && !(MapBytes%LevelPage),"whole mapped cache lines only");
struct Window {
    uint8_t *cpu;
    uint64_t size;
    unsigned epoch,index;
    bool wired;
    bool matches(const Mapped &m) const {
        const auto addr=reinterpret_cast<uintptr_t>(cpu);
        return cpu && wired && index<Buffers && size==Alloc && epoch && addr<=UINTPTR_MAX-size &&
               !(addr&(LevelPage-1)) && buffer(m,epoch) && m.iova==base(index);
    }
};
enum class Control:unsigned {Free,Preparing,Posted,Reading,Ready,Quarantine};
struct Ownership {
    Control state;
    unsigned epoch,index,sequence;
    uintptr_t cpu;
    uint64_t iova;
    Completed latched;
    bool same(const Window &w,const Mapped &m)const{
        return w.matches(m) && w.epoch==epoch && w.index==index && iova==m.iova &&
               cpu==reinterpret_cast<uintptr_t>(w.cpu);
    }
    uint8_t mark(unsigned i)const{
        // A private, deterministic tail guard. It starts after the final
        // padded RAW line and cannot be passed to a pixel consumer.
        unsigned mix=(epoch*16777619u)^(index*131u)^(sequence*65537u)^(i*0x79u);
        return uint8_t(0x80|((mix^(mix>>12)^(mix>>21))&127));
    }
    bool tail(const Window &w)const{
        for(unsigned i=Bytes;i<MapBytes;i++)if(w.cpu[i]!=mark(i-Bytes))return false;
        return true;
    }
    void markTail(const Window &w){
        for(unsigned i=Bytes;i<MapBytes;i++)w.cpu[i]=mark(i-Bytes);
    }
    int fail(int rc){state=Control::Quarantine;return rc;}
    template<class Io> bool owned(Io &io,const Window &w,const Mapped &m)const{
        return same(w,m) && io.current(w,m) && same(w,m);
    }
    template<class Io> int transition(Io &io,const Window &w,const Mapped &m,bool toCpu){
        const auto line=io.lineSize();
        if(!w.matches(m) || !io.current(w,m) || !line || line>LevelPage ||
           (line&(line-1)) || !w.matches(m))return -1;
        io.barrier();
        for(uint64_t off=0;off<MapBytes;off+=line){
            if(!(off&0x3ffffu) && !owned(io,w,m)){io.barrier();return -2;}
            io.maintain(w.cpu+off,toCpu);
        }
        io.barrier();
        return owned(io,w,m)?0:-3;
    }
    // Entered after mapping and writer ownership checks, before any doorbell.
    template<class Io> int give(Io &io,const Pipe &p,const Window &w,const Mapped &m){
        if(state!=Control::Free || p.armed || p.stuck || p.epoch!=w.epoch || p.frames==~0u ||
           p.acquired<=unsigned(InitVfeRdi) || w.index!=p.frames%Buffers ||
           !w.matches(m) || p.ring[w.index].iova!=m.iova || !p.allMapped() || !io.current(w,m))return -1;
        state=Control::Preparing;
        epoch=w.epoch;index=w.index;cpu=reinterpret_cast<uintptr_t>(w.cpu);iova=m.iova;sequence=p.frames+1;
        if(!owned(io,w,m))return fail(-2);
        markTail(w);
        if(transition(io,w,m,false) || !p.allMapped() || p.ring[index].iova!=iova ||
           p.epoch!=epoch || sequence!=p.frames+1)return fail(-3);
        state=Control::Posted;return 0;
    }
    // Called only from Pipe after its SOF, EOF, CSID DONE and WM consumed
    // address checks. An error keeps the allocation pinned for the drain path.
    template<class Io> int take(Io &io,const Pipe &p,const Window &w,const Mapped &m){
        if(state!=Control::Posted || !p.live || p.stuck || !same(w,m) || p.epoch!=epoch ||
           p.next!=index || p.armed!=(1u<<index) || p.frames+1!=sequence ||
           p.ring[index].iova!=iova || !p.program.orientationRead || p.edges.sof<=p.last ||
           !ordered({epoch,index,sequence,Bytes,p.edges,p.program.orientation}) ||
           !p.allMapped() || !owned(io,w,m))return fail(-4);
        state=Control::Reading;
        if(transition(io,w,m,true) || !p.allMapped() || p.ring[index].iova!=iova ||
           !owned(io,w,m) || !tail(w))return fail(-5);
        latched={epoch,index,sequence,Bytes,p.edges,p.program.orientation};
        state=Control::Ready;return 0;
    }
    bool readable(const Window &w,const Mapped &m,const Completed &event)const{
        return state==Control::Ready && same(w,m) && event.epoch==epoch && event.index==index &&
               event.sequence==sequence && ordered(event) && ordered(latched) &&
               latched.orientation==event.orientation && latched.times.sof==event.times.sof &&
               latched.times.eof==event.times.eof && latched.times.dma==event.times.dma;
    }
    template<class Io> bool finish(Io &io,const Pipe &p,const Window &w,const Mapped &m,const Completed &event){
        if(!readable(w,m,event) || !p.live || p.armed || p.stuck || p.epoch!=epoch ||
           p.next!=index || p.frames+1!=sequence || !p.allMapped() || !owned(io,w,m) || !tail(w)){
            state=Control::Quarantine;return false;
        }
        *this={};return true;
    }
    // No in-flight or uncertain buffer may be returned to an allocator.
    bool retire(const Pipe &p){
        if(p.live || p.armed || p.stuck || p.acquired>unsigned(InitVfeRdi) || state==Control::Preparing ||
           state==Control::Reading || (epoch && epoch!=p.epoch))return false;
        *this={};return true;
    }
};
#if defined(K70_CAMERA_KERNEL_CACHE) && defined(__aarch64__)
struct Arm64Lines {
    unsigned lineSize()const{
        uint64_t value;
        __asm__ volatile("mrs %0, ctr_el0":"=r"(value));
        return 4u<<((value>>16)&15);
    }
    void barrier()const{__asm__ volatile("dsb sy":::"memory");}
    void maintain(uint8_t *line,bool toCpu)const{
        if(toCpu)__asm__ volatile("dc ivac, %0"::"r"(line):"memory");
        else __asm__ volatile("dc civac, %0"::"r"(line):"memory");
    }
};
#endif
}
}
