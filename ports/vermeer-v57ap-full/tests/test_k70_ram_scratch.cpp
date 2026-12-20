// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70RamScratch.h"
#include <cassert>
#include <cstdlib>
#include <cstdio>
#include <vector>
#include <array>
#include <algorithm>
#include <random>
using namespace K70Scratch;
struct S {
    uint64_t bytes=Size;
    uint8_t kept[Page]={};
    const uint8_t *find(uint64_t n)const{return n==65536||n==Pages-1?kept:nullptr;}
};
struct IO {
    uint8_t data[32768]={};
    unsigned alloc=0;
    size_t used=0;
    unsigned deny=0,limit=32768;
    void *zero(size_t n){if(++alloc==deny)return nullptr;used+=n;return calloc(1,n);}
    void release(void *p,size_t n){assert(p && n<=used);used-=n;free(p);}
    uint64_t read(uint64_t at,void *p,uint64_t n){assert(at+n<=sizeof data);n=std::min(n,(uint64_t)limit);memcpy(p,data+at,n);return n;}
    uint64_t copy(uint64_t at,const void *p,uint64_t n){assert(at+n<=sizeof data);n=std::min(n,(uint64_t)limit);memcpy(data+at,p,n);return n;}
};
int main(){
    Volume v={}; S s={};IO a={};bool oom=false;
    assert(Volume::maxResident==768ull*1024*1024 && K70_SCRATCH_SOFT_BYTES==448ull<<20);
    assert(k70_scratch_stop(0,0)==0 && k70_scratch_stop(0,1)==2);
    for(uint64_t i=0;i<=Volume::maxResident+Page;i+=2048){
        assert(k70_scratch_stop(i,0)==int(i>=K70_SCRATCH_SOFT_BYTES));
        assert(k70_scratch_stop(i,1)==2);
    }
    assert(k70_scratch_stop(K70_SCRATCH_SOFT_BYTES-1,0)==0);
    assert(k70_scratch_stop(UINT64_MAX,0)==1);
    assert(k70_scratch_stop(UINT64_MAX,1)==2);
    // Reaching the stop threshold must not reject the filesystem's final I/O.
    v.count=K70_SCRATCH_SOFT_BYTES/Page;
    assert(v.transfer(s,true,0,512,a,oom)==512 && !oom && v.used()>K70_SCRATCH_SOFT_BYTES);
    assert(k70_scratch_stop(v.used(),0)==1 && v.count==K70_SCRATCH_SOFT_BYTES/Page+1);
    v.destroy(a);assert(!a.used && v.used()==0);
    puts("HOST ONLY: soft limit at 448 MiB, 320 MiB held for closure, 768 MiB hard limit unchanged");
    memset(s.kept,0x47,Page);
    for(unsigned i=1;i<=3;++i){
        a={};a.deny=i;assert(!v.transfer(s,true,0,1,a,oom)&&oom&&v.count==0);
        v.destroy(a);assert(!a.used);
    }
    a={};assert(!v.transfer(s,true,Size-4095,4096,a,oom)&&!oom&&!a.used);
    assert(!v.transfer(s,true,UINT64_MAX-10,16,a,oom)&&!a.used);
    assert(!v.transfer(s,true,0,0,a,oom)&&!a.used);
    s.bytes-=Page;assert(!v.transfer(s,true,0,1,a,oom));s.bytes+=Page;
    for(uint64_t index:{uint64_t(256),uint64_t(65536),Pages-1}){
        uint64_t off=index*Page-Page;
        assert(v.transfer(s,false,off,2*Page,a,oom)==2*Page);
        assert(a.data[0]==0&&a.data[Page]==(index==256?0:0x47));
        memset(a.data,0x92,1024);
        assert(v.transfer(s,true,off+Page-512,1024,a,oom)==1024);
        assert(v.transfer(s,false,off,8192,a,oom)==8192);
        assert(!a.data[0]&&a.data[3584]==0x92&&a.data[4607]==0x92&&a.data[4608]==(index==256?0:0x47));
        assert(s.kept[0]==0x47);
    }
    a.limit=17;assert(v.transfer(s,true,0,512,a,oom)==17&&!oom);
    assert(v.transfer(s,false,0,512,a,oom)==17&&!oom);
    v.destroy(a);assert(!a.used);a={};
    a.deny=4;assert(v.transfer(s,true,0,8192,a,oom)==4096&&oom&&v.count==1);
    v.destroy(a);assert(!a.used);a={};
    v.count=Volume::maxResident/Page;assert(!v.transfer(s,true,0,1,a,oom)&&oom&&!a.used);
    v.count=0;
    std::vector<uint8_t> witness(3*1024*1024);
    std::mt19937 rng(701355);
    for(int i=0;i<6400;++i){
        const unsigned len=((rng()%40)+1)*512;
        const auto off=512*(rng()%((witness.size()-len)/512));
        bool write=rng()%2;
        if(write){for(unsigned j=0;j<len;++j)a.data[j]=uint8_t(rng());memcpy(witness.data()+off,a.data,len);}
        assert(v.transfer(s,write,off,len,a,oom)==len&&!oom);
        if(!write)assert(!memcmp(witness.data()+off,a.data,len));
    }
    assert(a.used==v.count*Page+v.metadata);
    v.destroy(a);assert(!a.used&&!v.metadata&&!v.count);
    v.destroy(a);
    assert(v.transfer(s,false,Size-512,512,a,oom)==512&&a.data[0]==0x47&&!a.used);
    puts("PASS 30 GiB sparse scratch only: 6400 operations, COW, bounds, short reads/writes, memory limits, released pages");
}
