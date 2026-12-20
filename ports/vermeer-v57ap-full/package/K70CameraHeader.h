// SPDX-License-Identifier: BSD-2-Clause-Patent
// Select slot 2 at the CSI receiver and arm only the packet metadata latch.
// Leave all CSID output paths and the VFE writer disabled.
#pragma once
#include "K70CameraIngress.h"
#include "K70CameraPacket.h"
namespace K70Slot2 {
namespace Packet {
struct Selection {
    Ingress::Evidence input;
    unsigned step,attempt,stores,verified,back,prior,armed,last,bad;
    unsigned counters[3],rx[3],status[3];
    int rc,close;
};
template<class Port> struct Filter {
    Port &p;
    Selection &s;
    Ingress::Switch<Port> path{p,s.input};
    bool idle(unsigned index,unsigned word){
        if(index>=3 || !path.quiet(Ingress::Camera,Ingress::RxDphy))return false;
        s.counters[index]=p.csid(Total);
        s.rx[index]=p.csid(Status);
        s.status[index]=p.csid(Control);
        constexpr unsigned off[]={Header,Ecc,Footer,Corrections,CrcErrors};
        for(unsigned r:off)if(p.csid(r))return false;
        return !s.counters[index] && !s.rx[index] && s.status[index]==word && p.shut();
    }
    int start(){
        if(s.step || s.attempt || s.input.attempted || !p.shut() || !p.usable())return -1;
        s.step=1;
        s.prior=p.csid(Control);
        if(s.prior || p.csid(Status) || p.csid(Total) || p.csid(Corrections) || p.csid(CrcErrors))return -2;
        s.input.rc=path.start();
        if(s.input.rc)return -3;
        s.step=2;
        if(!idle(0,0))return -4;
        s.attempt=1;
        if(!p.selector(0,Select))return -5;
        ++s.stores;
        s.armed=p.csid(Control);
        p.pause();
        if(s.armed!=Select || !idle(1,Select))return -6;
        s.verified=1;s.step=3;return 0;
    }
    // D-PHY write ownership requires an idle header selector. Do not
    // consult that lock condition between start() and stop().
    bool released(){
        return s.step==3 && s.verified==1 && !s.rc && !s.close &&
               s.stores==2 && s.back==1 && !s.last && !s.input.close &&
               s.input.restored==2 && p.shut() && !p.csid(Control) &&
               p.wrapper(Link::Route)==Link::Internal && p.csid(Csid::Wires)==Csid::disconnected;
    }
    int stop(bool afterSource=false){
        int rc=0;
        if(s.attempt){
            if(!p.usable() || !p.shut())return -7;
            auto now=p.csid(Control);
            if(now && now!=Select){s.bad=now;return -8;}
            if(now){
                if(!p.selector(Select,0))return -9;
                ++s.stores;
            }
            s.last=p.csid(Control);
            if(s.last)return -10;
            ++s.back;
            if(afterSource){
                s.counters[2]=p.csid(Total);
                s.rx[2]=p.csid(Status);
                s.status[2]=p.csid(Control);
                if(!path.quiet(Ingress::Camera,Ingress::RxDphy) ||
                   s.rx[2] || s.status[2] || s.counters[2]==~0u)rc=-11;
            }else if(!idle(2,0))rc=-11;
        }
        s.input.close=path.stop();
        return s.input.close?-12:rc;
    }
};
}
}
