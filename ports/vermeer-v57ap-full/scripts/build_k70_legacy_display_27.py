#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Bind Redmi K70 (vermeer, 1440x3200) GOP framebuffer + SM8550 DPU 9.2 direct scanout,
Adreno 740 GPU power/Metal probe, AppleKeyStore, SoftwareAES, and IONetworkStack to
V57AP iOS 27.0.1 (24A446) without modifying src/*.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

ROOT = Path.cwd().resolve()
DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or Path(__file__).resolve().parents[1]).resolve()
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'kits/XnuPrelink'))

from kernel_target import ARCH, IOS_VERSION, TRIPLE, check_object

BUILD = os.environ.get('UNIXNU_IPSW_BUILD') or '24A446'
if ARCH != 'arm64e' or IOS_VERSION.split('.')[0] != '27' or BUILD != '24A446':
    raise SystemExit(f'K70 legacy display builder supports arm64e iOS 27 (24A446), got {ARCH} {IOS_VERSION} {BUILD}')

OUT = ROOT / 'build/native-legacy-display'
OUT.mkdir(parents=True, exist_ok=True)
ABI_PATH = Path(__file__).resolve().with_name('legacy-display-24A446-v57ap.json')
abi = json.loads(ABI_PATH.read_text())
BASE = abi.get('base_slots', 168)
slide = int(abi['collection_slide'], 16)
slots = [(int(t, 16), int(d, 16)) for t, d in abi['slots']]
D, R = abi['display'], abi['request']


def run(cmd, **kw):
    return subprocess.check_output([str(x) for x in cmd], timeout=300, **kw)


def require(v, why):
    if not v:
        raise SystemExit(why)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def discriminator(name):
    mask = (1 << 64) - 1
    rotl = lambda x, b: ((x << b) | (x >> (64 - b))) & mask
    key = bytes([0xb5, 0xd4, 0xc9, 0xeb, 0x79, 0x10, 0x4a, 0x79, 0x6f, 0xec, 0x8b, 0x1b, 0x42, 0x87, 0x81, 0xd4])
    k0, k1 = struct.unpack('<2Q', key)
    v = [0x736f6d6570736575 ^ k0, 0x646f72616e646f6d ^ k1, 0x6c7967656e657261 ^ k0, 0x7465646279746573 ^ k1]

    def rounds(n):
        for _ in range(n):
            v[0] = (v[0] + v[1]) & mask; v[1] = rotl(v[1], 13) ^ v[0]; v[0] = rotl(v[0], 32)
            v[2] = (v[2] + v[3]) & mask; v[3] = rotl(v[3], 16) ^ v[2]
            v[0] = (v[0] + v[3]) & mask; v[3] = rotl(v[3], 21) ^ v[0]
            v[2] = (v[2] + v[1]) & mask; v[1] = rotl(v[1], 17) ^ v[2]; v[2] = rotl(v[2], 32)

    data = name.encode()
    full = len(data) & ~7
    for i in range(0, full, 8):
        m = struct.unpack_from('<Q', data, i)[0]
        v[3] ^= m; rounds(2); v[0] ^= m
    b = len(data) << 56 & mask
    for i, c in enumerate(data[full:]):
        b |= c << (8 * i)
    v[3] ^= b; rounds(2); v[0] ^= b; v[2] ^= 0xff; rounds(4)
    return (v[0] ^ v[1] ^ v[2] ^ v[3]) % 0xffff + 1


PROTOTYPES = {
    'isMainDisplay': 'bool isMainDisplay()',
    'getDotPitch': 'IOReturn getDotPitch(uint32_t *)',
    'supportedFrameInfo': 'IOReturn supportedFrameInfo(uint32_t,uint32_t *,char *,uint32_t *)=0',
    'getDisplayDimensions': 'void getDisplayDimensions(uint32_t *,uint32_t *)',
    'startHardware': 'bool startHardware()',
    'kickSwapQueue': 'void kickSwapQueue()',
    'completeCurrentSwap': 'void completeCurrentSwap()',
    'validateSwap': 'bool validateSwap(const OriginalLegacySwapRequest *)',
    'getRefreshAttributes': 'bool getRefreshAttributes(uint64_t *,bool)',
    'collectCompletionReports': 'IOReturn collectCompletionReports(uint32_t,void *,uint32_t *,uint32_t)=0',
    'applyStateRequest': 'int applyStateRequest(OriginalLegacyStateRequest *,bool)',
    'cancelSwapsAfterTimeout': 'bool cancelSwapsAfterTimeout()',
    'create_default_fb_surface': 'void create_default_fb_surface()',
}

by_slot = {slot: name for name, slot in abi['methods'].items()}
PURE_TARGET = int(abi['pure_target'], 16)
pure = {i for i, (t, _) in enumerate(slots) if t == PURE_TARGET}
renames = []
for base, (name, suffix) in abi['names'].items():
    mangled = f'_ZN25IOMobileFramebufferLegacy{len(name)}{name}{suffix}'
    slot = abi['methods'].get(base) or int(base[len('opaque'):])
    require(discriminator(mangled) == slots[slot][1], f'Reviewed name {name} has the diversity of slot {slot}')
    renames.append(f'#define {base} {name}\n')
leaves = ' '.join(f'LEAF({i})' for i in abi['leaves'])

header = f'''// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <IOKit/IOService.h>
#include <libkern/libkern.h>
extern "C" OSObject *native_legacy_default_surface_create(OSObject *,uint32_t,uint32_t);
struct OriginalLegacySwapRequest;
struct OriginalLegacyStateRequest {{uint32_t skipRequested,requested,skipPowered,powered;uint8_t changed;uint8_t pad[11];}};
static constexpr unsigned kLegacyVsyncClients={D['vsync_clients']};
static constexpr unsigned kRequestRect0={R['rect0']},kRequestRect1={R['rect1']},kRequestMasks={R['masks']},kRequestOptions={R['options']},kRequestDims={R['dims']},kRequestSurfaces={R['surfaces']},kRequestNext={R['next']};
#define NATIVE_LEGACY_LEAVES(LEAF) {leaves}
#define NATIVE_LEGACY_DEFAULT_SURFACE 1
#define NATIVE_LEGACY_CANCEL_SWAPS 1
static constexpr unsigned kLegacyDefaultSurface={D['default_surface']};
{''.join(renames)}class IOMobileFramebufferLegacy : public IOService {{
 OSDeclareAbstractStructors(IOMobileFramebufferLegacy)
 unsigned char originalPrivate[{abi['instance_size']}-sizeof(IOService)];
public:
 bool installDefaultSurface(uint32_t width,uint32_t height) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  OSObject *root=nullptr,*surface=nullptr;
  memcpy(&surface,self+kLegacyDefaultSurface,sizeof(surface));
  if(surface)return true;
  memcpy(&root,self+{D['surface_root']},sizeof(root));
  if(!root)return false;
  surface=native_legacy_default_surface_create(root,width,height);
  if(!surface)return false;
  memcpy(self+kLegacyDefaultSurface,&surface,sizeof(surface));
  return true;
 }}
 void installBootDimensions(uint32_t width,uint32_t height) {{
  memcpy(reinterpret_cast<unsigned char *>(this)+{D['width']},&width,4);memcpy(reinterpret_cast<unsigned char *>(this)+{D['height']},&height,4);
 }}
 const OriginalLegacySwapRequest *pendingSwapRequest() const {{
  const OriginalLegacySwapRequest *request=nullptr;
  memcpy(&request,reinterpret_cast<const unsigned char *>(this)+{D['head']},sizeof(request));return request;
 }}
 const OriginalLegacySwapRequest *queuedAfter(const OriginalLegacySwapRequest *request) const {{
  if(!request)return nullptr;
  const OriginalLegacySwapRequest *next=nullptr;
  memcpy(&next,reinterpret_cast<const unsigned char *>(request)+kRequestNext,sizeof(next));return next;
 }}
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *request) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  auto bytes=reinterpret_cast<const unsigned char *>(request);
  const void *current=nullptr,*head=nullptr,*tail=nullptr,*next=nullptr,*previous=nullptr;
  memcpy(&current,self+{D['current']},8);memcpy(&head,self+{D['head']},8);memcpy(&tail,self+{D['tail']},8);
  if(!request || current || head!=request)return false;
  memcpy(&next,bytes+{R['next']},8);memcpy(&previous,bytes+{R['prev']},8);
  if(previous!=self+{D['head']})return false;
  if(next) {{
   const void *link=self+{D['head']};
   memcpy(const_cast<unsigned char *>(reinterpret_cast<const unsigned char *>(next))+{R['prev']},&link,8);
  }} else if(tail!=bytes+{R['next']})return false;
  memcpy(self+{D['current']},&request,8);
  if(next) {{memcpy(self+{D['head']},&next,8);}}
  else {{const void *empty=nullptr,*emptyTail=self+{D['head']};memcpy(self+{D['head']},&empty,8);memcpy(self+{D['tail']},&emptyTail,8);}}
  return true;
 }}
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 void systemWillShutdown(IOOptionBits) override;
 IOService *probe(IOService *,SInt32 *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
'''
for i in range(BASE, len(slots)):
    if i in by_slot:
        header += f' virtual {PROTOTYPES[by_slot[i]]};\n'
    elif i in pure:
        header += f' virtual __attribute__((noreturn)) void opaque{i}()=0;\n'
    else:
        header += f' virtual __attribute__((deprecated("Unclassified ABI: never call from source"))) void opaque{i}();\n'
header += f'}};\nstatic_assert(sizeof(IOMobileFramebufferLegacy)=={abi["instance_size"]},"Actual original instance extent");\n'

(OUT / 'OriginalLegacyFramebufferABI.h').write_text(header)


def adapt_k70_legacy_display(source: str) -> str:
    """Adapt staged copy of NativeLegacyDisplay.cpp for Redmi K70 (vermeer, 1440x3200 native):
    - SM8550 DPU 9.2 auto-discovery direct scanout (all 10 VIG/DMA pipes, CTL 0..3, dynamic
      boot IOVA/stride, video & command-mode CTL_FLUSH/CTL_START latch self-test).
    - Keeps K70 native 1440x3200 canvas (no fuxi 1080x2400 QSEED4 scaling override).
    - Accepts both short (vsync=, dpu-scanout=) and legacy (sheng-vsync=, sheng-dpu-scanout=) boot-args.
    - Never touches src/*.
    """
    replacements = [
        (
            '#include <IOKit/IOTimerEventSource.h>',
            '#include <IOKit/IOTimerEventSource.h>\n'
            '#include <IOKit/IOInterruptEventSource.h>',
        ),
        (
            'extern "C" {volatile uint32_t native_legacy_direct[14];}',
            '#define K70_FRAME_TRACE 1\n#include "K70FrameStats.h"\n'
            'extern "C" {volatile uint32_t native_legacy_direct[14]; volatile uint64_t native_legacy_last_display_wait; K70FrameStats k70_frame_stats;}\n'
            'extern "C" {volatile uint32_t native_dpu_direct_info[16]; volatile uint32_t k70_dpu_tx_busy; volatile uint32_t k70_actual_panel_hz; volatile uint32_t k70_dpu_panel_switch[4]; void k70_dpu_wait_tx_idle(uint32_t);}\n'
            'extern "C" {extern void (*k70_gpu_disp_wake_fn)(void *); extern void *k70_gpu_disp_wake_ctx; extern volatile uint32_t k70_gpu_disp_want_wake;}',
        ),
        (
            '        if(!fenceSince) {fenceSince=mach_absolute_time();native_legacy_direct[9]=native_legacy_direct[9]+1;stat(6);note(2,-1,request);}',
            '        if(!fenceSince) {fenceSince=mach_absolute_time();native_legacy_last_display_wait=fenceSince;native_legacy_direct[9]=native_legacy_direct[9]+1;stat(6);note(2,-1,request);}',
        ),
        (
            'extern "C" uint32_t native_ufs_dpu_map(unsigned slot,const uint64_t *pages,unsigned count) __attribute__((weak_import));\n'
            'extern "C" volatile uint32_t native_ufs_dpu_state __attribute__((weak_import));',
            'extern "C" uint32_t native_ufs_dpu_map(unsigned slot,const uint64_t *pages,unsigned count);\n'
            'extern "C" volatile uint32_t native_ufs_dpu_state;\n'
            'extern "C" uint32_t native_ufs_dpu_live(unsigned reg);',
        ),
        (
            '    unsigned hz=0;PE_parse_boot_argn("sheng-vsync",&hz,sizeof(hz));return hz;',
            '    unsigned hz=0;if(!PE_parse_boot_argn("vsync",&hz,sizeof(hz)))PE_parse_boot_argn("sheng-vsync",&hz,sizeof(hz));\n'
            '    const uint32_t actual=__atomic_load_n(&k70_actual_panel_hz,__ATOMIC_ACQUIRE);\n'
            '    if(actual && hz>actual)return actual;\n'
            '    return hz;',
        ),
        (
            '        startVsync();startDirect();return true;',
            '        startDirect();startVsync();return true;',
        ),
        (
            '    void addValidated(const OriginalLegacySwapRequest *request) {\n'
            '        if(isValidated(request))return;',
            '    void addValidated(const OriginalLegacySwapRequest *request) {\n'
            '        if(fenceReadyFor==request)fenceReadyFor=nullptr;\n'
            '        if(isValidated(request))return;',
        ),
        (
            '            if(!gpuWrote(request)) {transferred=true;return;}',
            '            if(!cacheFence || fenceReadyFor!=request) {\n'
            '                if(!gpuWrote(request)) {transferred=true;return;}\n'
            '                fenceReadyFor=cacheFence?request:nullptr;\n'
            '            }\n'
            '            if(directNeedStart && isCmdTxBusy()) {\n'
            '                k70_frame_stats.tx_defer_count++;\n'
            '                uint64_t txNs=0;absolutetime_to_nanoseconds(mach_absolute_time()-directTxStart,&txNs);\n'
            '                fenceTimer->setTimeoutUS(txNs>=5000000ull?150:300);\n'
            '                transferred=true;return;\n'
            '            }',
        ),
        (
            '            traceGpuComplete=true;',
            '            __atomic_store_n(&k70_gpu_disp_want_wake,0u,__ATOMIC_RELEASE);\n'
            '            traceGpuComplete=true;',
        ),
        (
            '        fenceTimer->setTimeoutUS(200);',
            '        __atomic_store_n(&k70_gpu_disp_want_wake,1u,__ATOMIC_SEQ_CST);\n'
            '        if(known && &native_adreno_fences_detail && native_adreno_fences_detail(&submitted,&retired,detail) && int32_t(retired-fenceTarget)>=0) {\n'
            '            __atomic_store_n(&k70_gpu_disp_want_wake,0u,__ATOMIC_RELEASE);\n'
            '            fenceTimer->setTimeoutUS(10);\n'
            '        } else {\n'
            '            fenceTimer->setTimeoutUS(500);\n'
            '        }',
        ),
        (
            '                flip(directSlots[slot].iova,uint32_t(sourceStride));directBoot=false;',
            '                fenceReadyFor=nullptr;\n'
            '                flip(directSlots[slot].iova,uint32_t(sourceStride));directBoot=false;',
        ),
        (
            '            native_legacy_direct[7]=native_legacy_direct[7]+1;',
            '            fenceReadyFor=nullptr;\n'
            '            native_legacy_direct[7]=native_legacy_direct[7]+1;',
        ),
        (
            '        if(fenceTimer){fenceTimer->cancelTimeout();if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(fenceTimer);OSSafeReleaseNULL(fenceTimer);}',
            '        __atomic_store_n(&k70_gpu_disp_wake_fn,nullptr,__ATOMIC_RELEASE);\n'
            '        __atomic_store_n(&k70_gpu_disp_want_wake,0u,__ATOMIC_RELEASE);\n'
            '        fenceReadyFor=nullptr;\n'
            '        if(fenceWakeSrc){if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(fenceWakeSrc);OSSafeReleaseNULL(fenceWakeSrc);}\n'
            '        if(fenceTimer){fenceTimer->cancelTimeout();if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(fenceTimer);OSSafeReleaseNULL(fenceTimer);}',
        ),
        (
            '        unsigned locked=0;PE_parse_boot_argn("sheng-vsync-fixed",&locked,sizeof(locked));',
            '        unsigned locked=(hz>=120)?1u:0u;PE_parse_boot_argn("sheng-vsync-fixed",&locked,sizeof(locked));',
        ),
        (
            '                stat(9);note(4,slot,request);noteFlipDelay(request);',
            '                {const uint32_t v2f=uint32_t(sinceValidated(request));const uint32_t tec=mdp?(mdp[(0x35000u+0x298u)/4]>>16):0u;const uint32_t tel=mdp?(mdp[(0x35000u+0x2b0u)/4]&0xffffu):0u;k70_frame_stats_on_flip(&k70_frame_stats,nowUs(),v2f,tec,tel);}\n'
            '                stat(9);note(4,slot,request);noteFlipDelay(request);',
        ),
        (
            '        native_legacy_vsync_observed(1,vsyncHz);\n'
            '        vsyncNext+=vsyncInterval;\n'
            '        if(vsyncNext<=now){vsyncNext=now+vsyncInterval;native_legacy_vsync_observed(3,vsyncHz);}',
            '        k70_frame_stats.vsync_ticks++;\n'
            '        native_legacy_vsync_observed(1,vsyncHz);\n'
            '        vsyncNext+=vsyncInterval;\n'
            '        if(vsyncNext<=now){vsyncNext=now+vsyncInterval;k70_frame_stats.vsync_late++;native_legacy_vsync_observed(3,vsyncHz);}',
        ),
        (
            '                latchStart=mach_absolute_time();latchTimer->setTimeoutUS(500);',
            '                latchStart=mach_absolute_time();latchTimer->setTimeoutUS(directSyncPpDone?500:100);',
        ),
        (
            '    friend void native_legacy_direct_snapshot(void);',
            '    friend void native_legacy_direct_snapshot(void);\n'
            '    friend void k70_dpu_wait_tx_idle(uint32_t);',
        ),
        (
            'extern "C" void native_legacy_direct_snapshot(void) {if(gDirectDisplay)gDirectDisplay->snapshot();}',
            'extern "C" void native_legacy_direct_snapshot(void) {if(gDirectDisplay)gDirectDisplay->snapshot();}\n'
            'extern "C" void k70_dpu_wait_tx_idle(uint32_t maxUs) {if(gDirectDisplay)gDirectDisplay->waitCmdTxIdle(maxUs);}',
        ),
        (
            '    bool directOn=false,directBoot=true;\n'
            '    static constexpr uint32_t kVig[2]={0x4000,0x6000},kCtlFlush=0x15018,kBootIova=0xb8000000U,kBootStride=0x2fa0;\n'
            '    void startDirect() {\n'
            '        unsigned mode=0;PE_parse_boot_argn("sheng-dpu-scanout",&mode,sizeof(mode));\n'
            '        if(mode<2 || !&native_ufs_dpu_map || !&native_ufs_dpu_state || !(native_ufs_dpu_state>>31) || !primary)return;\n'
            '        IODeviceMemory *memory=IODeviceMemory::withRange(0xae01000,0x8f000);\n'
            '        mdpMap=memory?memory->map(kIOMapAnywhere|kIOMapInhibitCache):nullptr;\n'
            '        if(memory)memory->release();\n'
            '        directPages=static_cast<uint64_t *>(IOMallocData(8192*sizeof(uint64_t)));\n'
            '        IOWorkLoop *loop=getWorkLoop();\n'
            '        latchTimer=loop?IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::latchFired):nullptr;\n'
            '        fenceTimer=loop?IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::fenceFired):nullptr;\n'
            '        if(!mdpMap || !directPages || !latchTimer || !fenceTimer || loop->addEventSource(fenceTimer)!=kIOReturnSuccess || loop->addEventSource(latchTimer)!=kIOReturnSuccess) {\n'
            '            OSSafeReleaseNULL(mdpMap);OSSafeReleaseNULL(latchTimer);OSSafeReleaseNULL(fenceTimer);\n'
            '            if(directPages){IOFreeData(directPages,8192*sizeof(uint64_t));directPages=nullptr;}\n'
            '            return;\n'
            '        }\n'
            '        mdp=reinterpret_cast<volatile uint32_t *>(mdpMap->getVirtualAddress());\n'
            '        directOn=true;gDirectDisplay=this;\n'
            '    }',
            '    bool directOn=false,directBoot=true,directNeedStart=false,directAutorefresh=false,directSyncPpDone=false;\n'
            '    unsigned cacheFence=1; const OriginalLegacySwapRequest *fenceReadyFor=nullptr;\n'
            '    IOInterruptEventSource *fenceWakeSrc=nullptr;\n'
            '    static void fenceWakeFired(OSObject *owner,IOInterruptEventSource *,int) {static_cast<NativeLegacyDisplay *>(owner)->fenceWakeTick();}\n'
            '    static void dispWakeTrampoline(void *ctx) {NativeLegacyDisplay *d=static_cast<NativeLegacyDisplay *>(ctx);if(d && d->fenceWakeSrc)d->fenceWakeSrc->interruptOccurred(nullptr,nullptr,0);}\n'
            '    void fenceWakeTick() {if(transferred && !latchRequest && fenceFor && !fenceReadyFor){if(fenceTimer)fenceTimer->cancelTimeout();fenceTick();}}\n'
            '    static constexpr unsigned kMaxDirectPipes=4;\n'
            '    uint32_t directPipes[kMaxDirectPipes]={0x4000,0x6000,0,0};\n'
            '    uint32_t directPipeOffsets[kMaxDirectPipes]={0,0,0,0};\n'
            '    unsigned directPipeCount=0;\n'
            '    uint32_t directCtlBase=0x15000,directCtlFlush=0x15018,directCtlStart=0x1501c,directFlushMask=0x3;\n'
            '    uint32_t directPpDoneMask0=0,directPpDoneMask2=0,directLateLogCount=0,directTxTimeoutCount=0;\n'
            '    uint32_t directBootIova=0xb8000000U,directBootStride=0x1680;\n'
            '    uint64_t directTxStart=0;\n'
            '    bool isCmdTxBusy() {\n'
            '        if(!directNeedStart || !mdp)return false;\n'
            '        if(!__atomic_load_n(&k70_dpu_tx_busy,__ATOMIC_ACQUIRE))return false;\n'
            '        const bool flushBusy=(mdp[directCtlFlush/4]&directFlushMask)!=0;\n'
            '        const bool startBusy=(mdp[directCtlStart/4]&1u)!=0;\n'
            '        const bool pp0Done=!directPpDoneMask0 || ((mdp[0x014u/4]&directPpDoneMask0)==directPpDoneMask0);\n'
            '        const bool pp2Done=!directPpDoneMask2 || ((mdp[0x00cu/4]&directPpDoneMask2)==directPpDoneMask2);\n'
            '        if(!flushBusy && !startBusy && pp0Done && pp2Done && (directPpDoneMask0 || directPpDoneMask2))k70_frame_pp(&k70_frame_stats,nowUs(),1);\n'
            '        if(!flushBusy && !startBusy && pp0Done && pp2Done) {\n'
            '            if(directPpDoneMask0)mdp[0x018u/4]=directPpDoneMask0;\n'
            '            if(directPpDoneMask2)mdp[0x02cu/4]=directPpDoneMask2;\n'
            '            __atomic_store_n(&k70_dpu_tx_busy,0u,__ATOMIC_RELEASE);\n'
            '            return false;\n'
            '        }\n'
            '        uint64_t ns=0;absolutetime_to_nanoseconds(mach_absolute_time()-directTxStart,&ns);\n'
            '        if(ns>=35000000ull) {\n'
            '            k70_frame_pp(&k70_frame_stats,0,0);\n'
            '            directTxTimeoutCount++;\n'
            '            k70_frame_stats.tx_timeout_count++;\n'
            '            if(directPpDoneMask0)mdp[0x018u/4]=directPpDoneMask0;\n'
            '            if(directPpDoneMask2)mdp[0x02cu/4]=directPpDoneMask2;\n'
            '            __atomic_store_n(&k70_dpu_tx_busy,0u,__ATOMIC_RELEASE);\n'
            '            return false;\n'
            '        }\n'
            '        return true;\n'
            '    }\n'
            '    void waitCmdTxIdle(uint32_t maxUs) {\n'
            '        if(!directNeedStart || !mdp)return;\n'
            '        if(!isCmdTxBusy())return;\n'
            '        const uint64_t t0=mach_absolute_time();\n'
            '        for(uint32_t us=0;us<maxUs;us+=50) {\n'
            '            if(!isCmdTxBusy()) {\n'
            '                uint64_t dns=0;absolutetime_to_nanoseconds(mach_absolute_time()-t0,&dns);\n'
            '                k70_frame_stats_on_tx_spin(&k70_frame_stats,uint32_t(dns/1000)+1u);\n'
            '                return;\n'
            '            }\n'
            '            IODelay(50);\n'
            '        }\n'
            '        uint64_t dns=0;absolutetime_to_nanoseconds(mach_absolute_time()-t0,&dns);\n'
            '        k70_frame_stats_on_tx_spin(&k70_frame_stats,uint32_t(dns/1000)+1u);\n'
            '        __atomic_store_n(&k70_dpu_tx_busy,0u,__ATOMIC_RELEASE);\n'
            '    }\n'
            '    void startDirect() {\n'
            '        unsigned mode=0;\n'
            '        if(!PE_parse_boot_argn("dpu-scanout",&mode,sizeof(mode)))\n'
            '            PE_parse_boot_argn("sheng-dpu-scanout",&mode,sizeof(mode));\n'
            '        if(mode<2 || !(native_ufs_dpu_state>>31) || !primary)return;\n'
            '        PE_Video video={};\n'
            '        if(PE_current_console(&video) || !video.v_baseAddr || video.v_baseAddr>0xffffffffull ||\n'
            '           !video.v_rowBytes || video.v_rowBytes>0xffffull || !video.v_height) {\n'
            '            native_dpu_direct_info[0]=0xdead0001u;\n'
            '            return;\n'
            '        }\n'
            '        IODeviceMemory *memory=IODeviceMemory::withRange(0xae01000,0x8f000);\n'
            '        mdpMap=memory?memory->map(kIOMapAnywhere|kIOMapInhibitCache):nullptr;\n'
            '        if(memory)memory->release();\n'
            '        directPages=static_cast<uint64_t *>(IOMallocData(8192*sizeof(uint64_t)));\n'
            '        IOWorkLoop *loop=getWorkLoop();\n'
            '        latchTimer=loop?IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::latchFired):nullptr;\n'
            '        fenceTimer=loop?IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::fenceFired):nullptr;\n'
            '        if(!mdpMap || !directPages || !latchTimer || !fenceTimer || loop->addEventSource(fenceTimer)!=kIOReturnSuccess || loop->addEventSource(latchTimer)!=kIOReturnSuccess) {\n'
            '            OSSafeReleaseNULL(mdpMap);OSSafeReleaseNULL(latchTimer);OSSafeReleaseNULL(fenceTimer);\n'
            '            if(directPages){IOFreeData(directPages,8192*sizeof(uint64_t));directPages=nullptr;}\n'
            '            native_dpu_direct_info[0]=0xdead0002u;\n'
            '            return;\n'
            '        }\n'
            '        mdp=reinterpret_cast<volatile uint32_t *>(mdpMap->getVirtualAddress());\n'
            '        directBootIova=uint32_t(video.v_baseAddr);\n'
            '        directBootStride=uint32_t(video.v_rowBytes);\n'
            '        const uint64_t bootBytes=video.v_rowBytes*video.v_height;\n'
            '        struct PipeDesc { uint32_t base, flushBit; };\n'
            '        static constexpr PipeDesc kAllPipes[10]={\n'
            '            {0x04000u, 1u<<0}, {0x06000u, 1u<<1}, {0x08000u, 1u<<2}, {0x0a000u, 1u<<3},\n'
            '            {0x24000u, 1u<<11}, {0x26000u, 1u<<12}, {0x28000u, 1u<<24}, {0x2a000u, 1u<<25},\n'
            '            {0x2c000u, 1u<<13}, {0x2e000u, 1u<<14},\n'
            '        };\n'
            '        directPipeCount=0;\n'
            '        directFlushMask=0;\n'
            '        uint32_t pipe0SrcSize=0,pipe0Fmt=0;\n'
            '        for(const PipeDesc &p:kAllPipes) {\n'
            '            const uint32_t srcSize=mdp[(p.base+0x00u)/4];\n'
            '            const uint32_t srcXy=mdp[(p.base+0x08u)/4];\n'
            '            const uint32_t outSize=mdp[(p.base+0x0cu)/4];\n'
            '            const uint32_t outXy=mdp[(p.base+0x10u)/4];\n'
            '            const uint32_t src0=mdp[(p.base+0x14u)/4];\n'
            '            const uint32_t stride0=mdp[(p.base+0x24u)/4];\n'
            '            const uint32_t fmt=mdp[(p.base+0x30u)/4];\n'
            '            const uint32_t opMode=mdp[(p.base+0x38u)/4];\n'
            '            if(srcSize || src0) {\n'
            '                IOLog("[k70-dpu] pipe 0x%x sz=0x%x xy=0x%x out=0x%x@0x%x src0=0x%x str=0x%x fmt=0x%x op=0x%x\\n",\n'
            '                      p.base,srcSize,srcXy,outSize,outXy,src0,stride0,fmt,opMode);\n'
            '            }\n'
            '            if(!srcSize || src0<directBootIova || uint64_t(src0-directBootIova)>=bootBytes)continue;\n'
            '            if(directPipeCount<kMaxDirectPipes) {\n'
            '                directPipes[directPipeCount]=p.base;\n'
            '                directPipeOffsets[directPipeCount]=src0-directBootIova;\n'
            '                if(directPipeCount==0){pipe0SrcSize=srcSize;pipe0Fmt=fmt;}\n'
            '                ++directPipeCount;\n'
            '                directFlushMask|=p.flushBit;\n'
            '            }\n'
            '        }\n'
            '        directCtlBase=0x15000u;\n'
            '        uint32_t ctlTop=0,ctlIntfActive=0,ctlPipeActive=0;\n'
            '        for(unsigned c=0;c<4;++c) {\n'
            '            const uint32_t base=0x15000u+c*0x1000u;\n'
            '            const uint32_t intfActive=mdp[(base+0xf4u)/4];\n'
            '            if(intfActive) {\n'
            '                directCtlBase=base;\n'
            '                ctlTop=mdp[(base+0x14u)/4];\n'
            '                ctlIntfActive=intfActive;\n'
            '                ctlPipeActive=mdp[(base+0xfcu)/4];\n'
            '                break;\n'
            '            }\n'
            '        }\n'
            '        if(!ctlIntfActive) {\n'
            '            ctlTop=mdp[(directCtlBase+0x14u)/4];\n'
            '            ctlPipeActive=mdp[(directCtlBase+0xfcu)/4];\n'
            '        }\n'
            '        directCtlFlush=directCtlBase+0x18u;\n'
            '        directCtlStart=directCtlBase+0x1cu;\n'
            '        const uint32_t intf1Timing=mdp[(0x35000u+0x00u)/4];\n'
            '        const uint32_t intf1Tear=mdp[(0x35000u+0x284u)/4];\n'
            '        const uint32_t intf1Vsync=mdp[(0x35000u+0x288u)/4];\n'
            '        const uint32_t intf1Line=mdp[(0x35000u+0x2b0u)/4];\n'
            '        const uint32_t intf1Auto=mdp[(0x35000u+0x2b4u)/4];\n'
            '        const uint32_t intf2Timing=mdp[(0x36000u+0x00u)/4];\n'
            '        const uint32_t ctlM3d=mdp[(directCtlBase+0xe4u)/4];\n'
            '        const uint32_t ctlDsc=mdp[(directCtlBase+0xe8u)/4];\n'
            '        IOLog("[k70-dpu] ctl0 lay=(0x%x,0x%x) ext=(0x%x,0x%x) top=0x%x fetch=0x%x m3d=0x%x dsc=0x%x intf=0x%x smmu=(0x%x,0x%x)\\n",\n'
            '              mdp[(directCtlBase+0x00u)/4],mdp[(directCtlBase+0x04u)/4],mdp[(directCtlBase+0x40u)/4],mdp[(directCtlBase+0x44u)/4],\n'
            '              ctlTop,ctlPipeActive,ctlM3d,ctlDsc,ctlIntfActive,native_ufs_dpu_live(0),native_ufs_dpu_live(1));\n'
            '        IOLog("[k70-dpu] pre-test intf1(tim=%u tear=0x%x vsync=0x%x frm=0x%x cnt=0x%x line=0x%x auto=0x%x) intr=(0x%x,0x%x)\\n",\n'
            '              intf1Timing&1u,intf1Tear,intf1Vsync,mdp[(0x35000u+0x170u)/4],mdp[(0x35000u+0x298u)/4],intf1Line,intf1Auto,mdp[0x014u/4],mdp[0x00cu/4]);\n'
            '        native_dpu_direct_info[1]=mdp[0];\n'
            '        native_dpu_direct_info[2]=directPipeCount;\n'
            '        native_dpu_direct_info[3]=directPipeCount>0?directPipes[0]:0;\n'
            '        native_dpu_direct_info[4]=directPipeCount>1?directPipes[1]:0;\n'
            '        native_dpu_direct_info[5]=directFlushMask;\n'
            '        native_dpu_direct_info[6]=directCtlBase;\n'
            '        native_dpu_direct_info[7]=ctlTop;\n'
            '        native_dpu_direct_info[8]=ctlIntfActive;\n'
            '        native_dpu_direct_info[9]=ctlPipeActive;\n'
            '        native_dpu_direct_info[10]=directBootIova;\n'
            '        native_dpu_direct_info[11]=directBootStride;\n'
            '        native_dpu_direct_info[12]=pipe0SrcSize;\n'
            '        native_dpu_direct_info[13]=pipe0Fmt;\n'
            '        native_dpu_direct_info[14]=(intf1Timing&1u)|((intf1Tear&1u)<<8)|((intf1Auto>>31)<<16)|((intf2Timing&1u)<<24);\n'
            '        if(!directPipeCount || !directFlushMask) {\n'
            '            IOLog("[k70-dpu] direct refused: no active pipe scanning 0x%x (mdp=0x%x ctl=0x%x top=0x%x intf=0x%x)\\n",\n'
            '                  directBootIova,mdp[0],directCtlBase,ctlTop,ctlIntfActive);\n'
            '            loop->removeEventSource(fenceTimer);loop->removeEventSource(latchTimer);\n'
            '            OSSafeReleaseNULL(mdpMap);OSSafeReleaseNULL(latchTimer);OSSafeReleaseNULL(fenceTimer);\n'
            '            IOFreeData(directPages,8192*sizeof(uint64_t));directPages=nullptr;mdp=nullptr;\n'
            '            native_dpu_direct_info[0]=0xdead0003u;\n'
            '            return;\n'
            '        }\n'
            '        directNeedStart=false;directAutorefresh=false;directPpDoneMask0=0;directPpDoneMask2=0;\n'
            '        for(unsigned i=0;i<directPipeCount;++i) {\n'
            '            mdp[(directPipes[i]+0x14u)/4]=directBootIova+directPipeOffsets[i];\n'
            '            mdp[(directPipes[i]+0x24u)/4]=directBootStride&0xffffu;\n'
            '        }\n'
            '        __asm__ volatile("dsb sy" ::: "memory");\n'
            '        auto waitFlushClear=[&]() -> uint32_t {\n'
            '            const uint64_t t0=mach_absolute_time();\n'
            '            for(unsigned spin=0;spin<800;++spin) {\n'
            '                if(!(mdp[directCtlFlush/4]&directFlushMask)) {\n'
            '                    uint64_t ns=0;\n'
            '                    absolutetime_to_nanoseconds(mach_absolute_time()-t0,&ns);\n'
            '                    return uint32_t(ns/1000);\n'
            '                }\n'
            '                IODelay(50);\n'
            '            }\n'
            '            return 0xffffffffu;\n'
            '        };\n'
            '        auto disableAutorefresh=[&]() {\n'
            '            const uint32_t autoCfg=mdp[(0x35000u+0x2b4u)/4];\n'
            '            if(!(autoCfg&0x80000000u)) {\n'
            '                if(autoCfg){mdp[(0x35000u+0x2b4u)/4]=0u;__asm__ volatile("dsb sy" ::: "memory");}\n'
            '                return;\n'
            '            }\n'
            '            // Mainline Linux dpu_hw_intf_disable_autorefresh() sequence for SM8550:\n'
            '            // 1. disconnect ext TE, 2. clear AUTOREFRESH_EN, 3. wait wr_ptr idle, 4. reconnect ext TE.\n'
            '            const uint32_t vsyncCfg=mdp[(0x35000u+0x288u)/4];\n'
            '            mdp[(0x35000u+0x288u)/4]=vsyncCfg&~(1u<<20);\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '            mdp[(0x35000u+0x2b4u)/4]=0u;\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '            const uint32_t vdisp=uint32_t(video.v_height);\n'
            '            for(unsigned us=0;us<50000u;us+=100u) {\n'
            '                const uint32_t ln=mdp[(0x35000u+0x2b0u)/4]&0xffffu;\n'
            '                if(ln==0u || ln>=vdisp)break;\n'
            '                IODelay(100);\n'
            '            }\n'
            '            mdp[(0x35000u+0x288u)/4]=vsyncCfg;\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '        };\n'
            '        uint32_t latchedUs=0xffffffffu;\n'
            '        if(intf1Timing&1u) {\n'
            '            mdp[directCtlFlush/4]=directFlushMask;\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '            latchedUs=waitFlushClear();\n'
            '        } else {\n'
            '            // Command-mode Dual-DSC panel (K70 UEFI leaves INTF_1 AUTOREFRESH=0x8000003c = 1 Hz).\n'
            '            // Mainline Linux dpu_encoder_phys_cmd.c disables autorefresh (0x0) and uses PP_DONE-synced CTL_START=1.\n'
            '            // Hardware test proved flush-only autorefresh (0x80000001) without CTL_START leaves Dual-DSC OLED on UEFI splash.\n'
            '            disableAutorefresh();\n'
            '            {\n'
            '                unsigned syncPp=0;PE_parse_boot_argn("k70-dpu-sync-ppdone",&syncPp,sizeof(syncPp));\n'
            '                directSyncPpDone=(syncPp!=0);\n'
            '                auto measureTe100ms=[&]() -> uint32_t {\n'
            '                    const uint32_t c0=mdp[(0x35000u+0x298u)/4]>>16;\n'
            '                    IODelay(100000);\n'
            '                    const uint32_t c1=mdp[(0x35000u+0x298u)/4]>>16;\n'
            '                    return (c1-c0)&0xffffu;\n'
            '                };\n'
            '                unsigned reqHz=0;\n'
            '                if(!PE_parse_boot_argn("k70-panel-hz",&reqHz,sizeof(reqHz))) {\n'
            '                    if(!PE_parse_boot_argn("vsync",&reqHz,sizeof(reqHz)))\n'
            '                        PE_parse_boot_argn("sheng-vsync",&reqHz,sizeof(reqHz));\n'
            '                }\n'
            '                const uint32_t teBefore=measureTe100ms();\n'
            '                uint32_t teAfter=teBefore;\n'
            '                int swRc=0;\n'
            '                uint32_t actualHz=(teBefore>=10u)?120u:60u;\n'
            '                if(reqHz>=120u && (intf1Tear&1u) && teBefore<10u) {\n'
            '                    IODeviceMemory *dsiMem=IODeviceMemory::withRange(0xae94000ull,0x1000ull);\n'
            '                    IOMemoryMap *dsiMap=dsiMem?dsiMem->map(kIOMapAnywhere|kIOMapInhibitCache):nullptr;\n'
            '                    if(dsiMem)dsiMem->release();\n'
            '                    if(dsiMap) {\n'
            '                        volatile uint32_t *dsi=reinterpret_cast<volatile uint32_t *>(dsiMap->getVirtualAddress());\n'
            '                        auto dsiSend=[&](const uint32_t *w,unsigned n) -> int {\n'
            '                            if((dsi[0x04u/4]&5u)!=5u)return 1;\n'
            '                            if(dsi[0x08u/4]&2u)return 2;\n'
            '                            if(dsi[0x15cu/4])return 3;\n'
            '                            if(dsi[0x110u/4]&(1u<<24))return 4;\n'
            '                            const uint32_t dma=dsi[0x3cu/4],sched=dsi[0x390u/4],len=dsi[0x4cu/4];\n'
            '                            dsi[0x110u/4]=(dsi[0x110u/4]&~0x55115501u)|1u;\n'
            '                            __asm__ volatile("dsb sy" ::: "memory");\n'
            '                            dsi[0x15cu/4]=0x30006u;\n'
            '                            __asm__ volatile("dsb sy" ::: "memory");\n'
            '                            for(unsigned i=0;i<n;++i){dsi[0x17cu/4]=w[i];__asm__ volatile("dsb sy" ::: "memory");}\n'
            '                            if(n&1u){dsi[0x17cu/4]=0u;__asm__ volatile("dsb sy" ::: "memory");}\n'
            '                            dsi[0x3cu/4]=(dma&0x2bffffffu)|0x10000000u;\n'
            '                            dsi[0x390u/4]=sched&~2u;\n'
            '                            dsi[0x4cu/4]=n*4u;\n'
            '                            __asm__ volatile("dsb sy" ::: "memory");\n'
            '                            dsi[0x90u/4]=1u;\n'
            '                            __asm__ volatile("dsb sy" ::: "memory");\n'
            '                            int rc=6;uint32_t st=0;\n'
            '                            for(unsigned us=0;us<50000u;us+=10u) {\n'
            '                                st=dsi[0x110u/4];\n'
            '                                if(st&(1u<<24)){rc=5;break;}\n'
            '                                if(st&1u){rc=0;break;}\n'
            '                                IODelay(10);\n'
            '                            }\n'
            '                            dsi[0x110u/4]=(st&~0x55115501u)|1u;\n'
            '                            dsi[0x15cu/4]=0u;\n'
            '                            dsi[0x1ecu/4]=1u;__asm__ volatile("dsb sy" ::: "memory");\n'
            '                            dsi[0x1ecu/4]=0u;\n'
            '                            dsi[0x3cu/4]=dma;dsi[0x390u/4]=sched;dsi[0x4cu/4]=len;\n'
            '                            __asm__ volatile("dsb sy" ::: "memory");\n'
            '                            return rc;\n'
            '                        };\n'
            '                        // K70 live DTB (vermeer-cn-firmware.dtb) timing@1 (120 Hz, same 1.2 GHz clk & DSC) HS DCS sequence\n'
            '                        struct DcsCmd { uint32_t w[3]; uint8_t n; };\n'
            '                        static constexpr DcsCmd k120Cmds[11] = {\n'
            '                            {{0x8015002fu, 0u, 0u}, 1},\n'
            '                            {{0x80150026u, 0u, 0u}, 1},\n'
            '                            {{0x8015008bu, 0u, 0u}, 1},\n'
            '                            {{0xc0390006u, 0x52aa55f0u, 0x00000008u}, 3},\n'
            '                            {{0x8015036fu, 0u, 0u}, 1},\n'
            '                            {{0x801510c0u, 0u, 0u}, 1},\n'
            '                            {{0x8015316fu, 0u, 0u}, 1},\n'
            '                            {{0x801520dfu, 0u, 0u}, 1},\n'
            '                            {{0xc0390006u, 0x52aa55f0u, 0x00000208u}, 3},\n'
            '                            {{0x801530ccu, 0u, 0u}, 1},\n'
            '                            {{0x801501ceu, 0u, 0u}, 1},\n'
            '                        };\n'
            '                        for(unsigned ci=0;ci<11;++ci) {\n'
            '                            swRc=dsiSend(k120Cmds[ci].w,k120Cmds[ci].n);\n'
            '                            if(swRc){swRc=(int)(ci+1)*100+swRc;break;}\n'
            '                            IODelay(100);\n'
            '                        }\n'
            '                        OSSafeReleaseNULL(dsiMap);\n'
            '                        if(!swRc) {\n'
            '                            const uint32_t vs120=(intf1Vsync&~0xffffu)|0x32u;\n'
            '                            mdp[(0x35000u+0x288u)/4]=vs120;\n'
            '                            __asm__ volatile("dsb sy" ::: "memory");\n'
            '                            IODelay(25000);\n'
            '                            teAfter=measureTe100ms();\n'
            '                            if(teAfter>=10u) {\n'
            '                                actualHz=120u;\n'
            '                            } else {\n'
            '                                mdp[(0x35000u+0x288u)/4]=intf1Vsync;\n'
            '                                __asm__ volatile("dsb sy" ::: "memory");\n'
            '                                actualHz=60u;\n'
            '                            }\n'
            '                        }\n'
            '                    } else { swRc=-1; }\n'
            '                }\n'
            '                __atomic_store_n(&k70_actual_panel_hz,actualHz,__ATOMIC_RELEASE);\n'
            '                k70_dpu_panel_switch[0]=reqHz;k70_dpu_panel_switch[1]=teBefore;\n'
            '                k70_dpu_panel_switch[2]=teAfter;k70_dpu_panel_switch[3]=(uint32_t)swRc;\n'
            '                IOLog("[k70-dpu] panel-hz req=%u actual=%u te100ms=%u->%u sw_rc=%d vsync=0x%x sync_pp=%u\\n",\n'
            '                      reqHz,actualHz,teBefore,teAfter,swRc,mdp[(0x35000u+0x288u)/4],directSyncPpDone?1u:0u);\n'
            '            }\n'
            '            unsigned tryAuto=0;PE_parse_boot_argn("k70-dpu-autorefresh",&tryAuto,sizeof(tryAuto));\n'
            '            mdp[0x018u/4]=0x00000f00u;\n'
            '            mdp[0x02cu/4]=0xc0000000u;\n'
            '            if(tryAuto && (intf1Tear&1u)) {\n'
            '                mdp[(0x35000u+0x2b4u)/4]=0x80000001u;\n'
            '            }\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '            mdp[directCtlFlush/4]=directFlushMask;\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '            mdp[directCtlStart/4]=1u;\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '            latchedUs=waitFlushClear();\n'
            '            if(latchedUs!=0xffffffffu) {\n'
            '                uint32_t ppWaitUs=0;\n'
            '                for(;ppWaitUs<40000u;ppWaitUs+=100u) {\n'
            '                    const uint32_t p0=mdp[0x014u/4]&0x00000f00u;\n'
            '                    const uint32_t p2=mdp[0x00cu/4]&0xc0000000u;\n'
            '                    if(p0 || p2) {\n'
            '                        IODelay(500);\n'
            '                        directPpDoneMask0=mdp[0x014u/4]&0x00000f00u;\n'
            '                        directPpDoneMask2=mdp[0x00cu/4]&0xc0000000u;\n'
            '                        break;\n'
            '                    }\n'
            '                    IODelay(100);\n'
            '                }\n'
            '                if(directPpDoneMask0)mdp[0x018u/4]=directPpDoneMask0;\n'
            '                if(directPpDoneMask2)mdp[0x02cu/4]=directPpDoneMask2;\n'
            '                IOLog("[k70-dpu] cmd-start test: flush_us=%u pp_done=(0x%x,0x%x) pp_us=%u auto_reg=0x%x vsync=0x%x\\n",\n'
            '                      latchedUs,directPpDoneMask0,directPpDoneMask2,ppWaitUs,mdp[(0x35000u+0x2b4u)/4],mdp[(0x35000u+0x288u)/4]);\n'
            '                if(tryAuto && (intf1Tear&1u) && (mdp[(0x35000u+0x2b4u)/4]==0x80000001u)) {\n'
            '                    // Verify 3 consecutive autonomous 60 Hz TE flush-only latches WITHOUT CTL_START.\n'
            '                    uint32_t aUs[3]={0xffffffffu,0xffffffffu,0xffffffffu};\n'
            '                    uint32_t aPp[3]={0,0,0},aFrm[3]={0,0,0},aCnt[3]={0,0,0};\n'
            '                    for(unsigned k=0;k<3;++k) {\n'
            '                        mdp[0x018u/4]=0x00000f00u;\n'
            '                        mdp[directCtlFlush/4]=directFlushMask;\n'
            '                        __asm__ volatile("dsb sy" ::: "memory");\n'
            '                        aUs[k]=waitFlushClear();\n'
            '                        IODelay(12000);\n'
            '                        aPp[k]=mdp[0x014u/4]&0x00000f00u;\n'
            '                        aFrm[k]=mdp[(0x35000u+0x170u)/4];\n'
            '                        aCnt[k]=mdp[(0x35000u+0x298u)/4];\n'
            '                        if(aUs[k]==0xffffffffu)break;\n'
            '                    }\n'
            '                    if(aUs[0]!=0xffffffffu && aUs[1]!=0xffffffffu && aUs[2]!=0xffffffffu) {\n'
            '                        directAutorefresh=true;directNeedStart=false;latchedUs=aUs[2];\n'
            '                        native_dpu_direct_info[14]|=(1u<<16);\n'
            '                        IOLog("[k70-dpu] INTF_1 60Hz TE autorefresh ACTIVE! auto=0x%x 3x_latch=%u/%u/%uus pp=0x%x/%x/%x frm=%u/%u/%u cnt=0x%x/%x/%x\\n",\n'
            '                              mdp[(0x35000u+0x2b4u)/4],aUs[0],aUs[1],aUs[2],aPp[0],aPp[1],aPp[2],aFrm[0],aFrm[1],aFrm[2],aCnt[0],aCnt[1],aCnt[2]);\n'
            '                    } else {\n'
            '                        // Cleanly disable autorefresh (auto=0x0, NEVER restore 0x8000003c) before cmd-start mode!\n'
            '                        disableAutorefresh();\n'
            '                        native_dpu_direct_info[14]&=~(1u<<16);\n'
            '                        if(directPpDoneMask0)mdp[0x018u/4]=directPpDoneMask0;\n'
            '                        if(directPpDoneMask2)mdp[0x02cu/4]=directPpDoneMask2;\n'
            '                        mdp[directCtlFlush/4]=directFlushMask;\n'
            '                        __asm__ volatile("dsb sy" ::: "memory");\n'
            '                        mdp[directCtlStart/4]=1u;\n'
            '                        __asm__ volatile("dsb sy" ::: "memory");\n'
            '                        (void)waitFlushClear();\n'
            '                        directNeedStart=true;\n'
            '                        __atomic_store_n(&k70_dpu_tx_busy,1u,__ATOMIC_RELEASE);\n'
            '                        waitCmdTxIdle(35000u);\n'
            '                        IOLog("[k70-dpu] autorefresh test failed (%u/%u/%u); disabled auto=0x%x, using cmd-start-ppdone\\n",\n'
            '                              aUs[0],aUs[1],aUs[2],mdp[(0x35000u+0x2b4u)/4]);\n'
            '                    }\n'
            '                } else {\n'
            '                    native_dpu_direct_info[14]&=~(1u<<16);\n'
            '                    directNeedStart=true;\n'
            '                }\n'
            '            }\n'
            '        }\n'
            '        native_dpu_direct_info[15]=latchedUs;\n'
            '        if(latchedUs==0xffffffffu) {\n'
            '            IOLog("[k70-dpu] direct refused: latch timeout (pipes=%u mask=0x%x ctl=0x%x top=0x%x flush=0x%x intf=0x%x tear=%u auto=0x%x)\\n",\n'
            '                  directPipeCount,directFlushMask,directCtlBase,ctlTop,mdp[directCtlFlush/4],ctlIntfActive,intf1Tear&1u,mdp[(0x35000u+0x2b4u)/4]);\n'
            '            loop->removeEventSource(fenceTimer);loop->removeEventSource(latchTimer);\n'
            '            OSSafeReleaseNULL(mdpMap);OSSafeReleaseNULL(latchTimer);OSSafeReleaseNULL(fenceTimer);\n'
            '            IOFreeData(directPages,8192*sizeof(uint64_t));directPages=nullptr;mdp=nullptr;\n'
            '            native_dpu_direct_info[0]=0xdead0004u;\n'
            '            return;\n'
            '        }\n'
            '        native_dpu_direct_info[0]=directNeedStart?2u:1u;\n'
            '        IOLog("[k70-dpu] direct active (%s, latch=%uus, pipes=%u[0x%x,0x%x] offs=[0x%x,0x%x] mask=0x%x ctl=0x%x top=0x%x boot=0x%x/%u pp=0x%x/0x%x auto=0x%x)\\n",\n'
            '              directNeedStart?"cmd-start-ppdone":(directAutorefresh?"te-autorefresh-60hz":"flush-only"),latchedUs,directPipeCount,directPipes[0],\n'
            '              directPipeCount>1?directPipes[1]:0,directPipeOffsets[0],directPipeCount>1?directPipeOffsets[1]:0,\n'
            '              directFlushMask,directCtlBase,ctlTop,directBootIova,directBootStride,directPpDoneMask0,directPpDoneMask2,mdp[(0x35000u+0x2b4u)/4]);\n'
            '        PE_parse_boot_argn("k70-fence",&cacheFence,sizeof(cacheFence));unsigned irqWake=1;PE_parse_boot_argn("k70-irq",&irqWake,sizeof(irqWake));\n'
            '        if(irqWake)fenceWakeSrc=IOInterruptEventSource::interruptEventSource(this,&NativeLegacyDisplay::fenceWakeFired);\n'
            '        if(fenceWakeSrc && loop->addEventSource(fenceWakeSrc)==kIOReturnSuccess) {\n'
            '            k70_gpu_disp_wake_ctx=this;\n'
            '            __atomic_store_n(&k70_gpu_disp_wake_fn,&NativeLegacyDisplay::dispWakeTrampoline,__ATOMIC_RELEASE);\n'
            '        } else { OSSafeReleaseNULL(fenceWakeSrc); }\n'
            '        directOn=true;gDirectDisplay=this;\n'
            '    }',
        ),
        (
            '    void flip(uint32_t iova,uint32_t stride) {\n'
            '        shownStride=stride;\n'
            '        for(uint32_t vig:kVig){mdp[(vig+0x14)/4]=iova;mdp[(vig+0x24)/4]=stride&0xffff;}\n'
            '        __asm__ volatile("dsb sy" ::: "memory");\n'
            '        mdp[kCtlFlush/4]=0x3;\n'
            '        __asm__ volatile("dsb sy" ::: "memory");\n'
            '    }',
            '    void flip(uint32_t iova,uint32_t stride) {\n'
            '        if(directNeedStart) {\n'
            '            // Never issue CTL_START while previous cmd-mode frame is still mid-transfer on DSI0.\n'
            '            waitCmdTxIdle(35000u);\n'
            '            if(directPpDoneMask0)mdp[0x018u/4]=directPpDoneMask0;\n'
            '            if(directPpDoneMask2)mdp[0x02cu/4]=directPpDoneMask2;\n'
            '            __atomic_store_n(&k70_dpu_tx_busy,1u,__ATOMIC_RELEASE);\n'
            '            directTxStart=mach_absolute_time();\n'
            '        }\n'
            '        shownStride=stride;\n'
            '        for(unsigned i=0;i<directPipeCount;++i) {\n'
            '            mdp[(directPipes[i]+0x14u)/4]=iova+directPipeOffsets[i];\n'
            '            mdp[(directPipes[i]+0x24u)/4]=stride&0xffffu;\n'
            '        }\n'
            '        __asm__ volatile("dsb sy" ::: "memory");\n'
            '        mdp[directCtlFlush/4]=directFlushMask;\n'
            '        __asm__ volatile("dsb sy" ::: "memory");\n'
            '        if(directNeedStart) {\n'
            '            mdp[directCtlStart/4]=1u;\n'
            '            __asm__ volatile("dsb sy" ::: "memory");\n'
            '        }\n'
            '    }',
        ),
        (
            '        gpuTraceEvent(GpuTraceDisplayLatch,0,traceId(latchRequest),mdp[kCtlFlush/4],ns,shownSlot,pendingSlot);\n'
            '        if((mdp[kCtlFlush/4]&0x3) && ns<50000000ull){latchTimer->setTimeoutUS(500);return;}',
            '        const uint32_t flush=mdp[directCtlFlush/4];\n'
            '        gpuTraceEvent(GpuTraceDisplayLatch,0,traceId(latchRequest),flush,ns,shownSlot,pendingSlot);\n'
            '        bool waitMore=(flush&directFlushMask)!=0;\n'
            '        if(!waitMore && directNeedStart && directSyncPpDone) {\n'
            '            const bool startBusy=(mdp[directCtlStart/4]&1u)!=0;\n'
            '            if(directPpDoneMask0 || directPpDoneMask2) {\n'
            '                const bool pp0Done=!directPpDoneMask0 || ((mdp[0x014u/4]&directPpDoneMask0)==directPpDoneMask0);\n'
            '                const bool pp2Done=!directPpDoneMask2 || ((mdp[0x00cu/4]&directPpDoneMask2)==directPpDoneMask2);\n'
            '                if(startBusy || !pp0Done || !pp2Done)waitMore=true;\n'
            '            } else if(startBusy || ns<12000000ull) {\n'
            '                waitMore=true;\n'
            '            }\n'
            '        }\n'
            '        if(waitMore && ns<50000000ull){latchTimer->setTimeoutUS(directSyncPpDone?500:100);return;}\n'
            '        if(directNeedStart && directSyncPpDone) {\n'
            '            if(directPpDoneMask0)mdp[0x018u/4]=directPpDoneMask0;\n'
            '            if(directPpDoneMask2)mdp[0x02cu/4]=directPpDoneMask2;\n'
            '            __atomic_store_n(&k70_dpu_tx_busy,0u,__ATOMIC_RELEASE);\n'
            '        }\n'
            '        if(directNeedStart && directSyncPpDone && (directPpDoneMask0 || directPpDoneMask2))k70_frame_pp(&k70_frame_stats,nowUs(),!waitMore);\n'
            '        if(ns>=50000000ull && directLateLogCount<4u) {\n'
            '            directLateLogCount++;\n'
            '            IOLog("[k70-dpu] latch LATE #%u flip=%u flush=0x%x start=0x%x intr=(0x%x,0x%x) line=0x%x auto=0x%x\\n",\n'
            '                  directLateLogCount,native_legacy_direct[0],flush,mdp[directCtlStart/4],mdp[0x014u/4],mdp[0x00cu/4],mdp[(0x35000u+0x2b0u)/4],mdp[(0x35000u+0x2b4u)/4]);\n'
            '        }\n'
            '        const uint32_t fn=native_legacy_direct[0];\n'
            '        if(fn==1u || fn==2u || fn==5u || fn==50u || fn==200u) {\n'
            '            uint32_t px0=0,pxMid=0;\n'
            '            if(pendingSlot>=0 && directSlots[pendingSlot].memory) {\n'
            '                directSlots[pendingSlot].memory->readBytes(0,&px0,4);\n'
            '                directSlots[pendingSlot].memory->readBytes(uint64_t(shownStride)*1600ull+720ull*4ull,&pxMid,4);\n'
            '            }\n'
            '            IOLog("[k70-dpu] flip#%u slot=%d iova=0x%x str=%u vig0=0x%x/%u vig1=0x%x/%u smmu=(0x%x,0x%x) auto=0x%x cnt=0x%x sw=0x%x px=(0x%x,0x%x)\\n",\n'
            '                  fn,pendingSlot,pendingSlot>=0?directSlots[pendingSlot].iova:0u,shownStride,\n'
            '                  mdp[(directPipes[0]+0x14u)/4],mdp[(directPipes[0]+0x24u)/4],\n'
            '                  directPipeCount>1?mdp[(directPipes[1]+0x14u)/4]:0u,directPipeCount>1?mdp[(directPipes[1]+0x24u)/4]:0u,\n'
            '                  native_ufs_dpu_live(0),native_ufs_dpu_live(1),\n'
            '                  mdp[(0x35000u+0x2b4u)/4],mdp[(0x35000u+0x298u)/4],\n'
            '                  mdp[(directPipes[0]+0x70u)/4],px0,pxMid);\n'
            '        }',
        ),
        (
            '        flip(kBootIova,kBootStride);directBoot=true;shownSlot=-1;',
            '        fenceReadyFor=nullptr;flip(directBootIova,directBootStride);if(directNeedStart)waitCmdTxIdle(35000u);directBoot=true;shownSlot=-1;',
        ),
    ]
    for old, new in replacements:
        require(source.count(old) == 1, f'K70 NativeLegacyDisplay.cpp patch anchor mismatch:\n{old[:140]}')
        source = source.replace(old, new, 1)
    return source


r = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))


def compile_cpp(src, dst, extra=()):
    cmd, args, i = [], r['arguments'], 0
    while i < len(args):
        value = args[i]
        if value == r['file']:
            cmd.append(str(src))
        elif value == '-o':
            cmd += ['-o', str(dst)]
            i += 1
        elif value in ('-MF', '-MT', '-MJ'):
            i += 1
        elif value == '-Xclang' and args[i + 1].startswith('-W'):
            i += 1
        elif not value.startswith('-W'):
            cmd.append(value)
        i += 1
    cmd += ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unnecessary-virtual-specifier',
            '-Wno-c99-designator', '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
            '-I', str(ROOT / '.cache/xnu-work/osfmk'), *extra]
    run(cmd, cwd=r['directory'])


# Stage & compile NativeLegacyDisplay.cpp in OUT (never modifying src/UniXNU/drivers/GopFramebuffer/)
gop_dir = ROOT / 'drivers/GopFramebuffer'
staged_ld = OUT / 'NativeLegacyDisplay.cpp'
staged_ld.write_text(adapt_k70_legacy_display((gop_dir / 'NativeLegacyDisplay.cpp').read_text()))
obj = OUT / 'NativeLegacyDisplay.o'
compile_cpp(staged_ld, obj, extra=['-I', str(OUT), '-I', str(gop_dir), '-I', str(DEVICE / 'package')])
check_object(obj.read_bytes(), 'NativeLegacyDisplay')


def macho(data):
    magic, cpu, _, _, count = struct.unpack_from('<5I', data)
    require(magic == 0xfeedfacf and cpu == 0x100000c, 'arm64 Mach-O object')
    commands, segments, offset = [], [], 32
    for _ in range(count):
        command, size = struct.unpack_from('<2I', data, offset)
        commands.append((command, offset, size))
        if command == 0x19:
            nsects = struct.unpack_from('<I', data, offset + 64)[0]
            sections = []
            for i in range(nsects):
                at = offset + 72 + 80 * i
                va, length, fileoff = struct.unpack_from('<QQI', data, at + 32)
                sections.append({'name': data[at:at + 16].rstrip(b'\0').decode(), 'va': va, 'size': length,
                                 'fileoff': fileoff, 'command_offset': at})
            segments.append({'sections': sections})
        offset += size
    return {'commands': commands, 'segments': segments}


raw = obj.read_bytes()
image = macho(raw)
st = next(p for c, p, _ in image['commands'] if c == 2)
sy, count, strings, _ = struct.unpack_from('<4I', raw, st + 8)
symbols = []
for i in range(count):
    ix, kind, section, _, va = struct.unpack_from('<IBBHQ', raw, sy + i * 16)
    symbols.append((raw[strings + ix:raw.index(b'\0', strings + ix)].decode(), va, kind))
vtable = next(va for name, va, _ in symbols if name == '__ZTV19NativeLegacyDisplay')
entries = {}
for segment in image['segments']:
    for sec in segment['sections']:
        if sec['va'] <= vtable < sec['va'] + sec['size']:
            ro, rc = struct.unpack_from('<2I', raw, sec['command_offset'] + 56)
            for i in range(rc):
                offset, bits = struct.unpack_from('<2I', raw, ro + i * 8)
                if bits >> 27 & 1 and bits >> 25 & 3 == 3 and bits >> 28 == 11:
                    word = struct.unpack_from('<Q', raw, sec['fileoff'] + offset)[0]
                    entries[sec['va'] + offset] = (symbols[bits & 0xffffff][0], word)
compiled = [entries.get(vtable + 16 + i * 8) for i in range(len(slots))]
require(all(compiled) and vtable + 16 + len(slots) * 8 not in entries, f'Exact owned {len(slots)}-entry vtable')
for i, (name, word) in enumerate(compiled):
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == slots[i][1],
            f'Slot {i} ({name}) signed with IA, address diversity and original diversity {slots[i][1]:#x}')
family = range(*(int(x, 16) for x in abi['family_text']))
bindings = {name: int(va, 16) + slide for name, va in abi['bindings'].items()}
owned, native = [], []
for i, (name, _) in enumerate(compiled):
    if name.startswith(('__ZN19NativeLegacyDisplay', '__ZNK19NativeLegacyDisplay')):
        owned.append(i)
    elif '25IOMobileFramebufferLegacy' in name:
        require(i not in pure, f'No unresolved original abstract target at slot {i}')
        require(bindings.get(name, slots[i][0] + slide) == slots[i][0] + slide, 'One original address per name')
        bindings[name] = slots[i][0] + slide
    else:
        require(i < BASE and slots[i][0] not in family, f'Slot {i} ({name}) is inherited unchanged by original family')
        native.append(i)
require(pure <= set(owned), 'Every original abstract slot is implemented by the owned backend')
undefined = {n for n, _, k in symbols if k == 1 and 'IOMobileFramebufferLegacy' in n}
require(undefined <= set(bindings), 'Every original-class import is bound: ' + ', '.join(sorted(undefined - set(bindings))))

asm = OUT / 'original-bindings.S'
DATA = {'__ZN25IOMobileFramebufferLegacy10gMetaClassE', '__ZTV25IOMobileFramebufferLegacy'}
text, addresses = '.text\n.p2align 2\n', ''
for name, va in sorted(bindings.items()):
    target = f'{va:#x}'
    if name in DATA:
        addresses += f'.globl {name}\n.set {name}, {va:#x}\n'
    else:
        addresses += f'.globl {name}.original\n.set {name}.original, {target}\n'
        text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
asm.write_text(text)
(OUT / 'original-addresses.S').write_text(addresses)
sdk = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', asm, '-o', OUT / 'original-bindings.o'])
run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', OUT / 'original-addresses.S', '-o', OUT / 'original-addresses.o'])

objcopy = shutil.which('llvm-objcopy') or '/opt/homebrew/opt/llvm@22/bin/llvm-objcopy'
if not Path(objcopy).is_file():
    objcopy = '/opt/homebrew/opt/llvm/bin/llvm-objcopy'
require(Path(objcopy).is_file(), f'missing llvm-objcopy: {objcopy}')
late = OUT / 'NativeLegacyDisplay.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp', obj, late])

source = DEVICE / 'package/LegacyDisplayProbe.cpp'
keystore_source = DEVICE / 'package/KeyStoreProbe.cpp'
compile_cpp(source, OUT / 'LegacyDisplayProbe.o')

native_adreno = os.environ.get('XNU_NATIVE_ADRENO', '0') == '1'
adreno_stubs = '' if native_adreno else '''
// Strong stubs for optional Adreno GPU symbols when CONFIG_XNU_NATIVE_ADRENO is disabled.
extern "C" volatile uint32_t native_adreno_method_stats[20][4];
extern "C" uint32_t native_adreno_submit_count(void) {return 0;}
extern "C" volatile uint64_t native_adreno_fence_wake[8];
extern "C" bool native_adreno_fences(uint32_t *,uint32_t *) {return false;}
extern "C" bool native_adreno_fences_detail(uint32_t *,uint32_t *,uint32_t *) {return false;}
extern "C" bool native_adreno_surface_fence(uint64_t,uint64_t,uint64_t,void *) {return false;}
extern "C" void native_adreno_register_display_wake(void (*)(void *),void *) {}
extern "C" void native_adreno_arm_display_watch(uint32_t,uint32_t,uint32_t,bool) {}
extern "C" void native_adreno_disarm_display_watch(void) {}
extern "C" int native_gpu_trace_enabled(void) {return 0;}
extern "C" void native_gpu_trace_record(uint32_t,uint32_t,const uint64_t *,uint32_t) {}
extern "C" {void (*k70_gpu_disp_wake_fn)(void *); void *k70_gpu_disp_wake_ctx; volatile uint32_t k70_gpu_disp_want_wake;}
'''

support = OUT / 'LegacyDisplaySupport27.cpp'
support.write_text(f'''// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <IOKit/IOLocks.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
extern "C" IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *);
extern "C" OSObject *native_legacy_surface_create(OSObject *,void *,OSDictionary *);
extern "C" IOReturn native_legacy_surface_allocate(OSObject *);
extern "C" uint64_t native_legacy_surface_width(OSObject *),native_legacy_surface_height(OSObject *);
extern "C" uint64_t native_legacy_surface_stride(OSObject *);
extern "C" uint32_t native_legacy_surface_format(OSObject *),native_legacy_surface_planes(OSObject *);
extern "C" OSObject *native_legacy_default_surface_create(OSObject *root,uint32_t width,uint32_t height) {{
    if(!root || !width || !height || width>16384 || height>16384)return nullptr;
    const uint64_t stride=(uint64_t(width)*4+127)&~uint64_t(127);
    const uint64_t bytes=(stride*height+4095)&~uint64_t(4095);
    OSDictionary *properties=OSDictionary::withCapacity(6);
    if(!properties)return nullptr;
    const char *keys[]={{"IOSurfaceWidth","IOSurfaceHeight","IOSurfaceBytesPerRow",
                        "IOSurfaceBytesPerElement","IOSurfacePixelFormat","IOSurfaceAllocSize"}};
    const uint64_t values[]={{width,height,stride,4,0x42475241,bytes}};
    bool valid=true;
    for(unsigned i=0;i<6 && valid;++i) {{
        OSNumber *number=OSNumber::withNumber(values[i],64);
        valid=number && properties->setObject(keys[i],number);
        if(number)number->release();
    }}
    OSObject *surface=valid?native_legacy_surface_create(root,nullptr,properties):nullptr;
    properties->release();
    if(!surface){{printf("K70-FB: default surface factory failed\\n");return nullptr;}}
    IOReturn status=native_legacy_surface_allocate(surface);
    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);
    valid=status==kIOReturnSuccess && memory && memory->getLength()>=bytes &&
          native_legacy_surface_width(surface)==width && native_legacy_surface_height(surface)==height &&
          native_legacy_surface_stride(surface)==stride && native_legacy_surface_format(surface)==0x42475241 &&
          native_legacy_surface_planes(surface)==0;
    printf("K70-FB: default surface %p status 0x%x valid %u %ux%u stride %llu bytes %llu\\n",
           surface,status,valid,width,height,stride,bytes);
    if(!valid){{surface->release();return nullptr;}}
    return surface;
}}
extern "C" uint64_t native_legacy_surface_allocation(OSObject *surface) {{
    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);return memory?memory->getLength():0;
}}
extern "C" const unsigned native_legacy_request_layout[6]={{{R['rect0']},{R['rect1']},{R['masks']},{R['options']},{R['dims']},{R['surfaces']}}};
extern "C" {{
char boot_progress_ext[8][48];
char boot_progress_ext_wide[2][112];
volatile int32_t native_keyboard_hid_stats[6];
}}
static IOLock *k70_apps_smmu_lock;
extern "C" bool sm8550_apps_smmu_lock(void) {{
    IOLock *lock = __atomic_load_n(&k70_apps_smmu_lock, __ATOMIC_ACQUIRE);
    if (!lock) {{
        IOLock *candidate = IOLockAlloc();
        if (!candidate) return false;
        if (__atomic_compare_exchange_n(&k70_apps_smmu_lock, &lock, candidate, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
            lock = candidate;
        else
            IOLockFree(candidate);
    }}
    IOLockLock(lock);
    return true;
}}
extern "C" void sm8550_apps_smmu_unlock(void) {{IOLockUnlock(k70_apps_smmu_lock);}}
extern "C" int boot_progress_prepare_scanout(void) {{return 1;}}
extern "C" void boot_progress_cancel_scanout(void) {{}}
extern "C" void boot_progress_stage(const char *) {{}}
extern "C" int boot_progress_pulse_anchor(uintptr_t,uint64_t,unsigned,unsigned,unsigned) {{return 0;}}
extern "C" int boot_log_export_put(uint32_t,uint32_t,uint32_t,const void *,uint32_t) {{return -1;}}
extern "C" kern_return_t iokit_physical_descriptor_close_notify(IOMemoryDescriptor *,void (*)(void *),void *) {{return KERN_NOT_SUPPORTED;}}
{adreno_stubs}''')
compile_cpp(support, OUT / 'LegacyDisplaySupport27.o')
compile_cpp(keystore_source, OUT / 'KeyStoreProbe.o')

extra_objs = []
gpu_probe_source = DEVICE / 'package/K70GpuPowerProbe.cpp'
if native_adreno:
    require(gpu_probe_source.is_file(), f'missing {gpu_probe_source}')
    compile_cpp(gpu_probe_source, OUT / 'K70GpuPowerProbe.o', extra=[
        '-Wno-pointer-bool-conversion', '-Wno-tautological-pointer-compare',
        '-I', str(DEVICE / 'package'),
        '-I', str(ROOT / 'drivers/Adreno740'),
        '-I', str(ROOT / 'kits/AdrenoPM4'),
        '-I', str(ROOT / 'kits/AdrenoFirmware'),
        '-I', str(ROOT / 'kits/ArmSmmu4K'),
        '-I', str(ROOT / 'kits/Sm8550Platform'),
        '-I', str(ROOT / 'build/sheng-gmu'),
        '-I', str(ROOT / 'build/sheng-gpu-smmu'),
        '-I', str(ROOT / 'build/adreno740/include'),
    ])
    extra_objs.append(OUT / 'K70GpuPowerProbe.o')

# M3 Thermal + ThermalLevel + EPSS CPUFreq governor
m3_inc = ['-Wno-pointer-bool-conversion', '-Wno-tautological-pointer-compare', '-I', str(DEVICE / 'package')]
compile_cpp(DEVICE / 'package/ThermalProbe.cpp', OUT / 'ThermalProbe.o', extra=m3_inc)
compile_cpp(DEVICE / 'package/ThermalLevel.cpp', OUT / 'ThermalLevel.o', extra=m3_inc)
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_ThermalLevel.cpp',
     OUT / 'ThermalLevel.o', OUT / 'ThermalLevel.late.o'])
compile_cpp(DEVICE / 'package/CpuFreqProbe.cpp', OUT / 'CpuFreqProbe.o', extra=m3_inc)
extra_objs += [OUT / 'ThermalProbe.o', OUT / 'ThermalLevel.late.o', OUT / 'CpuFreqProbe.o']

print(run(['python3', ROOT / 'scripts/build-arm-driver.py', 'NativeKeyStoreEvents'], text=True), end='')
keyevents = ROOT / 'build/apple-key-store-state'
keyevents_late = keyevents / 'NativeKeyStoreEvents.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeKeyStoreEvents.cpp',
     keyevents / 'NativeKeyStoreEvents.o', keyevents_late])

# Stage & compile NativeGOPPresenter.cpp in OUT so fb-gpu=1 OR sheng-fb-gpu=1 works without touching src/*
gop = ROOT / 'build/native-gop-presenter'
gop.mkdir(parents=True, exist_ok=True)
gop_src_text = (gop_dir / 'NativeGOPPresenter.cpp').read_text()
old_fbgpu = '{unsigned v=0;PE_parse_boot_argn("sheng-fb-gpu",&v,sizeof v);gpuMode=(v==1);}'
new_fbgpu = '{unsigned v=0;if(!PE_parse_boot_argn("fb-gpu",&v,sizeof v))PE_parse_boot_argn("sheng-fb-gpu",&v,sizeof v);gpuMode=(v==1);}'
require(gop_src_text.count(old_fbgpu) == 1, 'NativeGOPPresenter.cpp sheng-fb-gpu anchor mismatch')
staged_gop = gop / 'NativeGOPPresenter.cpp'
staged_gop.write_text(gop_src_text.replace(old_fbgpu, new_fbgpu, 1))
compile_cpp(staged_gop, gop / 'NativeGOPPresenter.o', extra=['-I', str(gop_dir)])
check_object((gop / 'NativeGOPPresenter.o').read_bytes(), 'NativeGOPPresenter')
gop_late = gop / 'NativeGOPPresenter.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeGOPPresenter.cpp',
     gop / 'NativeGOPPresenter.o', gop_late])


def object_symbols(data):
    commands = macho(data)['commands']
    st = next(p for c, p, _ in commands if c == 2)
    sy, count, strings, _ = struct.unpack_from('<4I', data, st + 8)
    found = []
    for i in range(count):
        ix, kind, _, _, va = struct.unpack_from('<IBBHQ', data, sy + i * 16)
        found.append((data[strings + ix:data.index(b'\0', strings + ix)].decode(), va, kind))
    return found


def object_vtable(data, found, name, count):
    va = next(v for n, v, _ in found if n == name)
    entries = {}
    for segment in macho(data)['segments']:
        for sec in segment['sections']:
            if sec['va'] <= va < sec['va'] + sec['size']:
                ro, rc = struct.unpack_from('<2I', data, sec['command_offset'] + 56)
                for i in range(rc):
                    offset, bits = struct.unpack_from('<2I', data, ro + i * 8)
                    if bits >> 27 & 1 and bits >> 25 & 3 == 3 and bits >> 28 == 11:
                        entries[sec['va'] + offset] = (found[bits & 0xffffff][0],
                                                       struct.unpack_from('<Q', data, sec['fileoff'] + offset)[0])
    return [entries.get(va + 16 + i * 8) for i in range(count)]


AES_OUT = OUT / 'software-aes'
AES_OUT.mkdir(parents=True, exist_ok=True)
AES_ABI_PATH = Path(__file__).resolve().with_name('software-aes-24A446-v57ap.json')
aes_abi = json.loads(AES_ABI_PATH.read_text())
require(aes_abi['kernelcache_sha256'] == abi['kernelcache_sha256'], 'AES fixture of the same collection')
require(int(aes_abi['instance_size'], 16) == 0x120, 'IOAESAccelerator instance size of OriginalAESABI.h')
aes_hdr = (ROOT / 'drivers/SoftwareAES/OriginalAESABI.h').read_text()
aes_hdr = aes_hdr.replace(
    '  virtual const char *getAlgorithmName();',
    '  const char *getAlgorithmName() override;',
    1,
).replace(
    'class IOCryptoAccelerator : public IOService {\n  OSDeclareDefaultStructors(IOCryptoAccelerator)\n};',
    'class IOCryptoAccelerator : public IOService {\n  OSDeclareDefaultStructors(IOCryptoAccelerator)\npublic:\n  virtual const char *getAlgorithmName();\n};',
    1,
)
(AES_OUT / 'OriginalAESABI.h').write_text(aes_hdr)
shutil.copyfile(ROOT / 'drivers/SoftwareAES/NativeAES.cpp', AES_OUT / 'NativeAES.cpp')
compile_cpp(AES_OUT / 'NativeAES.cpp', AES_OUT / 'NativeAES.o', extra=['-DNATIVE_AES_DARWIN26=1', '-I', str(AES_OUT)])
aes_raw = (AES_OUT / 'NativeAES.o').read_bytes()
aes_found = object_symbols(aes_raw)
aes_slots = [(int(t, 16), int(d, 16)) for t, d in aes_abi['slots']]
aes_pure = int(aes_abi['pure_target'], 16)
aes_bindings = {n: int(v, 16) + slide for n, v in aes_abi['bindings'].items()}
aes_vt = '__ZTV9NativeAES'
aes_family = ('19IOCryptoAccelerator', '16IOAESAccelerator')
aes_entries = object_vtable(aes_raw, aes_found, aes_vt, len(aes_slots) + 1)
require(all(aes_entries[:len(aes_slots)]) and not aes_entries[len(aes_slots)],
        f'{aes_vt}: exactly the {len(aes_slots)} IOAESAccelerator entries')
aes_own = ('__ZN9NativeAES', '__ZNK9NativeAES')
for i, (name, word) in enumerate(aes_entries[:len(aes_slots)]):
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == aes_slots[i][1],
            f'{aes_vt} slot {i} ({name}) signed with original diversity {aes_slots[i][1]:#x}')
    if name.startswith(aes_own):
        continue
    if any(c in name for c in aes_family):
        require(aes_slots[i][0] != aes_pure, f'{aes_vt} slot {i}: abstract original slot is implemented')
        require(aes_bindings.setdefault(name, aes_slots[i][0] + slide) == aes_slots[i][0] + slide,
                f'{aes_vt} slot {i} ({name}) is the original entry')
    else:
        require(i < BASE, f'{aes_vt} slot {i} ({name}) is a kernel method within IOService slots')
aes_used = {n for n, _, k in aes_found if k == 1 and any(c in n for c in aes_family)}
require(not (aes_used - set(aes_bindings)), f'AES imports bound to collection: {sorted(aes_used - set(aes_bindings))}')
aes_used |= {e[0] for e in aes_entries[:len(aes_slots)] if not e[0].startswith(aes_own) and any(c in e[0] for c in aes_family)}
aes_text, aes_addresses = '.text\n.p2align 2\n', ''
for name in sorted(aes_used):
    va = aes_bindings[name]
    if name.endswith('10gMetaClassE') or name.startswith('__ZTV'):
        aes_addresses += f'.globl {name}\n.set {name}, {va:#x}\n'
    else:
        aes_addresses += f'.globl {name}.original\n.set {name}.original, {va:#x}\n'
        aes_text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
(AES_OUT / 'aes-bindings.S').write_text(aes_text)
(AES_OUT / 'aes-addresses.S').write_text(aes_addresses)
for stem in ('aes-bindings', 'aes-addresses'):
    run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', AES_OUT / (stem + '.S'), '-o', AES_OUT / (stem + '.o')])
aes_late = AES_OUT / 'NativeAES.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeAES.cpp',
     AES_OUT / 'NativeAES.o', aes_late])
aes_probe_source = DEVICE / 'package/SoftwareAesProbe.cpp'
compile_cpp(aes_probe_source, AES_OUT / 'SoftwareAesProbe.o')

netstack_source = DEVICE / 'package/NetworkStackProbe.cpp'
compile_cpp(netstack_source, OUT / 'NetworkStackProbe.o')
netstack_late = OUT / 'NetworkStackProbe.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NetworkStackProbe.cpp',
     OUT / 'NetworkStackProbe.o', netstack_late])

archive = OUT / 'libNativeLegacyDisplay.late.a'
archive.unlink(missing_ok=True)
run(['xcrun', 'ar', 'rcs', archive, late, OUT / 'original-bindings.o', OUT / 'original-addresses.o',
     OUT / 'LegacyDisplayProbe.o', OUT / 'LegacyDisplaySupport27.o', *extra_objs,
     gop_late, OUT / 'KeyStoreProbe.o', keyevents_late,
     aes_late, AES_OUT / 'aes-bindings.o', AES_OUT / 'aes-addresses.o', AES_OUT / 'SoftwareAesProbe.o',
     netstack_late])

sources = [
    ROOT / 'drivers/GopFramebuffer/NativeLegacyDisplay.cpp',
    ROOT / 'drivers/GopFramebuffer/NativeGOPPresenter.cpp',
    ROOT / 'drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp',
    ROOT / 'drivers/SoftwareAES/NativeAES.cpp',
    ROOT / 'drivers/SoftwareAES/OriginalAESABI.h',
    source, keystore_source, aes_probe_source, netstack_source,
    ABI_PATH, AES_ABI_PATH, Path(__file__).resolve(),
]
if native_adreno:
    sources.append(gpu_probe_source)

(OUT / 'build-report.json').write_text(json.dumps(dict(
    source_sha256={str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p): sha(p) for p in sources},
    generated_abi_sha256=sha(OUT / 'OriginalLegacyFramebufferABI.h'),
    kernelcache_sha256=abi['kernelcache_sha256'],
    compiled_object_sha256=sha(obj),
    archive_sha256=sha(archive),
    bindings={n: hex(v) for n, v in bindings.items()},
    virtual_entries=len(slots),
    owned_entries=owned,
    inherited_native_entries=native,
    native_adreno=native_adreno,
    dpu_direct_autodiscovery=True,
    original_bindings='fixed-collection-addresses',
    original_instructions_modified=False,
), indent=2) + '\n')
print(f'PASS Built K70 Legacy display + DPU direct + GPU({native_adreno}) + KeyStore + AES + NetStack archive on V57AP {BUILD}: '
      f'{len(owned)} owned, {len(native)} native, {len(bindings)} bindings')
