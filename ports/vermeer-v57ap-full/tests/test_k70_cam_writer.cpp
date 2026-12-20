// SPDX-License-Identifier: BSD-2-Clause-Patent
// Verify the inert writer setup can neither arm nor enqueue any address.
#include "K70CameraWriter.h"
#include <cassert>
#include <cstdio>
namespace W=K70Slot2::Writer;
struct Host {
    unsigned changes=0,fail=0,amount[8]={};
    unsigned busy=1,drift=8;
    bool live=true,posted=false;
    bool online(){return live;}
    void wait(){if(drift<8)amount[drift]^=1;}
    Host(){for(unsigned j=0;j<8;j++)amount[j]=W::settings[j].value^1;}
    unsigned read(unsigned reg){
        assert(live);
        for(unsigned j=0;j<8;j++)if(reg==W::settings[j].reg)return amount[j];
        if(reg==busy)return 1;
        if(!reg)return 0x30010000;
        if(reg==4)return 0x7c80011a;
        if(reg==0xc00)return 0x30000000;
        if(reg==W::Cfg)return 0x10;
        return 0;
    }
    bool update(unsigned reg,unsigned v){
        assert(live && W::selectable(reg) && reg!=W::Cfg && reg!=W::Address && reg!=W::FrameInc);
        bool bad=++changes==fail;
        if(!bad || posted){
            for(unsigned i=0;i<8;i++)if(reg==W::settings[i].reg)amount[i]=v;
        }
        return !bad;
    }
};
int main(){
    unsigned count=0;
    for(unsigned reg=0;reg<0xf000;reg++)count+=W::selectable(reg);
    assert(count==8);
    unsigned block[]={0,4,0xc00,W::Cfg,0x44,0x48,0xc28,0xc2c,0x2528,W::Consumed};
    for(auto b:block){
        Host h;h.busy=b;W::Log s={};W::Setup<Host> g={h,s};
        assert(g.prepare() && !g.restore() && !h.changes);
    }
    for(unsigned i=0;i<8;i++){
        Host h;h.drift=i;W::Log s={};W::Setup<Host> g={h,s};
        assert(g.prepare()==-4 && !h.changes && s.fail==W::settings[i].reg);
        assert(s.reads[0]==8 && s.reads[1]==8 && !g.restore() && !h.changes);
        Host h2;h2.amount[i]=~0u;W::Log t={};W::Setup<Host> u={h2,t};
        if(i==4 || i==6)assert(!u.prepare() && !u.restore() && h2.amount[i]==~0u);
        else assert(u.prepare()==-2 && !u.restore() && !h2.changes && t.fail==W::settings[i].reg);
    }
    {
        Host h;for(auto &a:h.amount)a=0;
        h.amount[4]=h.amount[6]=~0u;
        W::Log t={};W::Setup<Host> g={h,t};
        assert(!g.prepare() && t.changed==0x53 && t.verified==8);
        assert(!g.restore() && t.restored==8 && h.changes==8);
        assert(h.amount[4]==~0u && h.amount[6]==~0u);
    }
    for(unsigned i=0;i<=16;i++)for(unsigned j=0;j<2;j++){
        Host h;h.fail=i;h.posted=j;
        W::Log s={};W::Setup<Host> g={h,s};
        int rc=g.prepare(),stop=g.restore();
        if(!i)assert(!rc && !stop && s.step==3 && s.verified==8 && s.restored==8);
        if(i && i<=8)assert(rc && !stop);
        if(i>8)assert(!rc && stop);
        if(!stop)for(unsigned k=0;k<8;k++)assert(h.amount[k]==(W::settings[k].value^1));
    }
    Host h;h.live=false;W::Log s={};W::Setup<Host> g={h,s};
    assert(g.prepare() && !g.restore() && !h.changes);
    puts("host VFE780: isolated geometry only, no address/enable registers, busy/mismatch and 32 rollback cases");
}
