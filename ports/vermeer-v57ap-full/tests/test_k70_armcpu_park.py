"""Compile actual ArmCpu registration and dispatch logic against a local register file."""
from pathlib import Path
import os,runpy,shlex,subprocess,sys,tempfile
T=Path(__file__).resolve().parent
src=T.parents[2]/'src/UniXNU/drivers/ArmCpu'
m=runpy.run_path(str(T.parent/'scripts/k70_camera_spi.py'))
harness=r'''
#include <atomic>
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <mutex>
#include <thread>
using IOReturn=int;
using IOLock=std::mutex;
static IOLock *IOLockAlloc(){return new std::mutex;}
static void IOLockFree(IOLock *l){delete l;}
static void IOLockLock(IOLock *l){l->lock();}
static void IOLockUnlock(IOLock *l){l->unlock();}
enum {kIOReturnNotReady=1,kIOReturnBadArgument,kIOReturnExclusiveAccess,kIOReturnNoResources,
      kIOReturnTimeout,kIOReturnNotFound,kIOReturnSuccess=0};
alignas(64) static uint32_t regs[0x9000/4];
static uintptr_t gDist=reinterpret_cast<uintptr_t>(regs);
static bool armcpu_gic_ready=true;
static uint32_t setCount,stores,late,lateAt;
constexpr unsigned id=633,word=id/32*4,bit=1u<<(id%32),kIpiSpiBase=1008;
static uint32_t read32(uintptr_t b,unsigned off){
    assert(b==gDist && !(off&3) && off<sizeof regs);
    if(lateAt && ++late==lateAt)regs[(0x200+word)/4]|=bit;
    return regs[off/4];
}
static void write32(uintptr_t b,unsigned off,uint32_t v){
    assert(b==gDist && !(off&3) && off<sizeof regs);
    assert(off<0x200 || off>=0xc00); // no pending or active status clears
    ++stores;
    if(off>=0x180 && off<0x200)regs[(off-0x80)/4]&=~v;
    else if(off>=0x100 && off<0x180){++setCount;regs[off/4]|=v;}
    else regs[off/4]=v;
}
static bool waitClear(uintptr_t b,unsigned off,uint32_t bits){return !(read32(b,off)&bits);}
'''
end=r'''
static void handler(void* p){++*static_cast<unsigned*>(p);}
static void other(void* p){++*static_cast<unsigned*>(p);}
static void start(){
    std::fill_n(regs,sizeof(regs)/4,0);regs[1]=31;
    gSpiUsed=gParkedSlots=stores=setCount=late=lateAt=0;
    std::fill_n(gSpiRoutes,1024,0);
}
int main(){
    uint32_t flags=0;
    unsigned one=0,two=0;
    start();
    for(unsigned bad:{31u,1008u,1015u,1020u,~0u})
        assert(armcpu_spi_attach_masked(bad,true,handler,&one,&flags,nullptr));
    assert(armcpu_spi_attach_masked(id,true,handler,nullptr,&flags,nullptr) && !stores);
    for(unsigned r:{0u,0x100+word,0x200+word,0x300+word}){
        regs[r/4]=r?bit:0x80000000;
        assert(armcpu_spi_attach_masked(id,true,handler,&one,&flags,nullptr) && !setCount && !stores);
        regs[r/4]=0;
    }
    lateAt=7;
    assert(armcpu_spi_attach_masked(id,true,handler,&one,&flags,nullptr) && !stores);
    start();
    uint64_t route=~0ull;
    assert(!armcpu_spi_attach_masked(id,true,handler,&one,&flags,&route) && flags==0xa005 && !route && !setCount);
    assert(!armcpu_spi_check_masked(id,handler,&one));
    assert(armcpu_spi_check_masked(id,other,&one) && armcpu_spi_check_masked(id,handler,&two));
    assert(armcpu_spi_share(id,handler,&one) && armcpu_spi_share(id,other,&two));
    assert(armcpu_spi_attach(id,true,other,&two,&flags,nullptr));
    assert(armcpu_spi_mask(id,false) && !setCount && !armcpu_spi_mask(id,true));
    const unsigned count=stores;
    for(unsigned r:{0u,0x100+word,0x200+word,0x300+word}){
        regs[r/4]=r?bit:0x80000000;
        assert(armcpu_spi_check_masked(id,handler,&one));
        regs[r/4]=0;
    }
    assert(stores==count && !armcpu_spi_check_masked(id,handler,&one) && !setCount);
    assert(!armcpu_spi_attach_masked(id+1,false,handler,&two,&flags,nullptr) && flags==0xa001);
    assert(armcpu_spi_share(id+1,other,&two));
    assert(!armcpu_spi_attach(501,true,handler,&one,&flags,nullptr) && flags==0xa007 && setCount==1);
    assert(!armcpu_spi_mask(501,true) && !armcpu_spi_mask(501,false) && setCount==2);
    assert(spiDispatch(501) && one==1 && armcpu_spi_count(501)==1);
    assert(!armcpu_spi_share(91,handler,&one) && !armcpu_spi_share(91,other,&two));
    assert(spiDispatch(91) && one==2 && two==1 && !spiDispatch(95));
    start();
    std::atomic<unsigned> success{0};
    std::thread threads[12];
    for(auto &thread:threads)thread=std::thread([&]{
        unsigned v=0;
        if(!armcpu_spi_attach_masked(id,true,handler,&one,&v,nullptr))++success;
    });
    for(auto &thread:threads)thread.join();
    assert(gSpiUsed==1 && success==1 && !setCount && !armcpu_spi_check_masked(id,handler,&one));
    IOLockFree(gSpiRegistrationLock);
    puts("HOST ONLY: never unmasked, four distributor states, late pending, shared legacy lines, 12 concurrent callers");
}
'''
assert __debug__
with tempfile.TemporaryDirectory() as tmp:
    d=Path(tmp);unit=d/'ArmCpu'
    m['stage'](src,unit,d/'component.patch')
    s=(unit/'ArmCpu.cpp').read_text()
    a=s.index('#define ARMCPU_SPI_SLOTS')
    b=s.index('extern "C" {',a)
    c=s.index('static bool spiHardwareIdle (')
    text=harness+s[a:b]+s[c:]+end
    if os.uname().machine!='arm64':
        text=text.replace('__asm__ volatile ("dsb sy" ::: "memory");','std::atomic_thread_fence(std::memory_order_seq_cst);')
    flags=shlex.split(os.environ.get('K70_SPI_CXX','xcrun clang++'))
    exe=d/'check'
    subprocess.run(flags+['-std=c++17','-O2','-Wall','-Wextra','-Werror','-x','c++','-','-o',str(exe)],input=text.encode(),check=True)
    subprocess.run([exe],check=True)
