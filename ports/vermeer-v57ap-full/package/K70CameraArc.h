// SPDX-License-Identifier: BSD-2-Clause-Patent
// RPMh RSC v3.0. Query the existing APPS settings. Bit 16 of the
// request must remain zero. A response is not a measurement of voltage.
#pragma once
#include "K70Imx355Vote.h"
namespace K70Slot2 {
namespace Arc {
// The independent control reuses the previously qualified disabled
// ldob8 selector only. No enable, clock or ARC vote is permitted.
inline bool controlReady(const Survey &a,const Survey &b,const Ldo &last,
                         const Receipt (&q)[3],const Receipt &selector){
    if(!idle(a) || !idle(b) || !noChange(a,b) || b.vio.mv()!=2960 ||
       !offKnown(last) || last.mv()!=2960 || selector.issued || selector.clean)return false;
    for(const auto &reading:q)
        if(reading.rc || !reading.issued || !reading.clean || reading.answer ||
           reading.status!=1 || !(reading.irq&TcsMask) ||
           (reading.cmd&0x10100)!=0x10100)return false;
    return true;
}
constexpr unsigned ids[]={0x30080,0x300a0,0x30000,0x30010};
constexpr unsigned ReadMessage=0x108;
static_assert(!(ReadMessage&0x10000),"read-only ARC");
inline bool legal(const QcomRpmhResource &v,unsigned i){
    if(i>=4 || v.address!=ids[i] || v.level_count<2 || v.level_count>16 || v.levels[0])return false;
    for(unsigned j=1;j<v.level_count;j++)if(!v.levels[j] || v.levels[j]<v.levels[j-1])return false;
    return true;
}
namespace Detail {
template<bool Place,bool Selector=false,class IO>
int transaction(IO &io,const Survey &a,const Survey &b,unsigned i,const QcomRpmhResource &v,
                Receipt &out,unsigned setting){
    static_assert(!Selector || !Place,"LDO queries are read-only");
    if(Selector?(i>=3 || v.address!=VioAddress):!legal(v,i))return -1;
    if(!noChange(a,b) || !idle(a) || !idle(b) || a.rsc!=0x30000 ||
       b.rsc!=a.rsc || out.issued || out.clean)return -1;
    const auto l=qcom_rsc_layout(b.rsc);
    const unsigned base=Tcs*l.tcs_stride,control=base+l.control,en=base+l.cmd_enable;
    const unsigned word[]={base+l.cmd_msgid,base+l.cmd_addr,base+l.cmd_data,base+l.wait_for_cmpl};
    if(Place?(i>=2 || setting>=v.level_count || v.levels[setting]>256):(setting!=0))return -15;
    constexpr unsigned message=Place?(ReadMessage|0x10000):ReadMessage;
    const unsigned address=Selector?VioAddress+4*i:ids[i];
    const unsigned query[]={message,address,setting,1};
    if(Place){
        QcomRpmhWrite cmd[9]={};
        if(qcom_rpmh_active_request(&l,Tcs,&v.address,&setting,1,cmd,9)!=9 ||
           cmd[2].value!=message || cmd[3].value!=v.address || cmd[4].value!=setting ||
           cmd[3].offset!=word[1] || cmd[4].offset!=word[2] || cmd[8].value!=0x1010000)return -15;
    }
    if(l.tcs_stride!=672 || l.cmd_stride!=24 || l.cmd_msgid!=0x34 || l.cmd_addr!=0x38 ||
       l.cmd_data!=0x3c || !(io.read(0)&TcsMask) || io.read(l.irq_status)&TcsMask ||
       io.read(control) || io.read(en) || io.read(base+l.status)!=1)return -2;
    unsigned prev[4]={};
    for(unsigned j=0;j<4;j++)prev[j]=io.read(word[j]);
    out.before=io.read(base+0x40);
    int rc=0;
    for(unsigned j=0;j<4;j++){
        // The payload word belongs to a write. Leave it intact on reads.
        if(!Place && j==2)continue;
        io.write(word[j],query[j]);
        if(io.read(word[j])!=query[j]){rc=-3;break;}
    }
    if(!rc){io.write(en,1);if(io.read(en)!=1)rc=-4;}
    if(!rc){
        io.write(control,1u<<16);
        if(io.read(control)!=(1u<<16) || io.read(word[0])!=message || io.read(word[2])!=(Place?setting:prev[2]) ||
           io.read(word[1])!=address || io.read(en)!=1 || io.read(l.irq_status)&TcsMask)rc=-5;
    }
    if(!rc){
        out.issued=1;
        io.write(control,0x1010000);
        for(unsigned n=0;n<1000;n++){
            out.irq=io.read(l.irq_status);out.status=io.read(base+l.status);
            if((out.irq&TcsMask) && out.status==1)break;
            io.delay();
        }
        out.ctrl=io.read(control);out.cmd=io.read(base+0x40);out.answer=io.read(base+0x44);
        if(!(out.irq&TcsMask) || out.status!=1)rc=-6;
        else if((out.cmd&0x10100)!=0x10100)rc=-7;
        else if(!Place && !Selector && out.answer>=v.level_count)rc=-8;
    }
    if(io.read(base+l.status)!=1)return -9;
    io.write(control,io.read(control)&~(1u<<24));
    if(io.read(control)&(1u<<24))return -10;
    io.write(control,0);
    if(io.read(control))return -11;
    io.write(en,0);
    if(io.read(en))return -12;
    if(out.issued && (io.read(l.irq_status)&TcsMask))io.write(l.irq_clear,TcsMask);
    for(unsigned j=0;j<4;j++)if(Place || j!=2)io.write(word[j],prev[j]);
    for(unsigned j=0;j<4;j++)if(io.read(word[j])!=prev[j])return -13;
    if((io.read(l.irq_status)&TcsMask) || io.read(base+l.status)!=1)return -14;
    out.clean=1;
    return rc;
}
}
template<class IO>
int readVio(IO &io,const Survey &a,const Survey &b,unsigned i,const QcomRpmhResource &v,Receipt &out){
    return Detail::transaction<false,true>(io,a,b,i,v,out,0);
}
template<class IO>
int sample(IO &io,const Survey &a,const Survey &b,unsigned i,const QcomRpmhResource &v,Receipt &out){
    return Detail::transaction<false>(io,a,b,i,v,out,0);
}
}
}
