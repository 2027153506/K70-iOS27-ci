// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only memory ownership checks. No credentials, samples or interrupts.
// Only the tail guard and cache line addresses are inspected.
#include "K70CameraTransfer.h"
#include <cassert>
#include <initializer_list>
#include <cstdio>
#include <cstdlib>
#include <cstring>
using namespace K70Imx;
using namespace K70Imx::Memory;
struct Port {
    uint8_t *bytes;
    unsigned line=64,ops=0,barriers=0,loseAt=~0u;
    bool draining=false,allowed=true,writer=true,wrong=false;
    bool permitted(unsigned e)const{return e==11 && allowed;}
    bool mapping(unsigned e,unsigned i,Mapped &b,DmaLease &l){
        if(!permitted(e) || i>=Buffers)return false;
        b={base(i),Alloc,e,true,true};l={e,0x800,0x20,true,true,writer,true};return true;
    }
    bool valid(const Window &w,const Mapped &m){
        return ops<loseAt && w.cpu==bytes && w.index==0 && w.wired && w.matches(m) && writer;
    }
    bool window(unsigned e,unsigned i,Window &w){
        if(!permitted(e) || i!=0)return false;
        w={bytes,Alloc,e,i,!wrong};return true;
    }
    bool drained(unsigned e)const{return e==11 && draining;}
    unsigned lineSize()const{return line;}
    void barrier(){++barriers;}
    void maintain(uint8_t *ptr,bool toCPU){
        assert(!toCPU && barriers==1 && ptr==bytes+uint64_t(ops)*line && ptr<bytes+MapBytes);
        ++ops;
    }
};
using Tx=Transfer<Port>;
static int never(void*,const uint8_t*,size_t,const Completed*){assert(false);return -1;}
static void bind(Pipe &p,Tx &t){
    p.epoch=11;p.acquired=unsigned(InitVfeRdi)+1;
    p.io.ctx=&t;p.io.sync=Tx::sync;p.io.lease=Tx::lease;p.io.get=Tx::get;t.opened=true;
    for(unsigned i=0;i<Buffers;i++)assert(!Tx::get(&t,&p.ring[i],i));
}
int main(){
    void *mem=nullptr;
    assert(!posix_memalign(&mem,LevelPage,Alloc) && mem);
    auto *b=static_cast<uint8_t*>(mem);
    std::memset(b+Bytes,0,Alloc-Bytes);
    for(unsigned line:{32u,64u,128u,256u}){
        Port io{b};io.line=line;Pipe p={};Tx t{p,io,&p,never,{},false};bind(p,t);
        Mapped m=p.ring[0];Window w={};
        assert(t.resolve(&m,w));
        assert(!Tx::sync(&t,&m,false) && io.ops==MapBytes/line && io.barriers==2);
        assert(!t.retire() && t.flow[0].tail(w));
        assert(Tx::sync(&t,&m,false)<0 && !t.flow[0].readable(w,m,{}));
        for(unsigned i=Bytes;i<MapBytes;i++){
            b[i]^=1;assert(!t.flow[0].tail(w));b[i]^=1;
        }
        for(unsigned i=MapBytes;i<Alloc;i++)assert(!b[i]);
        assert(Tx::consume(&t,&m,nullptr)<0);
        assert(Tx::sync(&t,&m,true)<0 && io.ops==MapBytes/line);
        assert(t.flow[0].state==Control::Quarantine);
        io.draining=true;
        assert(!t.retire());
        p.armed=1;--p.acquired;assert(!t.retire());
        p.armed=0;p.stuck=true;assert(!t.retire());
        p.stuck=false;io.allowed=false;assert(t.retire() && !t.opened);
    }
    for(unsigned fault=0;fault<16;fault++){
        Port io{b};Pipe p={};Tx t{p,io,&p,never,{},false};bind(p,t);
        Mapped m=p.ring[0];
        switch(fault){
        case 0:io.writer=false;break;
        case 1:io.allowed=false;break;
        case 2:m.iova+=LevelPage;break;
        case 3:m.guarded=false;break;
        case 4:m.generation++;break;
        case 5:m.capacity--;break;
        case 6:p.stuck=true;break;
        case 7:io.wrong=true;break;
        case 8:io.line=0;break;
        case 9:io.line=48;break;
        case 10:io.line=8192;break;
        case 11:p.armed=1;break;
        case 12:t.opened=false;break;
        case 13:p.ring[2].iova+=Page;break;
        case 14:io.bytes=b+1;break;
        case 15:p.frames=1;break;
        }
        assert(Tx::sync(&t,&m,false)<0 && !io.ops);
    }
    for(unsigned k=0;k<39;k++){
        Port io{b};Pipe p={};Tx t{p,io,&p,never,{},false};bind(p,t);
        io.loseAt=(k+1)*4096;
        if(io.loseAt>MapBytes/64)io.loseAt=MapBytes/64;
        assert(Tx::sync(&t,&p.ring[0],false)<0 && io.ops==io.loseAt && io.barriers==2);
        assert(t.flow[0].state==Control::Quarantine && !t.retire());
    }
    std::free(mem);
    puts("HOST ONLY: 4 cache line sizes, 1536 tail locations each, 16 refused handoffs, 39 interrupted operations, no pixels");
}
