"""Build the device-only K70 DWC3 archive for isolated, timed D6 kernels.
This script never touches USB. Retain the loader's running PHY and K70's UCSI owner.
"""
import hashlib,json,os,re,runpy,subprocess,sys
from pathlib import Path
root=Path(os.environ.get('K70_REPO_ROOT',Path(__file__).resolve().parents[3])).resolve()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def stage_device(cpp,board):
    """Use only the upstream DWC3 register adapter, IRQ provider and context allocator."""
    s=cpp.read_text()
    def splice(start,end,replacement):
        nonlocal s
        i=s.index(start)
        j=s.index(end,i)
        s=s[:i]+replacement+s[j:]
    splice('#include "QcomEusb2Phy.h"','#include "AppsSmmuLock.h"','#include "K70UsbPolicy.h"\n')
    s=s.replace('extern "C" {','extern "C" {\nextern unsigned long gPhysBase, gPhysSize;',1)
    splice("bool waitBits(","void vbusOverride(","")
    s=s.replace("Region gGcc, gScratch, gPhy, gTcsrMap;","Region gScratch;")
    splice("// PS5169 retimer","Region gSmmu;","")
    splice("// Apple's controller driver","IOBufferMemoryDescriptor *gSmmuTable;","")
    def once(old,new):
        nonlocal s
        if s.count(old)!=1:raise ValueError('unexpected DWC3 source: '+old)
        s=s.replace(old,new,1)
    once('bool smmuIdentity() {','''bool smmuIdentity(bool inspect=false) {
    // These counters are reserved to device mode. No register addresses or
    // payload data are ever exposed through the trial's numeric record.
    for (unsigned i=22;i<=27;++i) native_usb_stats[i]=0;
    native_usb_stats[22]=1;''')
    once('    AppsSmmuLock guard;','    native_usb_stats[22]=2;\n    AppsSmmuLock guard;')
    once('    if (!guard.ready()) return false;', '''    if (!guard.ready()) return false;
    native_usb_stats[22]=3;''')
    once('    uint64_t used[2] = {};','    native_usb_stats[22]=4;\n    uint64_t used[2] = {};')
    once('    if (slot == 0xffffffffu) return false;', '''    native_usb_stats[22]=5;
    if (slot == 0xffffffffu) return false;
    native_usb_stats[22]=6;''')
    s=s.replace('    if (bank == 0xffffffffu) return false;',"""
    if (bank == 0xffffffffu) return false;
    const unsigned bankBase=(pages+bank)*1024;
    const unsigned priorFsr=gSmmu.va[bankBase+kCbFsr/4];
    native_usb_stats[22]=7;
    native_usb_stats[23]=priorFsr;
    native_usb_stats[25]=gSmmu.va[bankBase+kCbTlbStatus/4]&1u;
    native_usb_stats[26]=slot|(bank<<16);
    if (inspect) printf("[k70-d6] sid_free=1 slot=%u bank=%u fsr=0x%x busy=%u\\n",slot,bank,priorFsr,
                        native_usb_stats[25]);
    if (!K70Usb::contextReady(priorFsr,native_usb_stats[25])) return false;
    native_usb_stats[22]=8;""")
    splice("4096, 4096);\n    if (!gSmmuTable", "volatile uint32_t *cb = gSmmu.va", """
        K70Usb::tableBytes, K70Usb::page);
    if (!gSmmuTable) return false;
    if (gSmmuTable->prepare()!=kIOReturnSuccess) { OSSafeReleaseNULL(gSmmuTable);return false; }
    native_usb_stats[22]=9;
    auto *table=static_cast<uint64_t *>(gSmmuTable->getBytesNoCopy());
    IOByteCount length=0;
    const uint64_t tablePa=gSmmuTable->getPhysicalSegment(0,&length,kIOMemoryMapperNone);
    const bool validTables=length>=K70Usb::tableBytes && K70Usb::makeTables(table,tablePa,gPhysBase,gPhysSize);
    if (inspect || !validTables) {
        if (inspect) printf("[k70-d6] table_segment=%llu aligned=%u in_window=%u pages_ok=%u sid_writes=0\\n",
               (unsigned long long)length,!(tablePa&4095),tablePa>=gPhysBase && tablePa<gPhysBase+gPhysSize,validTables);
        gSmmuTable->complete();
        OSSafeReleaseNULL(gSmmuTable);
        if (validTables) native_usb_stats[22]=10;
        return validTables;
    }
    native_usb_stats[22]=11;
    for (uintptr_t i=0;i<K70Usb::tableBytes;i+=64) {
        const uintptr_t addr=reinterpret_cast<uintptr_t>(table)+i;
        __asm__ volatile("dc cvac, %0" :: "r"(addr) : "memory");
    }
    barrier();
    """)
    s=s.replace('if (groups > 128) groups = 128;', 'if (groups > 128) return false;')
    once('    cb[kCbFsr / 4] = cb[kCbFsr / 4];','''    native_usb_stats[22]=12;
    const uint32_t activeFsr=cb[kCbFsr/4], tlbBusy=cb[kCbTlbStatus/4]&1u;
    native_usb_stats[24]=activeFsr;
    native_usb_stats[25]=tlbBusy;
    if (!K70Usb::contextReady(activeFsr,tlbBusy)) return false;
    native_usb_stats[22]=13;''')
    once('    const bool ok = (cb[kCbSctlr / 4] & 1u) && (gSmmu.va[(0xc00 + 4 * slot) / 4] & 255) == bank &&',
         '''    native_usb_stats[22]=14;
    native_usb_stats[27]=(cb[kCbSctlr/4]&1u) |
        (((gSmmu.va[(0xc00+4*slot)/4]&255u)==bank)?2u:0u) |
        ((gSmmu.va[(0x800+4*slot)/4]==(0x80000000u|kSid))?4u:0u);
    const bool ok = native_usb_stats[27]==7 && K70Usb::contextReady(cb[kCbFsr/4], cb[kCbTlbStatus/4]) &&
                    (cb[kCbSctlr / 4] & 1u) && (gSmmu.va[(0xc00 + 4 * slot) / 4] & 255) == bank &&''')
    once('    if (!ok) IOLog("qcom-dwc3: SMMU context readback', '    if (ok) native_usb_stats[22]=15;\n    if (!ok) IOLog("qcom-dwc3: SMMU context readback')
    once('    IOReturn cable(bool connected)', '''    bool k70PMReady() const { return __atomic_load_n(&initialized,__ATOMIC_ACQUIRE); }
    IOReturn cable(bool connected)''')
    s=s[:s.index('#if !defined(FUXI_USB_DEVICE_ONLY)\n// Host mode:')]+board.read_text()
    if any(t in s for t in ('qcom_ucsi_', 'powerRails(', 'retimerInit(', 'usb-host', 'kRoleHost', 'qcom_dwc3_diag(')):
        raise ValueError('unexpected reference-board path')
    cpp.write_text(s)

