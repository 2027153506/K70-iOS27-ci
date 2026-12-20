// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only ordering checks. Not evidence of latency, throughput or display.
#include "K70PanelTrace.h"
#include <cassert>
#include <cstdio>
using namespace K70Panel;
int main(){
    Store s{};Row slots[4]={};
    assert(!s.start(1,1));s.rows=slots;s.capacity=4;
    assert(!s.start(0,1) && !s.start(1,0));
    assert(s.start(1,1) && !s.start(1,2));
    auto send=[&](Step op,uintptr_t k,uint64_t t){s.event(op,k,t);};
    s.event(Accept,99,10,8);
    send(Prepare,99,11);send(RetryFence,99,12);send(GpuDone,99,20);
    send(DeferTx,99,21);send(DeferTx,99,30);send(Command,99,35);
    s.event(Submit,99,36,0,0xffff00ff,3200);
    send(Retire,99,37);
    // The request can be recycled while the previous transfer is pending.
    s.event(Accept,99,38,40);send(Busy,0,49);s.event(Done,0,50,0,0x00000012,3200);
    const auto *a=s.get(1);
    assert(a && a->priorHid==8 && a->bracket() && a->readStart==0xffff00ffu && a->readEnd==0x12);
    assert(a->defers==2 && a->tries==1 && a->low==49 && a->high==50);
    assert(!s.get(2)->priorHid && !s.get(2)->high && s.window.done==1);
    send(Prepare,99,52);send(GpuDone,99,53);send(Command,99,54);send(Submit,99,55);
    send(Timeout,0,99);assert(!s.get(2)->bracket() && s.window.expired==1);
    send(Retire,99,100);send(Done,0,101);
    assert(s.window.unmapped==1 && s.window.done==1);
    send(Accept,98,104);send(Submit,98,105);send(Done,0,106);
    assert(s.get(3)->flags==Unknown && !s.get(3)->bracket());
    send(Accept,98,107);assert(s.window.replaced==1 && s.get(3)->flags&Replaced);
    send(Accept,97,108);assert(s.window.overflow==1 && !s.get(1) && !s.get(6));
    send(Prepare,97,109);send(GpuDone,97,110);send(Command,97,111);send(Submit,97,112);
    s.freeze();assert(s.window.missing==1 && s.get(5)->flags==Incomplete);
    send(Done,0,113);assert(!s.get(5)->high && !s.get(5)->bracket());
    assert(s.start(2,120));send(Accept,70,122);send(Prepare,70,120);
    assert(!s.recording && s.window.dropped==1 && !s.get(2));
    assert(s.start(3,130));send(Accept,80,132);send(Submit,80,134);send(Other,0,136);
    assert(s.window.other==1 && s.window.missing==1 && !s.outstanding);
    assert(s.start(4,140));
    for(unsigned n=1;n<=9;n++)send(Accept,n,141+n);
    assert(s.window.dropped==1 && s.window.overflow==5 && s.get(9)->flags==Unknown);
    assert(s.start(5,160));send(Accept,0,161);
    assert(!s.recording && s.window.dropped==1);
    puts("HOST ONLY: PP brackets, key reuse, independent retirement, gaps, capacity and freeze");
}
