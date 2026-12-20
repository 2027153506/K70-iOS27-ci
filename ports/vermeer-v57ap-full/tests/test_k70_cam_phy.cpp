// SPDX-License-Identifier: BSD-2-Clause-Patent
// Clock ownership and unwind only, no fake CSI data.
#include "K70CameraPhy.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
#include "K70CamPhyHost.h"
using Host=CameraClockHarness;
int main(){
    struct Reader {
        unsigned nonzero=1,reads=0;
        bool good=true;
        void wait(){}
        bool online(){return good;}
        unsigned read(unsigned x){
            assert(x==Rx::Lane || x==Rx::Ctrl || (x>=Rx::Status && x<=Rx::Status+40) ||
                   (x>=0x102c && x<=0x1054));
            ++reads;return x==nonzero?1:0;
        }
    };
    for(unsigned i=0;i<25;i++){
        Reader r;Rx::Probe p={};
        if(i==1)r.nonzero=Rx::Lane;
        if(i==2)r.nonzero=Rx::Ctrl;
        if(i>2)r.nonzero=(i<=13?Rx::Status:0x102c)+4*((i-3)%11);
        assert(p.probe(r)==(i?-5:0) && p.count==2 && r.reads==48);
        if(i>=3)for(auto &a:p.sample)for(unsigned j=0;j<11;j++){
            assert(a.raw[j]==unsigned(i==3+j));
            assert(a.enable[j]==unsigned(i==14+j));
        }
        assert(p.probe(r)==-1 && r.reads==48);
        Rx::Probe no={};r.good=false;assert(no.probe(r)==-1 && r.reads==48);
    }
    struct Mux {
        unsigned changes=0,ctrl=0,mode=0,pass=0;
        bool online(){return true;}
        unsigned read(unsigned reg){
            if(reg==Rx::Ctrl)return ctrl;
            if(reg==Rx::Lane)return unsigned(mode==1);
            assert(reg>=Rx::Version && reg<=Rx::Version+12 && ctrl==2);
            if(mode==2)return 0;
            if(mode==3)return 0xff;
            if(mode==4)return 0x100;
            return 1+reg-Rx::Version+(mode==5?pass:0);
        }
        void wait(){++pass;}
        bool revision(bool on){++changes;ctrl=on?Rx::SelectRevision:0;return !(on && mode==6);}
    };
    for(unsigned i=0;i<8;i++){
        Rx::Identification id={};Rx::Probe p={};p.count=2;
        if(i==7)p.sample[1].mask=1;
        Mux m;m.mode=i;
        assert((id.select(m,p)==0)==(i==0));
        assert(!id.stop(m) && !m.ctrl && m.changes==(i==1 || i==7?0u:2u));
    }
    struct Masked: Mux{
        unsigned read(unsigned reg){
            if(reg==Rx::Common || reg==Rx::Common+0x28)return 0;
            if(reg>=Rx::Status && reg<=Rx::Status+40)return 255;
            if(reg>=0x102c && reg<=0x1054)return 0;
            if(!ctrl && reg>=Rx::Version && reg<=Rx::Version+12)return 255;
            return Mux::read(reg);
        }
    };
    for(unsigned mode=0;mode<7;mode++){
        Masked m;m.mode=mode;Rx::Probe p={},post={};Rx::Identification z={};
        p.rc=p.probe(m);assert(p.rc==-5 && p.maskedOff()==(mode!=1));
        assert(z.select(m,p)==-10 && !m.changes);
        if(mode==1){assert(z.poweredDown(m,p)==-21 && !m.changes);continue;}
        for(unsigned i=0;i<2;i++)for(unsigned j=0;j<11;j++){
            auto cp=p;cp.sample[i].raw[j]^=1;
            assert(z.poweredDown(m,cp)==-21 && !m.changes);
            cp=p;cp.sample[i].enable[j]=1;
            assert(z.poweredDown(m,cp)==-21 && !m.changes);
        }
        assert(!z.poweredDown(m,p)==(mode==0));
        assert(!z.finishCold(m,post) && !m.ctrl && post.maskedOff() && m.changes==2);
        assert(z.poweredDown(m,p)==-21 && m.changes==2);
    }
    struct ResetPort: Masked{
        unsigned value=0,cmd=0,flaw=0;
        unsigned read(unsigned reg){
            if(reg==Rx::Common)return value;
            if(reg==Rx::Ctrl && cmd==2 && flaw==5)return 1;
            if(reg>=Rx::Status && reg<=Rx::Status+40 && cmd==2 && flaw==1)return 0;
            return Masked::read(reg);
        }
        void reset(bool active){
            assert((cmd==0)==active && cmd<2 && !ctrl);
            value=unsigned(active || flaw==4);++cmd;
        }
        unsigned hold(){assert(cmd==1 && value==1);return flaw==2?4999u:flaw==3?8001u:6000u;}
    };
    for(unsigned fault=0;fault<10;fault++){
        ResetPort port;port.flaw=fault;
        Rx::Probe recent={};recent.rc=recent.probe(port);assert(recent.maskedOff());
        Rx::Identification confirmed={};
        confirmed.verified=confirmed.cold=confirmed.restored=1;
        confirmed.count=2;confirmed.raw[0]=confirmed.raw[1]=0x40010000;
        if(fault==6)confirmed.raw[1]=1;
        if(fault==7)confirmed.close=-1;
        if(fault==8)recent.sample[0].enable[10]=2;
        if(fault==9)port.value=1;
        Rx::Reset check={};
        assert((check.cycle(port,confirmed,recent)==0)==(fault<2));
        assert(port.cmd==(fault<6?2u:0u));
        if(fault<2)assert(check.after.maskedOff()==(fault==0));
        assert(check.cycle(port,confirmed,recent));
    }
    for(unsigned i=0;i<=12;i++){
        Host h;ClockLog l={};ClockSet<Host> g={h,l};g.opened=true;
        Rx::Log s={};Rx::Clocks<Host> test={h,g,s};h.drop=i;
        int rc=test.start();
        if(!rc)assert(test.stable());
        else assert(i>=1 && i<=6);
        int end=test.stop();
        if(!i)assert(!rc && !end && s.gates==2 && s.closed==2 && s.restored==2 && h.calls==12);
        if(!end)for(unsigned j=0;j<2;j++)
            assert(h.cc(Rx::branch[j])==ClkOff && h.cc(Rx::root[j])==ClkOff && !h.cc(Rx::root[j]+4));
        if(i==1 || i==3 || i==5 || i==6)assert(rc);
        if(i==7 || i==8 || i==9 || i==11)assert(end);
    }
    auto reject=[](unsigned x,unsigned value){
        Host h;ClockLog l={};ClockSet<Host> g={h,l};g.opened=true;
        Rx::Log s={};Rx::Clocks<Host> a={h,g,s};
        h.v[x/4]=value;assert(a.start() && !h.calls && !a.stop() && !h.calls);
    };
    for(auto x:Rx::peer)reject(x,1);
    for(auto x:Rx::root){reject(x,0);reject(x+4,1);}
    for(auto x:Rx::branch)reject(x,1);
    for(auto p:Front::pll){reject(p,1);reject(p+4,1);}
    reject(Top,1);reject(Front::bank,0xf822f800);reject(Front::gate[3],1);
    for(unsigned i=0;i<=12;i++){
        Host h(true);ClockLog l={};ClockSet<Host> g={h,l};g.opened=true;
        Rx::Log s={};Rx::Clocks<Host,true> c={h,g,s};h.drop=i;
        const int rc=c.start();
        if(!rc)assert(c.stable());
        else assert(i>=1 && i<=6);
        const int end=c.stop();
        if(!i)assert(!rc && !end && s.gates==2 && s.closed==2 && s.restored==2 && h.calls==12);
        if(!end)for(unsigned j=0;j<2;j++)
            assert(h.cc(c.cbcr(j))==ClkOff && h.cc(c.rcg(j))==ClkOff && !h.cc(c.rcg(j)+4));
        if(i==1 || i==3 || i==5 || i==6)assert(rc);
        if(i==7 || i==8 || i==9 || i==11)assert(end);
    }
    auto blocked=[](unsigned x){
        Host h(true);ClockLog l={};ClockSet<Host> g={h,l};g.opened=true;
        Rx::Log s={};Rx::Clocks<Host,true> c={h,g,s};
        h.v[x/4]^=1;assert(c.start() && !h.calls && !c.stop() && !h.calls);
    };
    for(auto x:Rx::peer)blocked(x);
    for(auto x:Front::gate)blocked(x);
    blocked(Front::bank);blocked(Top);blocked(0x1101c);blocked(0x13ca8);blocked(0x11294);
    puts("host only: CSID0 two XO gates, 12 write failures, 21 peer/state conflicts");
    puts("host only: PHY2 XO branch ownership, peer conflicts, partial writes and reverse shutdown");
}
