"""Compile the actual outer survey's handoff with the real ClockSet stop code.
Only the subsequent probe, pad guard and MMIO bus are host instrumentation.
"""
from pathlib import Path
import os,subprocess,sys,shlex,tempfile
T=Path(__file__).resolve().parent
K=(T.parent/'package' if len(sys.argv)==1 else Path(sys.argv[1])).resolve()
f=(K/'K70Imx355FrontIo.inc').read_text()
s=f.index('#if K70_IMX_TEST==14',f.index('static void frontSurvey(Watch &w)'))
e=f.index('\n    }\n    if(!set.stopClock()',s)
handoff=f[s:e]
assert handoff.count('islandTest(') and handoff.count('phyCheck(')
pre="""
#include "K70CamPhyHost.h"
#include <cstdio>
using namespace K70Slot2;
struct Bus:CameraClockHarness {
    unsigned kind,entered=0;
    explicit Bus(unsigned v):kind(v){
        v_init();
    }
    void v_init(){v[Branch[5]/4]=1;}
    void set(unsigned off,unsigned value){
        assert(off==Branch[5] && !value);
        if(kind!=1)v[off/4]=kind==2?0:ClkOff;
    }
};
struct Watch {unsigned kind;};
static bool padsFree(Watch &w){return w.kind!=3;}
static void target(Watch &,Bus &io,ClockSet<Bus> &set){
    assert(io.cc(Branch[5])==ClkOff && set.gates==5);
    ++io.entered;
}
#define islandTest target
#define phyCheck target
#define mappingTest target
"""
middle="""
    for(unsigned i=0;i<=3;i++){
        Watch w{i};
        Bus io(i);ClockLog r{};ClockSet<Bus> set{io,r};
        set.gates=6;
"""
end="""
        if(i){assert(r.rc==-35 && io.entered==0);}
        else {assert(!r.rc && io.entered==1);}
    }
    return 0;
}
"""
def generate():
    out=pre
    runs=''
    for mode,profile in [(14,13),(15,11),(15,12),(15,13),(22,7),(22,8),(22,9),(22,10)]:
        label='case_%d_%d'%(mode,profile)
        if mode==14:out+='#define K70_DRY_JOIN 1\n'
        out+='\n#define K70_IMX_TEST %d\n#define K70_IFE_PROFILE %d\n#define K70_PHY_STAGE %d\n'%(mode,profile,profile)
        out+='static int '+label+'(){'+middle+handoff+'\n'+end
        out+='#undef K70_IMX_TEST\n#undef K70_IFE_PROFILE\n#undef K70_PHY_STAGE\n'
        if mode==14:out+='#undef K70_DRY_JOIN\n'
        runs+='if('+label+'())return 1;'
    return out+'int main(){'+runs+'puts("HOST ONLY: 8 actual handoffs, 24 denied entries and 8 parked branches");}\n'
assert __debug__
with tempfile.TemporaryDirectory() as name:
    target=Path(name)/'entry'
    flags=['-std=c++17','-O2','-Wall','-Wextra','-Werror','-I'+str(K),'-I'+str(T),'-x','c++','-','-o',str(target)]
    cc=shlex.split(os.environ.get('K70_HANDOFF_CXX','xcrun clang++'))
    subprocess.run(cc+flags,input=generate().encode(),check=True)
    subprocess.run([target],check=True)
