// SPDX-License-Identifier: BSD-2-Clause-Patent
// vermeer only. No general regulator write API. Never propagate an idle
// selector as a vote. The only verified VIO voltage is 1800 millivolts.
#pragma once
#include "K70Imx355Survey.h"
#include "QcomRpmh.h"
namespace K70Slot2 {
constexpr unsigned VioAddress=0x41400, VioMv=1800, Tcs=2, TcsMask=1u<<Tcs;
inline bool offKnown(const Ldo &v){
    return v.off() && v.subtype==0x91 && v.mode==7 && v.enable==0 &&
        v.status==3 && (v.mv()==2960 || v.mv()==VioMv);
}
inline bool idle(const Survey &s){
    if(s.rc || s.db || s.ldob8!=VioAddress || s.apid!=686 || s.owner!=0 ||
       s.cx!=0x30080 || s.mx!=0x300a0 || !s.pinsIdle() || !offKnown(s.vio) ||
       s.rsc!=0x30000 || !(s.ie&TcsMask) || (s.is&TcsMask) || s.ctl ||
       s.status!=1 || s.enabled)return false;
    for(unsigned i=0;i<4;i++)if(!initialPad(s.pin[i],i))return false;
    for(unsigned g:s.gcc)if((g&0x80000001)!=0x80000000)return false;
    return true;
}
struct Receipt {
    int rc;
    uint32_t before,issued,irq,status,cmd,answer,ctrl,clean,us;
};
enum class RailAction { SetWhileOff, Enable, Disable };
constexpr unsigned WideDigitalAddress=0x41e00,WideDigitalMv=1104;
static_assert(WideDigitalAddress!=VioAddress && WideDigitalAddress!=0x41800,
              "do not select the shared L16B rail");
// Called with APPS shared lock held. Only use this vermeer DRV2 active TCS.
// Never W1C another owner's interrupt. Restore command, wait, enable and
// control state before releasing the lock. Hardware may retain CMD_STATUS.
template<bool Digital=false,class IO>
int request(IO &io,const Survey &a,const Survey &b,Receipt &out,RailAction action){
    static_assert(!Digital || K70_AUX_SLOT==0,"L1C is a slot 0 consumer only");
    if constexpr(Digital){
#if !defined(K70_WIDE_SELECT) || K70_WIDE_SELECT!=2
        if(action!=RailAction::SetWhileOff)return -13;
#endif
        if(!io.readyDigital(action))return -14;
    }
    if(!noChange(a,b) || !idle(a) || !idle(b) || out.issued)return -1;
    const auto l=qcom_rsc_layout(b.rsc);
    const uint32_t base=Tcs*l.tcs_stride,c=base+l.control,e=base+l.cmd_enable;
    const uint32_t keep[]={base+l.cmd_msgid,base+l.cmd_addr,base+l.cmd_data,base+l.wait_for_cmpl};
    uint32_t was[4]={};
    if(!(io.read(0)&TcsMask) || io.read(l.irq_status)&TcsMask ||
       io.read(c)!=0 || io.read(e)!=0 || io.read(base+l.status)!=1)return -2;
    for(unsigned i=0;i<4;i++)was[i]=io.read(keep[i]);
    out.before=io.read(base+0x40);
    QcomRpmhWrite plan[9]={};
    uint32_t addr=Digital?WideDigitalAddress:VioAddress,code=Digital?WideDigitalMv:VioMv;
    switch(action){
        case RailAction::SetWhileOff:break;
        case RailAction::Enable:addr+=4;code=1;break;
        case RailAction::Disable:addr+=4;code=0;break;
        default:return -3;
    }
    if(qcom_rpmh_active_request(&l,Tcs,&addr,&code,1,plan,9)!=9 ||
       plan[3].offset!=keep[1] || plan[3].value!=addr || plan[4].value!=code ||
       plan[8].offset!=c || plan[8].value!=0x1010000)return -3;
    // Start in verified idle, no stale interrupt to clear.
    int rc=0;
    for(unsigned i=2;i<8;i++){
        io.write(plan[i].offset,plan[i].value);
        if(io.read(plan[i].offset)!=plan[i].value){rc=-4;break;}
    }
    if(!rc){
        out.issued=1;
        io.write(c,plan[8].value);
        for(unsigned i=0;i<1000;i++){
            out.irq=io.read(l.irq_status);
            out.status=io.read(base+l.status);
            if((out.irq&TcsMask) && out.status==1)break;
            io.delay();
        }
        out.cmd=io.read(base+0x40);out.answer=io.read(base+0x44);
        out.ctrl=io.read(c);
        if(!(out.irq&TcsMask) || out.status!=1)rc=-5;
        else if((out.cmd&0x10100)!=0x10100)rc=-6;
    }
    // Do not reprogram any transaction in flight.
    if(io.read(base+l.status)!=1)return -7;
    io.write(c,io.read(c)&~(1u<<24));
    if(io.read(c)&(1u<<24))return -8;
    io.write(c,0);
    if(io.read(c))return -9;
    io.write(e,0);
    if(io.read(e))return -10;
    if(out.issued && (io.read(l.irq_status)&TcsMask))io.write(l.irq_clear,TcsMask);
    for(unsigned i=0;i<4;i++)io.write(keep[i],was[i]);
    for(unsigned i=0;i<4;i++)if(io.read(keep[i])!=was[i])return -11;
    if((io.read(l.irq_status)&TcsMask) || io.read(base+l.status)!=1)return -12;
    out.clean=1;
    return rc;
}
template<class IO>
int voltage(IO &io,const Survey &a,const Survey &b,Receipt &out){
    return request(io,a,b,out,RailAction::SetWhileOff);
}
inline bool fixedOff(const Ldo &v){return offKnown(v) && v.mv()==VioMv;}
inline bool fixedOn(const Ldo &v){
    return v.active() && v.subtype==0x91 && v.mode==7 && v.enable==0x80 &&
           (v.status&0xf0)==0x80;
}
struct VioLease {
    bool held,attempted;
    Receipt take,give;
    template<class IO>
    int start(IO &io,const Survey &a,const Survey &b,const Receipt &v,const Ldo &x,const Ldo &y,const Ldo &now){
        if(held || attempted || v.rc || !v.issued || !v.clean || !fixedOff(x) ||
           !fixedOff(y) || !fixedOff(now))return -12;
        attempted=true;
        take.rc=request(io,a,b,take,RailAction::Enable);
        held=take.issued; // release our vote even after a late or missing reply
        return take.rc;
    }
    template<class IO>
    int stop(IO &io,const Survey &a,const Survey &b){
        if(!held || !attempted || !take.issued || give.issued)return -12;
        give.rc=request(io,a,b,give,RailAction::Disable);
        if(!give.rc && give.clean)held=false;
        return give.rc;
    }
};
}
