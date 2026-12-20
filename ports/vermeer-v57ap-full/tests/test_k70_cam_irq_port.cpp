// SPDX-License-Identifier: BSD-2-Clause-Patent
// Register tests only. No pixels, buffer writes or device access.
#include "K70CameraIrqPort.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
namespace IRQ=K70Slot2::RdiIrq;
namespace I=K70Imx::Irq780;
struct Pins {
    unsigned read[0x1d00/4]={},reads=0,ack=0,masks=0,wakes=0,fail=0,errors=0,bus=0;
    unsigned reg[8]={},value[8]={};
    bool present=true,masked=true;
    uint64_t tick=100;
    unsigned &word(unsigned off){assert(!(off&3) && off<0xd00);return read[(0x1000+off)/4];}
    Pins(){
        // Register expectations from the disabled real receiver profile.
        word(0x80)=0x182107;word(0xa0)=0x1bfb800;word(0xf0)=0x1098601d;word(0x90)=0x4000;
    }
    bool owned(unsigned g){return present && g==42;}
    bool syncedAndMasked(unsigned g){return g==42 && masked;}
    unsigned translationErrors(){return errors;}
    bool maskDecoder(unsigned g){assert(g==42);++masks;masked=true;return true;}
    uint64_t ticks(){return ++tick;}
    void signalWorker(){++wakes;}
    unsigned frontRead(unsigned off){
        assert(off==0xc28 || off==0x2574);
        return off==0xc28?bus:0x6b00;
    }
    unsigned wrapperRead(unsigned off){
        assert(off>=0x1000 && off<0x1d00 && !(off&3));++reads;
        return read[off/4];
    }
    bool acknowledge(unsigned g,unsigned off,unsigned bits){
        assert(owned(g) && ack<8 && bits && !errors);
        assert(off==0x1084 || off==0x10f4 || off==0x1094 || off==0x1014);
        reg[ack]=off;value[ack++]=bits;
        return ack!=fail;
    }
    void sof(){
        word(0x7c)=0x100;word(0xec)=0x10;
        word(0x594)=33;word(0x598)=4;
    }
};
using Port=IRQ::Port<Pins>;
int main(){
    for(unsigned i=0;i<13;i++){
        Pins w{};Port p{w};IRQ::Queue queue{};
        if(i<4)w.word(IRQ::status[i])=1;
        else if(i<8)w.word(RdiArm::plan[i-3].reg)^=1;
        else if(i==8)w.present=false;
        else if(i==9)w.masked=false;
        else if(i==10)w.errors=1;
        else if(i==11)w.bus=1;
        assert(queue.begin(p,42)==(i==12));
        assert(!w.ack && !queue.begin(p,0) && !queue.begin(p,41));
    }
    {
        Pins w{};Port p{w};IRQ::Queue queue{};
        assert(queue.begin(p,42));
        unsigned reads=w.reads;
        assert(p.csid(0x80)==~0u && p.csid(0x1594)==~0u && p.csid(1)==~0u && p.vfe(0x2500)==~0u);
        assert(reads==w.reads);
        for(unsigned i=0;i<5;i++)for(unsigned b=0;b<32;b++){
            if(i<4)w.word(IRQ::status[i])=1u<<b;
            if(i>=4 || !(IRQ::accepted[i]&(1u<<b)))assert(!p.clear(42,i,1u<<b));
            assert(!p.clear(41,i,1u<<b) && !p.clear(42,i,0));
            if(i<4)w.word(IRQ::status[i])=0;
        }
        assert(!w.ack && !p.commit(41));
        w.masked=false;
        w.sof();assert(!queue.irq(p));
        IRQ::Timeline t{};t.gen=42;
        IRQ::Observation v{};assert(queue.pop(42,v)==1 && t.valid(v));
        assert(v.first==((4ull<<32)|33) && !v.last && !v.edge.consumed);
        assert(w.ack==3 && w.reg[0]==0x1084 && w.value[0]==0x100 &&
              w.reg[1]==0x10f4 && w.value[1]==0x10 && w.reg[2]==0x1014 && w.value[2]==1);
        w.ack=0;w.word(0xec)=8;w.word(0x5a4)=99;w.word(0x5a8)=4;
        assert(!queue.irq(p) && queue.pop(42,v)==1 && t.valid(v) && v.last==((4ull<<32)|99));
        w.ack=0;w.word(0x7c)=0x2000;w.word(0xec)=0;w.word(0x8c)=0x4000;
        w.word(0x588)=0xdead;w.word(0x520)=77;w.word(0x524)=88;
        assert(!queue.irq(p) && queue.pop(42,v)==1 && t.valid(v));
        assert(v.edge.consumed==0x6b00 && v.shape==0xdead && v.ping==77 && v.pong==88);
        assert(w.ack==3 && w.reg[0]==0x1084 && w.value[0]==0x2000 && w.reg[1]==0x1094 &&
               w.value[1]==0x4000 && w.reg[2]==0x1014 && w.value[2]==1);
        assert(!w.masks && w.wakes==3 && queue.close(p,42) && w.masks==1);
    }
    for(unsigned i=1;i<=6;i++){
        Pins w{};Port p{w};IRQ::Queue queue{};IRQ::Observation v{};
        assert(queue.begin(p,42));
        w.masked=false;w.sof();
        if(i<=3)w.fail=i;
        if(i==4)w.errors=1;
        if(i==5)w.word(0x7c)|=1;
        if(i==6)w.word(0xec)|=RdiArm::I::RdiErrors;
        assert(queue.irq(p)<0 && queue.pop(42,v)<0 && !v.generation);
        assert(w.ack==(i<=3?i:0) && w.masks==1 && w.wakes==1);
    }
    puts("HOST ONLY: decoder offsets, W1C ownership, ordered IRQ queue, 12 invalid initial conditions and six aborts");
}
