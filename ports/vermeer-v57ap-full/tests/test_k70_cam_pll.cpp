// SPDX-License-Identifier: BSD-2-Clause-Patent
// Register vectors for the isolated camera clock state machine only.
#include "K70CameraPll.h"
#include <cassert>
#include <cstdio>
namespace P=K70Slot2::CamPll;
struct Sources {
    unsigned live=0,other=0,unexpected=0,calls=0;
    unsigned cc(unsigned off){
        using namespace K70Slot2;
        if(off==Front::bank)return 1;
        if(off==Front::bank+4)return 0x8000;
        for(auto k:Front::gate)if(off==k)return other==k?1:ClkOff;
        for(auto k:P::consumers){
            if(k==off)return k!=live?ClkOff:
                (unexpected==7?(++calls&1?0:ClkOff):(unexpected==4?1:unexpected==5?2:0));
            if(k+4==off)return k!=live?0:unexpected==6?~0u:unexpected<4?unexpected<<8:0;
        }
        assert(false);return 0;
    }
};
static void parking(){
    static_assert(sizeof(P::consumers)/4==42,"RCGR inventory");
    for(auto reg:P::consumers){
        Sources s;s.live=reg;
        for(unsigned j=0;j<=7;j++){
            P::Parking p={};s.unexpected=j;
            assert(p.check(s)==(j==0) && p.scans==(j==0));
            assert(p.off==(j?reg:0u));
        }
    }
    for(auto reg:K70Slot2::Front::gate){
        Sources s;s.other=reg;
        P::Parking p={};assert(!p.check(s) && p.off==reg);
    }
}
struct Host {
    unsigned id=0,r[15]={0x100,0,4,0,0,0,1,0x805,0x20485699,0x182261,0x82aa299c,0,0,0x8000,0x32};
    unsigned writes=0,omit=0,us=0,cycles=0;
    bool live=true,idle=true,timeout=false,refuse=false;
    bool powered(){return live;}
    bool parked(){return idle;}
    uint64_t time(){return us;}
    void wait(){us+=5;}
    unsigned cc(unsigned reg){
        unsigned i=reg-id*0x3000;
        assert(!(i&3) && i<sizeof r);return r[i/4];
    }
    void set(unsigned reg,unsigned v){
        assert(idle && live);
        unsigned i=reg-id*0x3000;
        assert(!(i&3) && i<sizeof r);
        if(++writes==omit)return;
        if(i==0){
            if(v&1)assert((r[0]&P::Lock) && r[1] && (r[6]&7)==7);
            r[0]=(r[0]&~5u)|(v&5u);
        }else if(i==4){
            assert(v<=1);
            if(v){
                assert((r[0]&5)==4 && r[4]==P::target[id].l && r[5]==P::target[id].alpha);
                ++cycles;
                if(!timeout){r[0]|=P::Lock;r[0]&=~P::Calibration;}
            }else if(!refuse)r[0]&=~P::Lock;
            r[1]=v;
        }else{
            bool ok=false;for(unsigned k:P::regs)ok|=i==k;
            assert(ok && (i==0x18 || !(r[0]&P::Reset)));
            r[i/4]=v;
        }
    }
};
int main(){
    parking();
    for(unsigned id=0;id<2;id++){
        Host hw;hw.id=id;P::Receipt s={};P::Source<Host> pll={hw,s,id};
        assert(!pll.start() && pll.stable() && hw.cycles==2 && s.stage==5);
        hw.idle=false;assert(pll.stop()==-11 && pll.owned);
        hw.idle=true;
        assert(!pll.stop() && !pll.owned && s.restored==7 && !hw.r[1] && !hw.r[0]);
        Host cold;
        for(unsigned k=1;k<15;k++)assert(hw.r[k]==cold.r[k]);
        for(unsigned n=0;n<15;n++)for(unsigned b=0;b<32;b++){
            Host f;f.id=id;f.r[n]^=1u<<b;
            P::Receipt r={};P::Source<Host> u={f,r,id};
            assert(u.start()<0 && !f.writes && !u.owned);
        }
        for(unsigned k=0;k<4;k++){
            Host x;x.id=id;x.live=k!=0;x.idle=k!=1;x.timeout=k==2;x.refuse=k==3;
            P::Receipt r={};P::Source<Host> u={x,r,id};
            assert(u.start() && !u.stable());
            if(k<2)assert(!x.writes);
            if(k==3)assert(u.stop()<0 && u.owned);
            else assert(!u.stop() && !u.owned);
        }
        for(unsigned k=1;k<=hw.writes;k++){
            Host x;x.omit=k;x.id=id;
            P::Receipt r={};P::Source<Host> u={x,r,id};
            const int rc=u.start();
            if(!rc)assert(u.stable());
            int end=u.stop();
            if(!end){
                assert(!u.owned && !(x.r[0]&(P::Lock|5)));
                for(unsigned j=1;j<15;j++)assert(x.r[j]==cold.r[j]);
            }else assert(u.owned);
        }
    }
    puts("host PLL0/3: 960 changed initial bits, missing votes, busy domains, lock timeout, failed register writes and shutdown");
}
