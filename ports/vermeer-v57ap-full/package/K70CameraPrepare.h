// SPDX-License-Identifier: BSD-2-Clause-Patent
// IMX355 RAW10 through CSID0 / RDI0 to VFE0 WM23. Prepare only: the port
// has no start, buffer, interrupt, VFE command or PHY clock operations.
#pragma once
#include "K70CameraWriter.h"
#include "K70CameraIngress.h"
namespace K70Slot2 {
namespace Prepare {
struct Result {
    unsigned step,readbacks,paths,geometry,links,rollback;
    int rc,close;
};
template<class P> bool format(P &io){
    for(const auto &p:Csid::pathSetup)if(io.csid(p.offset)!=p.value)return false;
    return true;
}
template<class P> bool geometry(P &io){
    if(!io.shut() || io.vfe(Writer::Cfg)!=0x10 || !Retired::consumed(io.vfe(Writer::Consumed)) || io.vfe(0x2528))return false;
    for(const auto &p:Writer::settings)if(io.vfe(p.reg)!=p.value)return false;
    return io.shut();
}
// All writes to the writer precede input selection or follow input detach.
// For each change require the opposite value from this very same transaction.
template<class P> struct Output {
    P &io;
    Writer::Log &log;
    bool online(){
        if(!io.shut() || io.wrapper(Link::Route)!=1 || io.wrapper(Link::Dual) ||
           io.csid(Csid::Wires)!=Csid::disconnected || io.csid(Csid::Ctrl) || !format(io))return false;
        return io.shut();
    }
    void wait(){io.pause();}
    unsigned read(unsigned reg){return io.vfe(reg);}
    bool update(unsigned reg,unsigned value){
        if(!online() || io.vfe(Writer::Cfg)!=0x10 || !Retired::consumed(io.vfe(Writer::Consumed)))return false;
        for(unsigned i=0;i<Writer::Fields;i++){
            auto p=Writer::settings[i];
            if(reg!=p.reg)continue;
            if(!(log.changed&(1u<<i)) || log.before[i]!=log.repeat[i] || log.before[i]==p.value)return false;
            if(value!=p.value && value!=log.before[i])return false;
            const auto from=value==p.value?log.before[i]:p.value;
            return io.vfe(reg)==from && io.geometryWrite(reg,from,value);
        }
        return false;
    }
};
template<class P> struct Disabled {
    P &io;
    Csid::Setup<P> &decoder;
    Writer::Log &log;
    Ingress::Evidence &input;
    Result &s;
    Output<P> adapter{io,log};
    Writer::Setup<Output<P>> writer{adapter,log};
    Ingress::Switch<P,true> route{io,input};
    bool ready(){
        if(!route.quiet(Ingress::Camera,Ingress::RxDphy))return false;
        if(!io.shut() || !format(io) || !geometry(io))return false;
        if(io.wrapper(Link::Route)!=Ingress::Camera || io.csid(Csid::Wires)!=Ingress::RxDphy)return false;
        ++s.readbacks;
        return true;
    }
    int prepare(){
        if(s.step || s.close || s.rc || decoder.s.phase!=2 || log.step || input.stage ||
           !route.io.shut() || !decoder.disabled())return -1;
        s.step=1;
        decoder.s.rc=decoder.prepare();
        if(decoder.s.rc || !io.shut() || !format(io))return -2;
        s.paths=decoder.s.checked;
        s.step=2;
        log.rc=writer.prepare();
        if(log.rc || !decoder.disabled() || !geometry(io))return -3;
        s.geometry=log.verified;
        s.step=3;
        input.rc=route.start();
        if(input.rc || !ready())return -4;
        s.links=input.verified;
        io.pause();
        if(!ready())return -5;
        s.step=4;
        return 0;
    }
    int restore(){
        if(!s.step || s.rollback)return -6;
        // Never detach resources belonging to a sibling or change format
        // behind an input that could not be disconnected.
        if(s.step>=3){
            input.close=route.stop();
            if(input.close || !io.shut() || !decoder.disabled())return -7;
            s.rollback|=4;
        }
        if(s.step>=2){
            log.close=writer.restore();
            if(log.close || !io.shut())return -8;
            s.rollback|=2;
        }
        decoder.s.close=decoder.restore();
        if(decoder.s.close || !io.shut() || !decoder.disabled())return -9;
        s.rollback|=1;
        return 0;
    }
};
}
}
