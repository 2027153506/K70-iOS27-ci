// SPDX-License-Identifier: BSD-2-Clause-Patent
// Verified API shape for remotectl_open("adsp_default_listener"). Stage this on a
// distinct mapped page only after init2. A parked next2 still owns its page.
#pragma once
#include "K70ListenerWire.h"
namespace K70Files {
struct ModuleOpen {
    enum : unsigned { Handle=0, Open=0x00020200 };
    unsigned request[2],reply[2];char name[22],message[128];
    unsigned epoch;uint64_t address,ctx;
    bool inFlight,retired,issued;
    unsigned remote;
    // No caller-controlled filenames. Control open and callback reply have separate contexts.
    bool prepare(volatile uint64_t *words,uint64_t own,uint64_t listener,uint32_t gen,
                 K70Rpc::Msg &m) {
        if(inFlight || retired || !words || !gen || !own || !listener || own==listener ||
           ((own|listener)&4095) || (own>>32)!=6 || (listener>>32)!=6 || !(uint32_t)own)return false;
        static constexpr char kName[]="adsp_default_listener";
        static_assert(sizeof name==sizeof kName,"include trailing NUL");
        memcpy(name,kName,sizeof name);request[0]=sizeof name;request[1]=sizeof message;
        epoch=gen;address=own;ctx=(uint64_t(gen)<<32)|0xc2;
        m={1003,1005,ctx,Handle,Open,address,4096};
        for(unsigned i=0;i<512;i++)words[i]=0;
        const unsigned sizes[4]={sizeof request,sizeof name,sizeof reply,sizeof message};
        for(unsigned i=0;i<4;++i){
            words[i*2]=address+768+i*128;words[i*2+1]=sizes[i];
            words[8+i]=(uint64_t(i)<<32)|1u;
            words[12+i*2]=address;words[13+i*2]=4096;
        }
        words[96]=(uint64_t(request[1])<<32)|request[0];
        auto bytes=(volatile uint8_t*)words;
        for(unsigned i=0;i<sizeof name;i++)bytes[896+i]=uint8_t(name[i]);
        inFlight=true;return true;
    }
    // adsp_default_listener_register: method 0 and no buffers or handles.
    // Only the handle returned by this epoch's successful control OPEN is legal.
    bool registerOnce(volatile uint64_t *words,uint32_t gen,K70Rpc::Msg &m){
        if(issued || !retired || inFlight || !remote || !words || gen!=epoch || !address)return false;
        for(unsigned i=0;i<512;i++)words[i]=0;
        issued=true;
        m={1003,1005,(uint64_t(gen)<<32)|0x142,remote,0,address,4096};
        return true;
    }
    int finish(const volatile uint64_t *words,const K70Rpc::Rsp &rsp,unsigned gen){
        if(!inFlight || !words || gen!=epoch || rsp.ctx!=ctx || (rsp.flags!=0&&rsp.flags!=3))return -11;
        retired=true;inFlight=false;
        if(rsp.ret)return rsp.ret;
        if(words[4]!=address+1024 || words[5]!=8 || words[6]!=address+1152 || words[7]!=128)return -22;
        const uint64_t value=words[128];
        reply[0]=uint32_t(value);reply[1]=value>>32;
        if(reply[1])return (int)reply[1];
        if(reply[0]<4 || reply[0]==0xffffffff)return -9;
        remote=reply[0];return 0;
    }
};
}
