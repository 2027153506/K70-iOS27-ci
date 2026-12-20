// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only for the IMX355 metadata selector test. No sensor operation.
struct HeaderMaps {
    Map wrapper,front;
    bool open(){return wrapper.open(Link::Wrapper,0x1000) && front.open(0xac62000,0x3000);}
};
template<class Port> struct HeaderIo {
    Port &io;
    HeaderMaps &maps;
    bool valid(){
        return maps.wrapper.va && maps.front.va && io.rx.stable() && io.a.current() && io.b.current() &&
               io.read(Rx::Common)==2 && io.read(Rx::Lane)==Dphy::laneMask && io.read(Rx::Ctrl)==1 &&
               rd32(io.decoder.va,0)==Csid::decoderVersion;
    }
    void pause(){IODelay(20);}
    unsigned read(Packet::Bank bank,unsigned reg){
        if(reg&3)return ~0u;
        if(bank==Packet::Bank::Vfe)return reg<0x3000?rd32(maps.front.va,reg):~0u;
        if(reg>=0x1000)return ~0u;
        if(bank==Packet::Bank::Wrapper)return rd32(maps.wrapper.va,reg);
        if(bank==Packet::Bank::Decoder)return rd32(io.decoder.va,reg);
        return ~0u;
    }
    bool set(Packet::Bank bank,unsigned reg,unsigned from,unsigned to){
        if(!valid())return false;
        bool wrapper=bank==Packet::Bank::Wrapper;
        if(wrapper){
            if(reg!=Link::Route || !((from==1 && to==Ingress::Camera) || (to==1 && from==Ingress::Camera)))return false;
        }else if(bank!=Packet::Bank::Decoder)return false;
        else if(reg==Csid::Wires){
            if(!((from==Ingress::RxOff && to==Ingress::RxDphy) || (to==Ingress::RxOff && from==Ingress::RxDphy)))return false;
        }else if(reg!=Packet::Control || !((!from && to==Packet::Select) || (!to && from==Packet::Select)))return false;
        if(rd32(io.decoder.va,Csid::VcDt) || rd32(io.decoder.va,Csid::Ctrl) ||
           rd32(maps.front.va,0x2500)!=0x10 || rd32(maps.front.va,0x2504) || read(bank,reg)!=from)return false;
        wr32(wrapper?maps.wrapper.va:io.decoder.va,reg,to);
        __asm__ volatile("dsb sy":::"memory");
        return true;
    }
};
static void showFilter(const Packet::Selection &f){
    const auto &m=f.input;
    printf("[k70-imx-wirein] stage=%u rc=%d close=%d tried=%u checked=%u back=%u before=0x%x,0x%x active=0x%x,0x%x after=0x%x,0x%x\n",
        m.stage,m.rc,m.close,m.attempted,m.verified,m.restored,m.before[0],m.before[1],m.live[0],m.live[1],m.after[0],m.after[1]);
    printf("[k70-imx-latch] step=%u rc=%d close=%d attempt=%u stores=%u checked=%u back=%u cfg=0x%x,0x%x,0x%x bad=0x%x count=%u,%u,%u rx=0x%x,0x%x,0x%x frames=0\n",
        f.step,f.rc,f.close,f.attempt,f.stores,f.verified,f.back,f.prior,f.armed,f.last,f.bad,
        f.counters[0],f.counters[1],f.counters[2],f.rx[0],f.rx[1],f.rx[2]);
}
