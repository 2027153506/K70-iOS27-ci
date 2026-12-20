// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline exclusion tests only, no capture hardware or pixel data.
#include "K70Imx355Domain.h"
#include "K70CameraReservation.h"
#include "K70CameraContext.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2;
static void accessTest(){
    using namespace IFE;
    constexpr uint64_t root=0x80400000,asid=2ull<<48;
    ArmSmmu4KContextImage image={Stage1,Wide,0x8080201c,0x38011,0xff44,0,0x1067,0,asid|root,asid};
    constexpr unsigned b=BankOffset;
    struct Write {unsigned offset;uint64_t value;unsigned size;};
    const Write plan[]={{b,0,4},{FormatReg,1,4},{TypeReg,Stage1,4},{b+16,image.tcr2,4},{b+48,image.tcr,4},
        {b+32,image.ttbr0,8},{b+40,image.ttbr1,8},{b+56,image.mair0,4},{b+60,0,4},{b+88,~0u,4},
        {Invalidate,2,4},{Sync,~0u,4},{b,image.sctlr,4},{b,0,4},{Invalidate,2,4},{Sync,~0u,4},
        {b+32,0,8},{b+40,0,8}};
    ContextWrites g={};
    assert(!g.start(image,0) && !g.start(image,root+16384) && !g.accept(b,0,4));
    auto wrong=image;wrong.ttbr1=0;
    assert(!g.start(wrong,root) && !g.complete());
    assert(g.start(image,root) && !g.start(image,root));
    for(unsigned i=0;i<18;i++){
        if(i==13)assert(g.stopping());
        if(i==16)assert(g.remove());
        auto w=plan[i];
        assert(!g.accept(w.offset+4096,w.value,w.size));
        assert(!g.accept(w.offset,w.value,12-w.size));
        assert(!g.accept(w.offset,w.value^2,w.size));
        if(i>0 && i<13){
            auto rollback=g;
            assert(rollback.accept(b,0,4) && rollback.accept(Invalidate,2,4) && rollback.accept(Sync,~0u,4));
            assert(rollback.rollback && !rollback.remove() && !rollback.complete());
        }
        assert(g.completed==i && g.accept(w.offset,w.value,w.size));
    }
    assert(g.complete() && !g.complete() && !g.accept(b,0,4));
}
struct Off {
    unsigned busy=0;
    unsigned cc(unsigned reg)const{
        if(reg==Top)return 1u<<31;
        if(reg==TopCfg)return 1u<<16;
        if(reg==busy)return 3;
        for(auto a:IFE::pd){
            if(a==reg)return 1;
            if(a+4==reg)return 1u<<15;
        }
        return 1u<<31;
    }
};
int main(){
    accessTest();
    IFE::Quiet q={};Off b;
    assert(q.sample(b));
    for(unsigned r:IFE::pd){
        b.busy=r;assert(!q.sample(b));
        b.busy=r+4;assert(!q.sample(b));
    }
    for(unsigned r:IFE::lite){b.busy=r;assert(!q.sample(b));}
    for(unsigned r:Front::gate){b.busy=r;assert(!q.sample(b));}
    sm8550_apps_smmu_domain d={};
    d.id0=0x48000060;d.id1=0x60000060;d.id2=0x1010;
    d.bank=IFE::Bank;d.asid=2;d.pages=128;d.count=2;
    d.slots[0]=9;d.slots[1]=10;d.sids[0]=0x800;d.sids[1]=0x820;
    d.free_slots=94;
    assert(IFE::candidate(d));
    for(unsigned i=0;i<128;i++){
        auto a=d;a.bank=i;assert(IFE::candidate(a)==(i==IFE::Bank));
        auto c=d;c.slots[1]=i;assert(IFE::candidate(c)==(i<96 && i!=9));
    }
    for(unsigned i=0;i<0x8000;i++){
        auto a=d;a.sids[0]=uint16_t(i);assert(IFE::candidate(a)==(i==0x800));
        auto c=d;c.sids[1]=uint16_t(i);assert(IFE::candidate(c)==(i==0x820));
    }
    auto a=d;a.asid=0;assert(!IFE::candidate(a));
    a=d;a.routed=true;assert(!IFE::candidate(a));
    a=d;a.pages=64;assert(!IFE::candidate(a));
    a=d;a.id2&=~4096u;assert(!IFE::candidate(a));
    a=d;a.id0&=~(1u<<30);assert(!IFE::candidate(a));
    a=d;a.count=1;assert(!IFE::candidate(a));
    IFE::Stats sample={};
    sample.bank=7;sample.asid=2;sample.freeCount=94;
    for(unsigned i=0;i<2;i++){
        sample.slot[i]=9+i;sample.original[i]=0x20000;sample.ctrl[i]=0x3f3f470e;sample.aux[i]=3;
        sample.tcr2[i]=0x38070;sample.mair[i]=0xdcff9337;sample.mair1[i]=0xd1a1ddf7;
    }
    assert(IFE::observedBank(sample));
    struct Reset {
        unsigned ctrl,aux=3,disabled=0;
        bool idle=true,valid=true,stuck=false;
        bool off()const{return idle;}
        bool noFault()const{return valid;}
        unsigned read(unsigned addr)const{
            assert(addr==IFE::BankOffset || addr==IFE::BankOffset+4);
            return addr==IFE::BankOffset?ctrl:aux;
        }
        void disableUnassigned(){
            assert(valid && idle && !(ctrl&1) && !disabled);
            ++disabled;if(!stuck)ctrl=0;
        }
    };
    for(unsigned i=0;i<18;i++){
        auto s=sample;s.step=3;s.pristine=1;s.first=0xa003;s.prior=3;
        Reset io={s.ctrl[0]};
        unsigned writes=0,off=IFE::BankOffset;
        switch(i){
            case 1:s.attach=-1;break;case 2:s.first=0;break;case 3:s.irq=1;break;
            case 4:s.fsr=1;break;case 5:s.enabled=true;break;case 6:s.translated=true;break;
            case 7:io.idle=false;break;case 8:io.valid=false;break;case 9:io.ctrl^=2;break;
            case 10:io.aux=1;break;case 11:off+=4;break;case 12:s.original[1]=0;break;
            case 13:s.pristine=0;break;case 14:s.tt[1]=1;break;case 15:writes=1;break;
            case 16:io.ctrl=s.ctrl[0]=s.ctrl[1]=0;break;case 17:io.stuck=true;break;
        }
        const int rc=IFE::park(io,s,off,writes);
        if(i==0 || i==16)assert(!rc && !io.ctrl && io.disabled==unsigned(i==0));
        else if(i==17)assert(rc==-36 && io.disabled==1 && io.ctrl);
        else assert(rc==-35 && !io.disabled);
    }
    for(unsigned i=0;i<128;i++)for(unsigned j=0;j<128;j++)for(unsigned n=93;n<99;n++){
        auto q=sample;q.slot[0]=i;q.slot[1]=j;q.freeCount=n;
        assert(IFE::observedBank(q)==((i==6 && j==7 && n==97) || (i==9 && j==10 && n==94)));
    }
    unsigned *rows[]={sample.slot,sample.original,sample.ctrl,sample.fs,sample.aux,sample.cbar,
        sample.cba,sample.tcr,sample.tcr2,sample.tt,sample.mair,sample.mair1};
    for(auto *w:rows)for(unsigned i=0;i<2;i++)for(unsigned bit=0;bit<32;bit++){
        w[i]^=1u<<bit;assert(!IFE::observedBank(sample));w[i]^=1u<<bit;
    }
    auto v=sample;
    for(unsigned i=0;i<2;i++){
        v.ctrl[i]=0x2f7f470e;v.tcr2[i]=0x1c060;
        v.mair[i]=0xdcdf9337;v.mair1[i]=0x91a9ddf7;
    }
    assert(IFE::observedBank(v));
    for(unsigned k=0;k<65536;k++){
        v.ctrl[0]=v.ctrl[1]=k;
        assert(IFE::observedBank(v)==!(k&1));
    }
    for(auto *w:rows){
        if(w==sample.ctrl || w==sample.tcr2 || w==sample.mair || w==sample.mair1)continue;
        unsigned a0=w[0],a1=w[1];w[0]^=1;w[1]^=1;
        assert(!IFE::observedBank(sample));w[0]=a0;w[1]=a1;
    }
    struct Context {
        unsigned format=0,type=0,ctrl=0,aux=3,stop=0,changes=0;
        bool quiet=true,owned=true,fault=false;
        bool noFault(){return !fault;}
        bool isolatedBank(){return owned;}
        bool off(){return quiet;}
        unsigned read(unsigned reg){
            if(reg==IFE::BankOffset)return ctrl;
            if(reg==IFE::BankOffset+4)return aux;
            if(reg==IFE::FormatReg)return format;
            assert(reg==IFE::TypeReg);return type;
        }
        void setFormat(){assert(!changes && !format && !type && !ctrl && quiet);if(++changes!=stop)format=1;}
        void setType(){assert(changes==1 && format==1 && !type && !ctrl && quiet);if(++changes!=stop)type=IFE::Stage1;}
        unsigned calls=0,flush=0;
        void setLocalAttribute(unsigned x){
            assert(x==(calls?3:1) && calls==flush && !ctrl && quiet && owned && !fault);
            if(++calls+2!=stop)aux=x;
        }
        bool syncLocal(unsigned &polls){
            assert(++flush==calls);
            polls=stop==7?0:stop==8?IFE::Budget+1:1;
            return stop!=flush+4;
        }
    };
    for(unsigned i=0;i<14;i++){
        Context c;IFE::Reservation hold={};IFE::Attribute attr={};
        assert(!hold.reserve(c,1,IFE::Stage1));
        assert(attr.change(c,hold,1) && attr.change(c,hold,2) && !attr.writes);
        switch(i){
            case 1:c.owned=false;break;case 2:c.ctrl=1;break;case 9:c.type=0;break;
            case 10:c.fault=true;break;case 11:c.format=0;break;
            case 12:c.quiet=false;break;case 13:c.aux=2;break;
            default:c.stop=i;
        }
        int rc=attr.change(c,hold,0);
        if(!rc){
            assert(c.aux==1 && !hold.parked(c) && attr.change(c,hold,0) && attr.writes==1);
            rc=attr.change(c,hold,1);
        }
        assert(c.calls==c.flush && c.calls==attr.writes);
        if(!i)assert(!rc && attr.synced==2 && hold.parked(c) && attr.change(c,hold,1));
        else if(i>=3 && i<=8)assert(rc && c.calls==1+unsigned(i==4 || i==6));
        else assert(rc && !c.calls);
    }
    for(unsigned i=0;i<3;i++)for(unsigned off=0;off<4096;off+=4){
        assert(IFE::localCommand(i,IFE::BankOffset+off,2)==(!i && off==0x610));
        assert(IFE::localCommand(i,IFE::BankOffset+off,~0u)==(i==1 && off==0x7f0));
        assert(!IFE::localCommand(i,IFE::BankOffset+off,0));
    }
    for(unsigned i=0;i<12;i++){
        Context c;IFE::Reservation hold={};unsigned fmt=1,kind=IFE::Stage1;
        switch(i){
            case 1:c.format=1;break;case 2:c.type=1;break;case 3:c.ctrl=1;break;case 4:c.aux=0;break;
            case 5:c.quiet=false;break;case 6:c.owned=false;break;case 7:c.fault=true;break;
            case 8:fmt=0;break;case 9:kind=0;break;case 10:c.stop=1;break;case 11:c.stop=2;break;
        }
        int rc=hold.reserve(c,fmt,kind);
        if(!i){
            assert(!rc && hold.parked(c) && hold.writes==2 && c.changes==2);
            assert(hold.reserve(c,fmt,kind) && c.changes==2);
            c.ctrl=1;assert(!hold.parked(c));c.ctrl=0;c.owned=false;assert(!hold.parked(c));
        }else assert(rc && !hold.held && c.changes==c.stop);
    }
    puts("PASS: IFE ownership fields, 65536 SCTLR low words, 768 single changes, disabled bank reservation, host only");
}
