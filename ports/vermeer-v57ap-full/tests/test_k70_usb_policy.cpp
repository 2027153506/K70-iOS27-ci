#include <initializer_list>
#include <cassert>
#include <cstdio>
#include <cstring>
#include "K70UsbPolicy.h"

using namespace K70Usb;
static uint64_t tables[tableBytes/8];
static uint64_t walk(uint64_t pa, uint64_t addr) {
    uint64_t *t=tables;
    for (unsigned shift: {30u,21u,12u}) {
        uint64_t e=t[(addr>>shift)&511];
        if (!e) return 0;
        if ((e&3)==1 || shift==12) {
            const uint64_t mask=(1ULL<<shift)-1;
            assert((e&4095)==(shift==12 ? 0x743 : 0x741));
            return (e&~mask)|(addr&mask);
        }
        assert((e&4095)==3 && (e&~4095ULL)>pa && (e&~4095ULL)<pa+tableBytes);
        t=tables+((e&~4095ULL)-pa)/8;
    }
    assert(false);
    return 0;
}
int main() {
    for (unsigned format : {0u, 0x200u, 0x400u, 0x600u}) {
        assert(contextReady(format,0));
        assert(!contextReady(format,1));
        for (unsigned bit=0;bit<32;bit++) {
            const uint32_t v=format|(1u<<bit);
            assert(contextReady(v,0)==(bit==9 || bit==10));
            assert(!contextReady(v,1));
        }
    }
    puts("USB host policy: format-only status, busy, unknown, all fault and summary bits checked");
    for (unsigned minimum=0;minimum<=3;minimum++)
        for (unsigned n=0;n<=4;n++)
            assert(sampleWindowReady(n,minimum)==(minimum>0 && minimum<3 && n>=minimum && n<=3));
    puts("USB late enumeration: first vs second snapshot and invalid bounds checked");
    ServiceWindow warm;
    assert(!warm.observe(false,1,0xffffffffu));
    assert(!warm.observe(true,1,0x000b0000));
    assert(!warm.observe(true,1,0x000b0000));
    assert(!warm.observe(true,0,0x000b0000));
    assert(!warm.observe(true,-1,0x000b0000));
    for (unsigned i=0;i<3;++i) assert(!warm.observe(true,1,0x00090000));
    assert(!warm.observe(true,1,0x000b0000));
    assert(!warm.observe(true,1,0x000b0000));
    assert(warm.observe(true,1,0x000b0000));
    assert(!warm.observe(true,1,0x00030000));
    puts("USB service ordering: missing sample, cable loss, daemon absence and three observations checked");
    for (int ready=0;ready<2;ready++) for (int online=-1;online<=2;online++) {
        for (int fresh=-1;fresh<=2;fresh++) {
            const bool expected=ready && ((online==1 && fresh==1) || (online==0 && fresh==0));
            assert(canNotifyController(ready,online,fresh)==expected);
        }
    }
    puts("USB PMIC ordering: no requests to an absent controller or from a stale sample");
    CableRequests req;
    assert(!req.shouldRequest(-1) && !req.shouldRequest(0));
    assert(req.shouldRequest(1));req.result(false,true);
    assert(req.announced==1 && req.applied==0 && !req.stopped);
    assert(!req.shouldRequest(0) && req.announced==0);
    assert(req.shouldRequest(1));req.result(false,true);
    for (unsigned i=0;i<9;i++) assert(!req.shouldRequest(1));
    assert(req.shouldRequest(1));req.result(true,false);
    assert(req.counters()==((2u<<17)|(1u<<16)|1u));
    assert(!req.shouldRequest(1) && !req.shouldRequest(-1));
    assert(req.shouldRequest(0)); req.result(true,false);
    assert(req.counters()==((2u<<17)|2u));
    assert(req.shouldRequest(1)); req.result(false,false);
    assert(req.stopped && !req.shouldRequest(1));
    CableRequests bounded;
    for (unsigned i=0;i<1050;i++) if (bounded.shouldRequest(1)) bounded.result(false,true);
    assert(bounded.stopped && bounded.deferred==100 && !bounded.successes);
    puts("USB IOPM delay, detach while pending, retry, ready, duplicate, hard error and retry bound checked");
    for (unsigned test=0; test<4; ++test) for (unsigned cdc=0; cdc<3; ++cdc) {
        auto actual=selectMode(test,cdc,0,205,true);
        assert((actual==Device)==(test==2 && cdc==0));
        assert((actual==Check)==(test==1 && cdc==1));
        assert(selectMode(test,cdc,1,205,true)==Off);
        assert(selectMode(test,cdc,0,205,false)==Off);
        assert(selectMode(test,cdc,0,0,true)==Off);
        assert(selectMode(test,cdc,0,206,true)==Off);
        assert((selectMode(test,cdc,0,360,true)==Device)==(test==2 && cdc==0));
        assert(selectMode(test,cdc,0,360,true)!=Check);
        assert(selectMode(test,cdc,0,360,false)==Off);
        assert(selectMode(test,cdc,1,360,true)==Off);
        assert(selectMode(test,cdc,0,359,true)==Off);
        assert(selectMode(test,cdc,0,361,true)==Off);
    }
    puts("USB extended 360s: device only, exclusive transport, no unarmed or adjacent timer");
    assert(initialized(0xf822f800,1,1,1,0x33313130,0x00102001,0x10f00000,0x00d2564c));
    for (unsigned bit=0;bit<8;bit++) {
        uint32_t params[]={0xf822f800,1,1,1,0x33313130,0x00102001,0x10f00000,0x00d2564c};
        unsigned masks[]={1u<<31,1u<<31,1u<<31,1u<<31,1,3u<<12,1u<<31,1u<<22};
        params[bit]^=masks[bit];
        assert(!initialized(params[0],params[1],params[2],params[3],params[4],params[5],params[6],params[7]));
    }
    int applied=0;
    unsigned attach=0,detach=0;
    for (int report: {-1,-1,0,0,-1,1,1,2,-1,1,0,0,1}) {
        if (!changeCable(applied,report)) continue;
        if (report==1) ++attach; else ++detach;
        applied=report;
    }
    assert(applied==1 && attach==2 && detach==1);
    assert(!changeCable(1,-1) && !changeCable(0,-1) && !changeCable(0,2));
    puts("USB cable: delayed attach, duplicate suppression, removal, reconnect and unknown reports passed");
    auto pa=base+0x40000;
    for (uint64_t low: {base,base+0x4000}) {
        memset(tables,255,sizeof(tables));
        assert(makeTables(tables,pa,low,span));
        uint64_t n=0;
        for (uint64_t addr=0;addr<(1ull<<36);addr+=4096) {
            uint64_t got=walk(pa,addr);
            assert(got==(addr>=low && addr<low+span ? addr:0));
            n+=bool(got);
        }
        assert(n==span/page);
    }
    assert(!makeTables(tables,pa+1,base,span));
    assert(!makeTables(tables,pa,base+0x10000,span));
    assert(!makeTables(tables,base-4096,base,span));
    assert(!makeTables(tables,base+span-4096,base,span));
    assert(!makeTables(tables,pa,base,span*2));
    puts("USB host tests: owner exclusion, power gates, 33554432 DMA page lookups and invalid ranges passed");
}
