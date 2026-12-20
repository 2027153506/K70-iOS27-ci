// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer-specific IFE0, DPHY2 and CSID0. The two PHY rails also feed
// UFS, USB and DSI. They may be observed, never modified by this client.
#pragma once
#include "K70Imx355Clocks.h"
namespace K70Slot2 {
namespace Front {
constexpr unsigned ppids[2]={0x4c1,0x4c3};
constexpr uint16_t sids[2]={0x800,0x820}; // stream mask 0x20 expands to two exact routes
constexpr unsigned root[4]={0x11290,0x15bec,0x13ca8,0x11018};
constexpr unsigned gate[7]={0x15d1c,0x15d18,0x15ab4,0x13dd4,0x1128c,0x11144,0x11150};
constexpr unsigned pll[2]={0,0x3000};
constexpr unsigned bank=0x11004;
// V7 write ownership is independent of the current EE's observer
// channel. Use the first matching APID, preferring the local owner.
// No command is ever sent to a read/write channel for these rails.
struct Observe {
    int slot=-1,writer=-1;
    unsigned matches=0,local=0;
    void consider(unsigned index,unsigned ppid,unsigned i,unsigned owner){
        if(index>1 || ppid!=ppids[index] || i>=1024 || owner>7)return;
        ++matches;
        if(!owner)++local;
        if(slot<0 || !owner){slot=int(i);writer=int(owner);}
    }
    bool picked()const{return slot>=0 && matches && local<2;}
};
struct Shared {
    Ldo a;
    int rc,apid,owner;
    bool valid(unsigned i)const{
        if(i>=2 || rc || apid<0 || apid>=1024 || owner<0 || owner>7 || a.type!=4 || a.enable!=0x80 ||
           !(a.status&0x80) || (a.status&0x20))return false;
        return i==0 ? (a.mv()>=880 && a.mv()<=912) : a.mv()==1200;
    }
};
inline bool same(const Shared &a,const Shared &b,unsigned i){
    return a.valid(i) && b.valid(i) && a.apid==b.apid && a.owner==b.owner && a.a.status==b.a.status &&
           a.a.mv()==b.a.mv() && a.a.mode==b.a.mode && a.a.subtype==b.a.subtype;
}
struct Pll {
    unsigned mode,op,state,status,l,alpha,user,upper,ctl,hi,hi1,t0,t1,t2,t3;
};
struct State {
    Pll p[2];
    uint32_t pd[2],cmd[4],cfg[4],gates[7];
    template<class Io> void sample(Io &b){
        for(unsigned i=0;i<2;++i){
            const auto x=pll[i];
            p[i]={b.cc(x),b.cc(x+4),b.cc(x+8),b.cc(x+12),b.cc(x+16),b.cc(x+20),
                  b.cc(x+24),b.cc(x+28),b.cc(x+32),b.cc(x+36),b.cc(x+40),b.cc(x+44),
                  b.cc(x+48),b.cc(x+52),b.cc(x+56)};
            pd[i]=b.cc(bank+i*4);
        }
        for(unsigned i=0;i<4;++i){cmd[i]=b.cc(root[i]);cfg[i]=b.cc(root[i]+4);}
        for(unsigned i=0;i<7;++i)gates[i]=b.cc(gate[i]);
    }
    bool idle()const{
        if(!down(pd[0],pd[1]))return false;
        for(auto g:gates)if(g&1)return false;
        for(unsigned i=0;i<4;i++)if((cmd[i]&3) || cfg[i]==~0u)return false;
        for(const auto &v:p)if((v.mode&0x80000001u) || v.op!=0)return false;
        return true;
    }
};
}
}
