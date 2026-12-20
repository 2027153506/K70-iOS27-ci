// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host register rollback only. No sample or pixel input.
#include "K70CameraMeter.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
using namespace K70Slot2;
struct Port {
    unsigned r[0x600/4]={},writes=0,fail=0,denied=0;
    bool loss=false;
    Port(){
        r[Csid::VcDt/4]=Csid::pathWord;
        r[Csid::Cfg1/4]=Csid::layoutWord;
        r[Csid::Pattern/4]=1;
        r[0x58c/4]=0xfff;
    }
    bool meterOwned()const{return !denied;}
    unsigned csid(unsigned a)const{assert(!(a&3) && a<sizeof r);return r[a/4];}
    void pause(){}
    bool programMeter(unsigned i,bool back){
        const unsigned reg=Meter::field[i],to=back?Meter::inactive[i]:Meter::active[i];
        assert(Meter::allowed(i,reg,r[reg/4],to) && !denied && !csid(Csid::Ctrl));
        bool drop=++writes==fail;
        if(!drop || loss)r[reg/4]=to;
        return !drop;
    }
};
int main(){
    for(bool loss:{false,true})for(unsigned fail=1;fail<=4;fail++){
        Port io;io.loss=loss;io.fail=fail;
        Meter::Log s={};Meter::Trial<Port> q={io,s};
        assert((q.start()!=0)==(fail<=2));
        assert((q.stop()!=0)==(fail>=3));
        assert(!q.stop() && q.match(0) && s.restored==s.attempt);
    }
    constexpr unsigned inputs[]={Csid::VcDt,Csid::Cfg1,Csid::Ctrl,Csid::Period,Csid::Pattern,
        Meter::Expected,Meter::Format,0x7c,0x8c,0x9c,0xec};
    for(unsigned offset:inputs)for(unsigned bit=0;bit<32;bit++){
        Port io;io.r[offset/4]^=1u<<bit;
        Meter::Log s={};Meter::Trial<Port> q={io,s};
        assert(q.start() && !io.writes && !q.stop());
    }
    for(unsigned i:{0x588u,0x58cu,0x590u,0x520u,0x524u,0x594u,0x598u,0x5a4u,0x5a8u}){
        Port io;Meter::Log s={};Meter::Trial<Port> q={io,s};
        assert(!q.start() && q.idle());io.r[i/4]^=1;
        assert(!q.idle());io.denied=1;
        assert(q.stop() && io.writes==2);
        io.denied=0;
        assert(!q.stop() && q.start()!=0 && q.match(0) && io.writes==4);
    }
    puts("host format gate: 352 initial faults, 8 lost write cases, 9 non-idle counters");
}
