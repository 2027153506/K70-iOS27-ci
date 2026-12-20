// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "K70SscFiles.h"
#include "K70SensorRpc.h"
namespace K70Files {
struct Packet {
    unsigned offset[4];
    K70Rpc::Msg msg;
    // Exactly one already-owned page, re-used serially after an acknowledged final reply only.
    bool prepare(volatile uint64_t *page,uint64_t address,unsigned epoch,unsigned seq,unsigned h,
                 unsigned sc,Buf *a,unsigned n) {
        if(!epoch||!seq||seq>=0x1000000||!page||!address||(address&4095)||h!=3)return false;
        if(sc==Listener::Next) {
            if(n!=4 || !a || a[0].length!=16 || a[2].length!=16 || a[1].length>1408 || a[3].length>1408)return false;
        } else if(sc!=Listener::Init || n!=0)return false;
        uint64_t ctx=((uint64_t)epoch<<32)|((uint64_t)seq<<8)|0x82;
        msg={1003,1004,ctx,3,sc,address,4096};
        for(unsigned i=0;i<512;i++)page[i]=0;
        unsigned pos=n*40+484;
        auto bytes=(volatile uint8_t*)page;
        for(unsigned i=0;i<n;i++) {
            unsigned len=a[i].length;
            page[2*n+i]=(uint64_t(i)<<32)|(len?1u:0u);
            offset[i]=0;
            if(!len)continue;
            pos=(pos+127)&~127u;
            if(!a[i].data || pos>4096 || 4096-pos<len)return false;
            offset[i]=pos;
            page[2*i]=address+pos;page[2*i+1]=len;
            page[3*n+2*i]=address;page[3*n+2*i+1]=4096;
            if(i<2)for(unsigned j=0;j<len;j++)bytes[pos+j]=((uint8_t*)a[i].data)[j];
            pos+=len;
        }
        return true;
    }
    bool finish(volatile uint64_t *page,Buf *a,unsigned n)const{
        if(!n)return msg.sc==Listener::Init;
        if(n!=4 || !a || !page)return false;
        for(unsigned i=2;i<n;i++){
            unsigned len=a[i].length;
            if(!len || !a[i].data || offset[i]<768 || offset[i]>4096 || len>4096-offset[i] ||
               page[i*2]!=msg.addr+offset[i] || page[i*2+1]!=len)return false;
            for(unsigned j=0;j<len;j++)((uint8_t*)a[i].data)[j]=((volatile uint8_t*)page)[offset[i]+j];
        }
        return true;
    }
};
}
