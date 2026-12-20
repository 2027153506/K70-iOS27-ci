// SPDX-License-Identifier: BSD-2-Clause-Patent
// Shared CPHY_RX and dedicated CSI2 timer branch on vermeer. Low-rate
// clocks for register access only. No PLL, sensor reset or lane enable.
#pragma once
#include "K70Imx355Front.h"
namespace K70Slot2 {
namespace Rx {
constexpr unsigned root[2]={Front::root[0],Front::root[1]};
constexpr unsigned branch[2]={Front::gate[0],Front::gate[1]};
constexpr unsigned peer[]={0x15ab4,0x15ab0,0x15be8,0x15e50,0x15f84,0x160b8,0x161ec,0x16320,0x13274};
constexpr unsigned Common=0x1000, Lane=Common+0x14, Ctrl=Common+0x18;
constexpr unsigned Version=Common+0xb0+12*4;
constexpr unsigned SelectRevision=2;
constexpr unsigned Status=Common+0xb0, IrqWords=11;
struct Snapshot {
    unsigned lane,ctrl,pending,mask;
    unsigned raw[IrqWords],enable[IrqWords];
};
struct Probe {
    Snapshot sample[2];
    unsigned count;
    int rc;
    // Exact reproducible signature from the isolated, powered-down
    // register window. It does not grant an idle or stream lease.
    bool maskedOff()const{
        if(rc!=-5 || count!=2)return false;
        for(const auto &s:sample){
            if(s.lane || s.ctrl || s.mask || s.pending!=(1u<<IrqWords)-1)return false;
            for(unsigned i=0;i<IrqWords;i++)if(s.raw[i]!=255 || s.enable[i])return false;
        }
        return true;
    }
    template<class Port> int probe(Port &io){
        if(count || !io.online())return -1;
        for(unsigned i=0;i<2;i++){
            if(i)io.wait();
            if(!io.online())return -2;
            auto &q=sample[i];
            q.lane=io.read(Lane);q.ctrl=io.read(Ctrl);
            for(unsigned j=0;j<IrqWords;j++){
                if(!io.online())return -3;
                q.raw[j]=io.read(Status+4*j);
                q.enable[j]=io.read(0x102c+4*j);
                if(q.raw[j])q.pending|=1u<<j;
                if(q.enable[j])q.mask|=1u<<j;
            }
            ++count;
        }
        if(!io.online())return -4;
        for(const auto &q:sample)if(q.lane || q.ctrl || q.pending || q.mask)return -5;
        return 0;
    }
};
// Only the revision read mux is selectable. Keep the receiver powered
// down and all lanes disabled. A nonzero value is not a compatibility
// or high-speed data-path verdict.
struct Identification {
    unsigned raw[2],count,changed,verified,restored,finalLane,finalCtrl;
    int rc,close;
    template<class Port> int select(Port &io,const Probe &p){
        if(count || changed || p.rc || p.count!=2 || !io.online() || io.read(Lane) || io.read(Ctrl))return -10;
        for(const auto &x:p.sample)if(x.lane || x.ctrl || x.mask || x.pending)return -10;
        return readMux(io);
    }
    unsigned before[4],after[4],cold;
    template<class Port> int poweredDown(Port &io,const Probe &p){
        // The revision mux is independent of CTRL6.COMMON_PWRDN_B.
        // Never clear the pending registers or enable a lane/IRQ.
        if(count || changed || cold || !p.maskedOff() || !io.online() ||
           io.read(Common) || io.read(Lane) || io.read(Ctrl) || io.read(Common+0x28))return -21;
        for(unsigned i=0;i<4;i++){
            before[i]=io.read(Version+4*i);
            if(before[i]>255)return -22;
        }
        if(!io.online() || io.read(Lane) || io.read(Ctrl))return -23;
        cold=1;
        return readMux(io);
    }
    template<class Port> int finishCold(Port &io,Probe &post){
        if(!cold || stop(io))return -24;
        if(!io.online() || io.read(Common) || io.read(Common+0x28))return -25;
        for(unsigned i=0;i<4;i++){
            after[i]=io.read(Version+4*i);
            if(before[i]!=after[i])return -26;
        }
        post.rc=post.probe(io);
        return post.maskedOff()?0:-27;
    }
private:
    template<class Port> int readMux(Port &io){
        changed=1;
        if(!io.revision(true))return -11;
        for(unsigned pass=0;pass<2;pass++){
            io.wait();
            if(!io.online() || io.read(Lane) || io.read(Ctrl)!=SelectRevision)return -12;
            unsigned value=0;
            for(unsigned j=0;j<4;j++){
                const unsigned word=io.read(Version+j*4);
                if(word>255)return -13;
                value|=word<<(8*j);
            }
            raw[pass]=value;
            ++count;
        }
        if(!io.online() || io.read(Lane) || io.read(Ctrl)!=SelectRevision)return -14;
        if(raw[0]!=raw[1] || !raw[0] || raw[0]==~0u)return -15;
        verified=1;return 0;
    }
public:
    template<class Port> int stop(Port &io){
        if(!changed)return 0;
        if(!io.online() || io.read(Lane))return -16;
        const unsigned current=io.read(Ctrl);
        if(current && (current!=SelectRevision || !io.revision(false)))return -17;
        io.wait();
        if(!io.online())return -18;
        finalCtrl=io.read(Ctrl);finalLane=io.read(Lane);
        if(finalCtrl || finalLane)return -19;
        restored=1;return 0;
    }
};
// Low-rate receiver-only reset. No write to a sensor, power bit,
// interrupt status, per-lane register, or to the CSID front end.
struct Reset {
    Probe after;
    unsigned writes,asserted,ended,duration;
    int rc;
    template<class Port> int cycle(Port &io,const Identification &id,const Probe &off){
        if(writes || after.count || id.rc || id.close || id.count!=2 || !id.cold ||
           !id.verified || !id.restored || id.raw[0]!=0x40010000 || id.raw[1]!=id.raw[0] ||
           !off.maskedOff() || !io.online() || io.read(Common) || io.read(Ctrl) ||
           io.read(Lane) || io.read(Common+0x28))return -40;
        ++writes;
        io.reset(true);
        asserted=io.read(Common);
        duration=io.hold();
        if(!io.online())return -41;
        const auto held=io.read(Common);
        if(held>1)return -42;
        if(held==1){++writes;io.reset(false);}
        io.wait();
        if(!io.online())return -43;
        ended=io.read(Common);
        if(ended || io.read(Lane) || io.read(Ctrl) || io.read(Common+0x28))return -44;
        after.rc=after.probe(io);
        if(after.count!=2)return -45;
        for(const auto &q:after.sample)if(q.lane || q.ctrl || q.mask)return -46;
        if(asserted!=1 || writes!=2 || duration<5000 || duration>8000)return -47;
        return !after.rc || after.maskedOff()?0:-48;
    }
};
struct Log {
    unsigned step,fail,value,roots,gates,closed,restored;
    unsigned active[2],rate[2],running[2],after[2],ended[2],last[2];
    int rc,close;
};
// With CSID selected the IFE0 power island has already been opened.
// Only the two documented receiver branches can be leased. The PHY
// timer, every other RX consumer and both PLLs must remain parked.
template<class Io,bool csid=false> struct Clocks {
    static constexpr unsigned rcg(unsigned i){return csid ? Front::root[i?0:2] : root[i];}
    static constexpr unsigned cbcr(unsigned i){return csid ? Front::gate[i?2:3] : branch[i];}
    Io &b; ClockSet<Io> &group; Log &s;
    unsigned ownRoot=0,ownGate=0;
    bool unshared(){
        if(!group.opened || !up(b.cc(Top),b.cc(TopCfg)) || (b.cc(Branch[2])&(ClkOff|1))!=1)return false;
        const unsigned a=b.cc(Front::bank),c=b.cc(Front::bank+4);
        if(csid) {
            if(!up(a,c) || !(a&0x800) || (b.cc(Front::root[3])&(ClkOff|3)) ||
               (b.cc(Front::root[3]+4)&ConfigMask)!=1)return false;
            for(unsigned i=4;i<7;i++)if((b.cc(Front::gate[i])&(ClkOff|1))!=1)return false;
            for(auto x:branch)if(b.cc(x)&1)return false;
        }else if(!down(a,c))return false;
        for(auto x:peer)if((!csid || x!=cbcr(1)) && (b.cc(x)&1))return false;
        for(auto p:Front::pll)if(b.cc(p)&0x80000001u || b.cc(p+4))return false;
        return csid || !(b.cc(Front::gate[3])&1);
    }
    int fail(int rc,unsigned reg){s.fail=reg;s.value=b.cc(reg);return rc;}
    bool stable(){
        if(!unshared() || ownRoot!=2 || ownGate!=2)return false;
        for(unsigned i=0;i<2;i++){
            if((b.cc(cbcr(i))&(ClkOff|1))!=1 || b.cc(rcg(i)+4)!=1 ||
               (b.cc(rcg(i))&(ClkOff|3)))return false;
        }
        return true;
    }
    int start(){
        if(s.step || ownRoot || ownGate || !unshared())return -1;
        s.step=1;
        for(unsigned i=0;i<2;i++){
            if(b.cc(rcg(i))!=ClkOff || b.cc(rcg(i)+4))return fail(-2,rcg(i));
            if(b.cc(cbcr(i))!=ClkOff)return fail(-3,cbcr(i));
        }
        for(unsigned i=0;i<2;i++){
            s.step=2+i;
            if(!unshared() || b.cc(rcg(i))!=ClkOff || b.cc(rcg(i)+4) || b.cc(cbcr(i))!=ClkOff)
                return fail(-4,rcg(i));
            ++ownRoot;
            if(!group.root(rcg(i),1))return fail(-5,rcg(i));
            s.rate[i]=b.cc(rcg(i)+4);
            if(s.rate[i]!=1)return fail(-6,rcg(i)+4);
            ++s.roots;
        }
        for(unsigned i=0;i<2;i++){
            s.step=4+i;
            if(!unshared() || b.cc(cbcr(i))!=ClkOff)return fail(-7,cbcr(i));
            bool taken=false;
            const bool ok=group.gate(cbcr(i),true,false,&taken);
            if(taken)++ownGate;
            s.active[i]=b.cc(cbcr(i));s.running[i]=b.cc(rcg(i));
            if(!ok || !taken || (s.running[i]&(ClkOff|3)))return fail(-8,cbcr(i));
            ++s.gates;
        }
        s.step=6;
        return stable()?0:-9;
    }
    int stop(){
        int rc=0;
        while(ownGate){
            const unsigned i=--ownGate;
            if((b.cc(cbcr(i))&1) && !group.gate(cbcr(i),false))rc=-10;
            s.after[i]=b.cc(cbcr(i));
            if(s.after[i]!=ClkOff)rc=-11;else ++s.closed;
        }
        while(ownRoot){
            const unsigned i=--ownRoot;
            if(!unshared() || b.cc(cbcr(i))!=ClkOff || (b.cc(rcg(i))&(ClkOff|3))!=ClkOff ||
               (b.cc(rcg(i)+4)!=1 && b.cc(rcg(i)+4)!=0)){rc=-12;continue;}
            if(!group.root(rcg(i),0)){rc=-13;continue;}
            s.ended[i]=b.cc(rcg(i));s.last[i]=b.cc(rcg(i)+4);
            if(s.last[i] || s.ended[i]!=ClkOff)rc=-14;else ++s.restored;
        }
        return rc;
    }
};
}
}