def build(tree,out):
    os.umask(0o077)
    out.mkdir(parents=True,exist_ok=False)
    path='/soc/qcom,spmi@c42d000/qcom,pm8550b@7/qcom,eusb2-repeater@fd00'
    dtbs=[root/'private'/n/'live.dtb' for n in ['android','android-latest']]
    expected=[15,81,3,84,7,83,7,87]
    for dt in dtbs:
        words=subprocess.check_output(['fdtget','-t','x',dt,path,'qcom,param-override-seq']).decode().split()
        if [int(z,16) for z in words]!=expected:raise ValueError('repeater board mismatch')
        controller='/soc/ssusb@a600000/dwc3@a600000'
        for prop,want in [('reg',[0xa600000,0xd93c]),('interrupts',[0,133,4]),('iommus',[0x3e,0x40,0])]:
            values=subprocess.check_output(['fdtget','-t','x',dt,controller,prop]).decode().split()
            if [int(v,16) for v in values]!=want:raise ValueError('DWC3 mismatch: '+prop)
    ref=root/'src/vermeer-macos-reference/drivers/QcomDwc3'
    builder=root/'src/UniXNU-fuxi/scripts/build-fuxi-usb-27.py'
    os.environ['UNIXNU_TREE']=str(tree)
    api=runpy.run_path(str(builder))
    abi=json.loads(api['XDCI_ABI_PATH'].read_bytes())
    if abi['kernelcache_sha256']!='349c4692a6a85df0d396681f28d2d48dc04b95c6d60df0f94d84501e3d0c57e3':
        raise ValueError('wrong V57AP image')
    api['main'].__globals__['OUT']=out
    headers=out/'headers';headers.mkdir()
    api['emit_xdci_header'](abi,headers/'OriginalUsbXdciABI.h')
    (headers/'OriginalUsbXhciABI.h').write_text('#pragma once\n')
    stage=out/'staged'
    cpp=api['stage_qcom_dwc3'](ref,stage)
    phy=stage/'QcomEusb2Phy.h';text=phy.read_text()
    a=text.index('/* Xiaomi 13 (fuxi) dtbo-');b=text.index('};',a)+2
    tuning=', '.join('{0x%02x, 0x%02x}'%(o,v) for v,o in zip(expected[::2],expected[1::2]))
    text=text[:a]+'/* vermeer PM8550B, verified device profile only */\nstatic const struct {uint8_t offset, value;} kQcomRepeaterTune[] = {'+tuning+'};'+text[b:]
    phy.write_text(text)
    own=root/'ports/vermeer-v57ap-full/package'
    board=own/'K70UsbBoard.inc'
    policy=own/'K70UsbPolicy.h'
    stage_device(cpp,board)
    src=stage/'K70UsbDeviceProbe.cpp'
    src.write_bytes((own/src.name).read_bytes())
    (stage/policy.name).write_bytes(policy.read_bytes())
    print('K70 device only, verified 2 DTBs, existing PHY, PMIC UCSI unchanged')
    rec=json.loads((api['OBJ']/'iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
    pkg=root/'src/UniXNU-fuxi/package'
    # The retained fileset fixes the end of executable storage. Optimize only
    # this board adapter for size and keep all prelink range checks intact.
    inc=['-Oz','-DFUXI_USB_DEVICE_ONLY=1','-I',headers,'-I',stage,'-I',ref,'-I',pkg]
    config=os.environ.get('K70_D6_PROFILE','standardBringup')
    if config=='standardBringup':
        inc.append('-DK70_D6_SYSTEM_CONFIGURATOR=1')
    elif config!='standardMuxOnly':
        raise ValueError('unexpected USB configuration')
    cable=os.environ.get('K70_D6_CABLE','controller')
    if cable=='pmic':
        inc.append('-DK70_D6_PMIC_FIRST=1')
    elif cable!='controller':
        raise ValueError('unexpected USB cable timing')
    samples=os.environ.get('K70_D6_SAMPLES','1')
    if samples=='2' and os.environ.get('K70_D6_SECONDS')=='360':
        inc.append('-DK70_D6_SECOND_SAMPLE=1')
    elif samples!='1':
        raise ValueError('delayed USB observation unavailable at this duration')
    objects=[]
    for source in (cpp,src):
        obj=out/(source.stem+'.o')
        api['compile_from_record'](rec,source,obj,extra=inc)
        objects.append(obj)
    sdk=Path(subprocess.check_output(['xcrun','--sdk','iphoneos','--show-sdk-path'],text=True).strip())
    bindings,slots,bound=api['bind_xdci_abi'](objects[0],abi,sdk)
    late=out/'QcomDwc3.late.o'
    subprocess.run([api['llvm_bin']()/'llvm-objcopy','--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_QcomDwc3.cpp',objects[0],late],check=True)
    archive=out/'libK70UsbDevice.a'
    subprocess.run(['xcrun','ar','rcs',archive,late,*bound,objects[1]],check=True)
    log=dict(host_only=True,hardware_tested=False,device_only=True,exclusive_ownership=True,sha256=sha(archive),
        slots=len(slots),bindings=len(bindings),kernelcache=abi['kernelcache_sha256'],configuration=config,cable_timing=cable,start_after_samples=int(samples),
        sources={str(q.relative_to(root)):sha(q) for q in [*dtbs,ref/'QcomDwc3.cpp',builder,Path(__file__).resolve(),phy,src,cpp,board,policy]})
    (out/'result.json').write_text(json.dumps(log,indent=2))
    print('offline archive',len(slots),'slots',len(bindings),'bindings',sha(archive))
if __name__=='__main__':
    if len(sys.argv)==1:
        tree=Path.cwd().resolve()
        build(tree,tree/'build/k70-usb-device')
    else:
        build(*(Path(x).resolve() for x in sys.argv[1:]))
