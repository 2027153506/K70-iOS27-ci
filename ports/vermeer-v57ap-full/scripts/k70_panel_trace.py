"""Stage the read-only D2 observer in a unique, isolated source snapshot."""
from pathlib import Path
import difflib,hashlib
def replace(s,a,b):
    if s.count(a)!=1 or a==b:raise ValueError('panel trace source drift near '+a[:64])
    return s.replace(a,b)
def instrument(s):
    def sub(a,b):
        nonlocal s
        s=replace(s,a,b)
    def before(line,value):sub(line,value+'\n'+line)
    def after(line,value):sub(line,line+'\n'+value)
    after('#include "K70FrameStats.h"',
        '#include "K70PanelTrace.h"\nextern "C" void k70_panel_note(unsigned,const void*,uint64_t,uint32_t,uint32_t);')
    after('extern "C" void k70_panel_note(unsigned,const void*,uint64_t,uint32_t,uint32_t);',
          '''extern "C" uint64_t k70_panel_ticket();
extern "C" void k70_panel_monitor(uint64_t,bool,bool,uint64_t,uint64_t,uint32_t,uint32_t);''')
    # Never poll via isCmdTxBusy: it acknowledges interrupts, updates the
    # swap state and handles timeouts. Read the same status registers on an
    # independent event source. Never change the fence or latch timers.
    after('    uint64_t directTxStart=0;','''    IOTimerEventSource *panelMonitor=nullptr;
    K70Panel::Follow panelFollow{};
    static void panelFired(OSObject *owner,IOTimerEventSource *source) {
        static_cast<NativeLegacyDisplay *>(owner)->panelTick(source);
    }
    void panelSchedule() {
        if(!panelMonitor)return;
        const unsigned delay=panelFollow.next(k70_panel_ticket(),directTxStart,nowUs());
        if(delay)panelMonitor->setTimeoutUS(delay);
    }
    void panelTick(IOTimerEventSource *source) {
        if(!source || source!=panelMonitor || !mdp || !directOn || directBoot ||
           !directNeedStart || directSyncPpDone || !(directPpDoneMask0 || directPpDoneMask2) ||
           !__atomic_load_n(&k70_dpu_tx_busy,__ATOMIC_ACQUIRE))return;
        const auto token=k70_panel_ticket();
        const auto stamp=directTxStart;
        const uint64_t low=nowUs();
        if(!panelFollow.live(token,stamp,low))return;
        const bool flush=(mdp[directCtlFlush/4]&directFlushMask)!=0;
        const bool start=(mdp[directCtlStart/4]&1u)!=0;
        const bool pending=(directPpDoneMask0 && ((mdp[0x014u/4]&directPpDoneMask0)!=directPpDoneMask0)) ||
            (directPpDoneMask2 && ((mdp[0x00cu/4]&directPpDoneMask2)!=directPpDoneMask2));
        const bool complete=!flush && !start && !pending;
        const uint32_t rd=complete?mdp[(0x35000u+0x298u)/4]:0;
        const uint32_t wr=complete?mdp[(0x35000u+0x2b0u)/4]:0;
        const uint64_t high=nowUs();
        if(!panelFollow.live(token,directTxStart,high) || !__atomic_load_n(&k70_dpu_tx_busy,__ATOMIC_ACQUIRE))return;
        k70_panel_monitor(token,pending,complete,low,high,rd,wr);
        if(!complete)panelSchedule();
    }''')
    after('        directOn=true;gDirectDisplay=this;', '''        if(!panelMonitor && loop){
            panelMonitor=IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::panelFired);
            if(panelMonitor && loop->addEventSource(panelMonitor)!=kIOReturnSuccess){
                OSSafeReleaseNULL(panelMonitor);
            }
        }''')
    before('        if(fenceTimer){fenceTimer->cancelTimeout();if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(fenceTimer);OSSafeReleaseNULL(fenceTimer);}',
           '''        if(panelMonitor){
            panelMonitor->cancelTimeout();
            if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(panelMonitor);
            OSSafeReleaseNULL(panelMonitor);
        }''')
    before('    bool isCmdTxBusy() {','''    void sampleScan(K70Panel::Step step,const void *key=nullptr) {
        if(!mdp || !directNeedStart || !(directPpDoneMask0 || directPpDoneMask2)){
            k70_panel_note(K70Panel::Other,nullptr,nowUs(),0,0);return;
        }
        const uint32_t rd=mdp[(0x35000u+0x298u)/4];
        const uint32_t wr=mdp[(0x35000u+0x2b0u)/4];
        k70_panel_note(step,key,nowUs(),rd,wr);
    }''')
    # Record each admitted swap only once. No pointer values in USB records.
    after('        if(isValidated(request))return;',
          '        k70_panel_note(K70Panel::Accept,request,nowUs(),0,0);')
    sub('void removeValidated(const OriginalLegacySwapRequest *request) {for',
        'void removeValidated(const OriginalLegacySwapRequest *request) {k70_panel_note(K70Panel::Retire,request,nowUs(),0,0);for')
    before('            if(!cacheFence || fenceReadyFor!=request) {',
           '            k70_panel_note(K70Panel::Prepare,request,nowUs(),0,0);')
    after('        if(known && int32_t(retired-fenceTarget)>=0) {',
          '            k70_panel_note(K70Panel::GpuDone,request,nowUs(),0,0);')
    before('            fenceTimer->setTimeoutUS(10);','            k70_panel_note(K70Panel::RetryFence,request,nowUs(),0,0);')
    before('            fenceTimer->setTimeoutUS(500);','            k70_panel_note(K70Panel::RetryFence,request,nowUs(),0,0);')
    before('                k70_frame_stats.tx_defer_count++;','                k70_panel_note(K70Panel::DeferTx,request,nowUs(),0,0);')
    line='                flip(directSlots[slot].iova,uint32_t(sourceStride));directBoot=false;'
    sub(line,'                k70_panel_note(K70Panel::Command,request,nowUs(),0,0);\n'+line+
        '\n                sampleScan(K70Panel::Submit,request);')
    after('                sampleScan(K70Panel::Submit,request);','''                if(panelMonitor && !directSyncPpDone && directNeedStart && (directPpDoneMask0 || directPpDoneMask2)){
                    panelFollow.arm(k70_panel_ticket(),directTxStart,nowUs());
                    if(panelFollow.key)panelSchedule();
                }''')
    before('        const bool flushBusy=(mdp[directCtlFlush/4]&directFlushMask)!=0;',
           '        const uint64_t pollLow=nowUs();')
    line='        if(!flushBusy && !startBusy && pp0Done && pp2Done && (directPpDoneMask0 || directPpDoneMask2))k70_frame_pp(&k70_frame_stats,nowUs(),1);'
    before(line,'''        if(!pp0Done || !pp2Done)k70_panel_note(K70Panel::Busy,nullptr,pollLow,0,0);
        if(!flushBusy && !startBusy && pp0Done && pp2Done && (directPpDoneMask0 || directPpDoneMask2))sampleScan(K70Panel::Done);''')
    before('            k70_frame_pp(&k70_frame_stats,0,0);','            k70_panel_note(K70Panel::Timeout,nullptr,nowUs(),0,0);')
    # Handle the optional synchronous variant. Do not classify a busy flush
    # alone as an observed incomplete PP transfer.
    before('        bool waitMore=(flush&directFlushMask)!=0;', '        const uint64_t latchProbeLow=nowUs();')
    before('                if(startBusy || !pp0Done || !pp2Done)waitMore=true;',
        '                if(!pp0Done || !pp2Done)k70_panel_note(K70Panel::Busy,nullptr,latchProbeLow,0,0);')
    line='        if(directNeedStart && directSyncPpDone && (directPpDoneMask0 || directPpDoneMask2))k70_frame_pp(&k70_frame_stats,nowUs(),!waitMore);'
    before(line,'        if(directNeedStart && directSyncPpDone && (directPpDoneMask0 || directPpDoneMask2))sampleScan(waitMore?K70Panel::Timeout:K70Panel::Done);')
    before('        fenceReadyFor=nullptr;flip(directBootIova,directBootStride);if(directNeedStart)waitCmdTxIdle(35000u);directBoot=true;shownSlot=-1;',
        '        k70_panel_note(K70Panel::Other,nullptr,nowUs(),0,0);')
    return s
