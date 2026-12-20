"""Host regression for the private deferred camera IRQ registration."""
import ast
from pathlib import Path
import os,runpy,shlex,subprocess,sys,tempfile
T=Path(__file__).resolve().parent
src=T.parents[2]/'src/UniXNU/drivers/ArmCpu'
sys.path.insert(0,str(T.parent/'scripts'))
from k70_camera_spi import stage
baseline=T/'test_k70_armcpu_park.py'
fields={stmt.targets[0].id:ast.literal_eval(stmt.value) for stmt in ast.parse(baseline.read_text()).body
    if isinstance(stmt,ast.Assign) and isinstance(stmt.targets[0],ast.Name) and stmt.targets[0].id in ('harness','end')}
harness,end=fields['harness'],fields['end']
extra=r'''
    start();
    assert(!armcpu_spi_attach_masked(id,true,handler,&one,&flags,nullptr));
    assert(armcpu_spi_deferred(id,2,handler,&one,nullptr) && !setCount);
    start();
    for(auto line : {0u,31u,1008u,1015u,1020u,~0u})
        assert(armcpu_spi_deferred(line,0,handler,&one,&flags));
    assert(armcpu_spi_deferred(id,0,handler,nullptr,&flags));
    assert(armcpu_spi_deferred(id,0,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,1,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,3,handler,&one,&flags));
    assert(!stores);
    assert(!armcpu_spi_deferred(id,0,handler,&one,&flags) && flags==0xa005 && !setCount);
    assert(armcpu_spi_attach_masked(id,true,handler,&two,&flags,nullptr));
    assert(armcpu_spi_deferred(id,0,handler,&one,&flags));
    assert(!armcpu_spi_deferred(id,1,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,3,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,4,handler,&one,nullptr));
    assert(armcpu_spi_check_masked(id,handler,&one));
    assert(armcpu_spi_share(id,other,&two) && armcpu_spi_mask(id,false));
    assert(armcpu_spi_deferred(id,2,other,&one,nullptr));
    assert(armcpu_spi_deferred(id,2,handler,&two,nullptr));
    for(unsigned off:{0x200u,0x300u}){
        regs[(off+word)/4]|=bit;
        assert(armcpu_spi_deferred(id,1,handler,&one,nullptr));
        assert(armcpu_spi_deferred(id,2,handler,&one,nullptr));
        regs[(off+word)/4]&=~bit;
    }
    regs[0]|=1u<<31;
    assert(armcpu_spi_deferred(id,2,handler,&one,nullptr));
    regs[0]=0;
    assert(!setCount && !armcpu_spi_deferred(id,2,handler,&one,nullptr));
    assert(setCount==1 && armcpu_spi_deferred(id,1,handler,&one,nullptr));
    assert(!armcpu_spi_deferred(id,3,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,3,other,&one,nullptr));
    assert(armcpu_spi_deferred(id,3,handler,&two,nullptr));
    for(unsigned off:{0x100u,0x200u,0x300u}){
        regs[(off+word)/4]^=bit;
        assert(armcpu_spi_deferred(id,3,handler,&one,nullptr));
        regs[(off+word)/4]^=bit;
    }
    regs[0]|=1u<<31;
    assert(armcpu_spi_deferred(id,3,handler,&one,nullptr));
    regs[0]=0;
    assert(!armcpu_spi_deferred(id,3,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,2,handler,&one,nullptr));
    const auto before=one;
    assert(spiDispatch(id) && one==before+1 && armcpu_spi_count(id)==1);
    assert(!armcpu_spi_mask(id,true) && !armcpu_spi_deferred(id,1,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,3,handler,&one,nullptr));
    assert(armcpu_spi_deferred(id,2,handler,&one,nullptr));
    assert(armcpu_spi_mask(id,false) && setCount==1 && armcpu_spi_share(id,other,&two));
    puts("HOST ONLY: deferred line exclusive, one owner activation, no parked activation, no rearm");
'''
end=end.replace("gSpiUsed=gParkedSlots=", "gSpiUsed=gDeferredSlots=gStartedSlots=gParkedSlots=")
end=end.replace("    IOLockFree(gSpiRegistrationLock);",extra+"    IOLockFree(gSpiRegistrationLock);")
assert __debug__
with tempfile.TemporaryDirectory() as tmp:
    d=Path(tmp);unit=d/'ArmCpu'
    stage(src,unit,d/'component.patch',deferred=True)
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
