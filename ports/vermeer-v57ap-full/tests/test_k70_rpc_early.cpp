// SPDX-License-Identifier: BSD-2-Clause-Patent
// Link protocol and registration races on the host. No physical samples.
#include "K70RpcEarly.h"
#include "QcomGlink.h"
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <thread>
static void openTest(bool early){
    uint32_t txHead=0,txTail=0,rxHead=0,rxTail=0;
    uint8_t tx[512]={},rx[512]={},storage[8192]={};
    QcomGlink g={};QcomGlinkClient client={};
    qcom_glink_init(&g,{&txHead,&txTail,tx,sizeof tx},{&rxHead,&rxTail,rx,sizeof rx},nullptr,nullptr);
    static const char name[]="fastrpcglink-apps-dsp";
    uint32_t claim=0;
    QcomGlinkChannel *saved=nullptr;
    auto reg=[&](){
        return K70Rpc::reserve(saved,claim,[&](){
            return qcom_glink_channel(&g,name,2048,4,storage,&client,nullptr,0);
        });
    };
    if(early)assert(reg() && !txHead && !saved->remote_open);
    rx[0]=QCOM_GLINK_VERSION;rx[2]=1;rx[4]=1;
    rx[8]=QCOM_GLINK_OPEN;rx[10]=4;rx[12]=sizeof name;
    memcpy(rx+16,name,sizeof name);
    rxHead=(16+sizeof name+7)&~7u;
    assert(qcom_glink_poll(&g)>=0 && rxHead==rxTail);
    assert(reg() && reg()==saved && !claim && !g.channel[1].used);
    assert(qcom_glink_poll(&g)>=0);
    assert(g.unknown_opens==unsigned(!early) && saved->remote_open==unsigned(early));
    if(early){
        assert(saved->open_sent==1 && !saved->up);
        rx[rxHead]=QCOM_GLINK_OPEN_ACK;rx[rxHead+2]=uint8_t(saved->lcid);
        rxHead+=8;
        assert(qcom_glink_poll(&g)>=0 && saved->up && rxTail==rxHead);
    }else assert(!saved->up && saved->open_sent==2);
}
int main(){
    openTest(false);openTest(true);
    for(unsigned run=0;run<32;run++){
        unsigned instance=0,*saved=nullptr;uint32_t lock=0;
        assert(!K70Rpc::reserve(saved,lock,[]()->unsigned*{return nullptr;}) && !lock);
        std::atomic<unsigned> allocations{0},ready{0};
        std::thread jobs[6];
        for(auto &t:jobs)t=std::thread([&](){
            ++ready;while(ready.load()<6)std::this_thread::yield();
            auto add=[&](){++allocations;return &instance;};
            while(!K70Rpc::reserve(saved,lock,add))std::this_thread::yield();
            assert(K70Rpc::reserve(saved,lock,add)==&instance);
        });
        for(auto &t:jobs)t.join();
        assert(!lock && allocations.load()==1);
    }
    puts("host only: consumed early OPEN, client first, late bind, allocation failure and 32 concurrent registrations");
}