def stage(src,patch):
    src=Path(src);patch=Path(patch)
    if patch.exists():raise ValueError('trace patch exists')
    old={}
    def change(name,pairs):
        path=src/name
        old[name]=s=path.read_text()
        for a,b in pairs:s=replace(s,a,b)
        path.write_text(s)
    change('package/K70GpuPowerProbe.cpp',[
        ('#include <string.h>','#include <string.h>\n#include <kern/clock.h>\n#include "K70PanelSink.inc"'),
        ('    if (!gCmdDb) gCmdDb =','    K70Panel::install();\n    if (!gCmdDb) gCmdDb ='),
        ('    k70_frame_stats_reset(&k70_frame_stats);','    k70_frame_stats_reset(&k70_frame_stats);\n    K70Panel::begin(k70_frame_stats.generation);'),
        ('extern "C" void k70_m2_times(void) {','extern "C" void k70_m2_times(void) {\n    K70Panel::dump();')])
    change('package/K70TouchProbe.cpp',[
        ('#include "K70TouchLatency.h"','#include "K70TouchLatency.h"\nextern "C" void k70_panel_input(uint64_t);'),
        ('    __atomic_fetch_add(&gRealSent,1u,__ATOMIC_RELAXED);','    k70_panel_input(end);\n    __atomic_fetch_add(&gRealSent,1u,__ATOMIC_RELAXED);')])
    line="staged_ld.write_text(adapt_k70_legacy_display((gop_dir / 'NativeLegacyDisplay.cpp').read_text()))"
    change('scripts/build_k70_legacy_display_27.py',[(line,
        "import runpy as _panel_run\n_panel = _panel_run.run_path(str(DEVICE/'scripts/k70_panel_trace.py'))\n"+
        "staged_ld.write_text(_panel['instrument'](adapt_k70_legacy_display((gop_dir / 'NativeLegacyDisplay.cpp').read_text())))")])
    with patch.open('x') as f:
        for name,s in old.items():
            f.writelines(difflib.unified_diff(s.splitlines(True),(src/name).read_text().splitlines(True),'a/'+name,'b/'+name))
    return hashlib.sha256(patch.read_bytes()).hexdigest()
