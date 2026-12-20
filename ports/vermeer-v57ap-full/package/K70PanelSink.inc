// SPDX-License-Identifier: BSD-2-Clause-Patent
// Observation-only variant. The USB reader exports pages only after freeze.
// The same generation samples the actual display loop and successful HIDs.
#include "K70PanelTrace.h"
namespace K70Panel {
static Store record;
static uint32_t enabled,guard,collisions,cursor;
static uint64_t latestHid;
static inline uint64_t usFromTicks(uint64_t t){
    uint64_t ns=0;absolutetime_to_nanoseconds(t,&ns);return ns/1000;
}
static bool take(){return !__atomic_exchange_n(&guard,1u,__ATOMIC_ACQUIRE);}
static void leave(){__atomic_store_n(&guard,0u,__ATOMIC_RELEASE);}
static void install(){
    if(__atomic_load_n(&enabled,__ATOMIC_ACQUIRE))return;
    Row *rows=static_cast<Row*>(IOMallocData(sizeof(Row)*Capacity));
    if(!rows)return;
    if(!take()){IOFreeData(rows,sizeof(Row)*Capacity);return;}
    if(record.rows){leave();IOFreeData(rows,sizeof(Row)*Capacity);return;}
    // No allocator touch on the swap/IRQ path. Never expose old memory.
    memset(rows,0,sizeof(Row)*Capacity);
    record.rows=rows;record.capacity=Capacity;
    __atomic_store_n(&enabled,1u,__ATOMIC_RELEASE);
    leave();
}
static void begin(unsigned epoch){
    if(!take())return;
    cursor=0;
    __atomic_store_n(&collisions,0u,__ATOMIC_RELAXED);
    const uint64_t start=usFromTicks(mach_absolute_time());
    const bool started=record.start(epoch,start);
    if(!started)record.freeze();
    leave();
    printf("[k70-panel-start] g=%u opened=%u first=%llu cap=%u\n",epoch,unsigned(started),start,Capacity);
}
static void dump(){
    if(!take())return;
    record.freeze();
    Header w=record.window;
    const unsigned loss=__atomic_load_n(&collisions,__ATOMIC_ACQUIRE);
    if(!cursor)cursor=w.overflow+1;
    const unsigned first=cursor;
    const unsigned count=first && first<=w.accepted?(w.accepted-first<16?w.accepted-first+1:16):0;
    leave();
    printf("[k70-panel-poll] g=%u polls=%u observed=%u confirmed=%u contradictions=%u\n",
        w.epoch,w.polls,w.observed,w.confirmed,w.contradictions);
    printf("[k70-panel-window] g=%u n=%u other=%u done=%u timeout=%u replace=%u overflow=%u lost=%u absent=%u stray=%u collision=%u first=%u count=%u\n",
        w.epoch,w.accepted,w.other,w.done,w.expired,w.replaced,w.overflow,w.dropped,w.missing,w.unmapped,loss,first,count);
    for(unsigned i=0;i<count;i++){
        if(!take())break;
        const unsigned seq=first+i;
        const Row *src=record.get(seq);
        if(!src || record.recording || w.epoch!=record.window.epoch || cursor!=seq){leave();break;}
        const Row a=*src;++cursor;
        leave();
        printf("[k70-panel] g=%u n=%u f=%u wait=%u,%u us=%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu rd=%x,%x wr=%x,%x\n",
            w.epoch,a.number,a.flags,a.tries,a.defers,a.validated,a.priorHid,a.work,a.gpu,a.idle,a.submitted,
            a.low,a.high,a.readStart,a.readEnd,a.writeStart,a.writeEnd);
    }
}
}
extern "C" void k70_panel_input(uint64_t tick){
    if(tick)__atomic_store_n(&K70Panel::latestHid,tick,__ATOMIC_RELEASE);
}
extern "C" uint64_t k70_panel_ticket(){
    using namespace K70Panel;
    if(!__atomic_load_n(&enabled,__ATOMIC_ACQUIRE) || !take())return 0;
    auto token=record.ticket();
    leave();
    return token;
}
extern "C" void k70_panel_monitor(uint64_t token,bool pending,bool complete,uint64_t low,
                                    uint64_t high,uint32_t read,uint32_t wr){
    using namespace K70Panel;
    if(!token || !__atomic_load_n(&enabled,__ATOMIC_ACQUIRE))return;
    if(!take()){__atomic_fetch_add(&collisions,1u,__ATOMIC_RELAXED);return;}
    record.monitor(token,pending,complete,low,high,read,wr&65535u);
    leave();
}
extern "C" void k70_panel_note(unsigned op,const void *request,uint64_t us,uint32_t read,uint32_t wr){
    using namespace K70Panel;
    if(op>Other || !__atomic_load_n(&enabled,__ATOMIC_ACQUIRE))return;
    if(!take()){
        __atomic_fetch_add(&collisions,1u,__ATOMIC_RELAXED);return;
    }
    if(record.recording){
        const uint64_t hid=op==Accept?usFromTicks(__atomic_load_n(&latestHid,__ATOMIC_ACQUIRE)):0;
        record.event(Step(op),uintptr_t(request),us,hid>=record.window.first?hid:0,read,wr&65535u);
    }
    leave();
}
