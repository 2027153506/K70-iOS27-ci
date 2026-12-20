// SPDX-License-Identifier: BSD-2-Clause-Patent
// Link the real platform helpers against an in-memory register file to
// test scope, order and rejection. No hardware proof or image content.
#include "K70CameraRoute.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2::IFE;
using K70Slot2::Front::sids;
template<class Scope> struct FixtureAt {
    static constexpr unsigned begin=Scope::first;
    bool owned=true,quiet=true,healthy=true;
    unsigned skip=0,written=0,denied=0;
    unsigned values[4]={0,0,RouteFault,RouteFault};
    Scope scope={};
    sm8550_apps_smmu_domain d={};
    FixtureAt(){
        d.count=2;d.bank=Bank;d.asid=Asid;
        d.free_slots=begin==6?97u:94u;
        for(unsigned i=0;i<2;i++){d.slots[i]=begin+i;d.sids[i]=sids[i];}
        assert(scope.assigned(d));
    }
    bool holdsDomain(){return owned;}
    bool off(){return quiet;}
    bool noFault(){return healthy;}
    unsigned &at(unsigned a){
        unsigned slot=(a&0x3ff)/4;
        assert(!(a&3) && (a&~0x400u)<0xc00 && a>=0x800 && (slot==begin || slot==begin+1));
        return values[(slot-begin)+((a&0x400)>>9)];
    }
    unsigned read(unsigned a){return at(a);}
    void write(unsigned a,unsigned v){
        if(!scope.allowed(*this,a,v,d.routed)){++denied;return;}
        if(++written!=skip)at(a)=v;
    }
    bool detached(){
        return values[2]==RouteFault && values[3]==RouteFault && !values[0] && !values[1];
    }
    void exercise(){
        sm8550_apps_smmu_io bus={this,
            [](void *o,unsigned a){return static_cast<FixtureAt*>(o)->read(a);},
            [](void *o,unsigned a,unsigned v){static_cast<FixtureAt*>(o)->write(a,v);}};
        int rc=sm8550_apps_smmu_route(&bus,&d);
        if(skip>=1 && skip<=4){
            assert(rc && !d.routed && detached());
            // On a lost fourth write, the kit still emits all four
            // undo operations. Eight attempted writes cannot prove success.
            assert(scope.complete()==(skip==4) && !denied);
            return;
        }
        assert(!rc && d.routed && values[0]==0x80000800 && values[1]==0x80000820 &&
               values[2]==Bank && values[3]==Bank);
        healthy=false;
        sm8550_apps_smmu_unroute(&bus,&d);
        if(skip==5 || skip==7){
            assert(!d.routed && written==7 && denied==1 && !scope.complete() && !detached());
        }else assert(!d.routed && written==8 && !denied && scope.complete() && detached()==!skip);
    }
};
template<class Scope> static void test(){
    using Fixture=FixtureAt<Scope>;
    constexpr unsigned begin=Scope::first;
    Fixture current;
    unsigned accepted=0;
    for(unsigned a=0;a<128;++a)for(unsigned b=0;b<128;++b){
        auto view=current.d;
        view.slots[0]=a;view.slots[1]=b;
        if(Scope::assigned(view)){assert(a==begin && b==begin+1);++accepted;}
    }
    assert(accepted==1);
    for(unsigned i=0;i<7;++i){
        auto view=current.d;
        if(i==0)++view.bank;
        if(i==1)++view.free_slots;
        if(i==2)++view.asid;
        if(i==3)++view.count;
        if(i==4)++view.sids[0];
        if(i==5)++view.sids[1];
        if(i==6)view.slots[1]=begin;
        assert(!Scope::assigned(view));
    }
    // Lost writes must not be mistaken for detachment by the caller.
    // The platform supplies no return value on unroute.
    for(unsigned i=0;i<=8;i++){
        Fixture f;f.skip=i;f.exercise();
    }
    for(unsigned i=0;i<2;i++){
        const unsigned a=0x800+(begin+i)*4,b=0xc00+(begin+i)*4;
        for(unsigned j=0;j<32;j++){
            Fixture f;
            assert(!f.scope.allowed(f,b,Bank^(1u<<j),false));
            assert(f.scope.allowed(f,b,Bank,false));f.at(b)=Bank;
            assert(!f.scope.allowed(f,a,(0x80000000u|sids[i])^(1u<<j),false));
            assert(f.scope.allowed(f,a,0x80000000u|sids[i],false));
            assert(!f.scope.allowed(f,a,0x80000000u|sids[i],false));
            f.at(a)=0x80000000u|sids[i];
            assert(f.scope.allowed(f,b,RouteFault,true));
            // A failed fault transition prevents clearing the SMR.
            assert(!f.scope.allowed(f,a,0,true));
            f.at(b)=RouteFault;assert(f.scope.allowed(f,a,0,true));
        }
        for(unsigned j=0;j<6;j++){
            Fixture f;
            if(j==0)f.owned=false;
            if(j==1)f.healthy=false;
            if(j==2)f.quiet=false;
            if(j==3)f.at(a)=1;
            if(j==4)f.at(b)=4;
            assert(!f.scope.allowed(f,b,Bank,j==5));
        }
    }
    for(unsigned slot=0;slot<128;slot++)if(slot!=begin && slot!=begin+1){
        Fixture f;
        assert(!f.scope.allowed(f,0x800+4*slot,0x80000800,false));
        assert(!f.scope.allowed(f,0xc00+4*slot,7,false));
    }
    std::printf("HOST ONLY: two exact SMRs, readback failures, stale ownership, 126 excluded slots, first=%u, 16383 wrong pairs\n",begin);
}
int main(){
    test<StreamWrites>();test<PoweredStreamWrites>();
}
