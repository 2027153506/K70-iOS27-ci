"""Replay the observed K70 FAT menu through UniXNU's actual C parser and loader on macOS."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from handoff import CODE
from migration_guard import LONG, LONG_FAT, LONG_IMAGE
from ram_trial import LINE, CONFIG, CONFIG_DATA, MACHO, readback, wrapper, MENU
from vermeer_map import ROOT, REPORT, LAB, PORT, TREE, FW, atomic, require, sha, save, digest, load

PKG=TREE/'package/UniXNUPkg'
LIB=PKG/'Library/UniXNULib'
BASE=LAB/'menu-path'


def source():
    code=(PORT/'host-darwinboot.c').read_text()
    def once(old,new):
        nonlocal code
        require(code.count(old)==1,'host fixture drift: '+old)
        code=code.replace(old,new)
    once('static const char *members[]=', '''extern void K70ReadConfig(EFI_HANDLE);
extern EFI_STATUS K70Dispatch(void);
static unsigned expose;
static const char *members[]=''')
    once('"kernel.macho.vroot"};','"kernel.macho.vroot","unixnu.toml"};')
    once('contents[4];','contents[5];')
    once('lengths[4];','lengths[5];')
    once('(void)id;(void)registration;(void)out;return EFI_NOT_FOUND;',
         '''(void)registration;
    if(expose && id==&gUniXNULoaderProtocolGuid){*out=&mLoader;return EFI_SUCCESS;}
    return EFI_NOT_FOUND;''')
    once('    if(!strcmp(tmp,"kernel.macho.gpuaddon")) return EFI_NOT_FOUND;',r'''
    const char *prefix="\\EFI\\UniXNU\\Payloads\\";
    if(!strcmp(tmp,"\\EFI\\UniXNU\\unixnu.toml")){
        *out=&opened; current=4; return EFI_SUCCESS;
    }
    assert(strncmp(tmp,prefix,strlen(prefix))==0);
    memmove(tmp,tmp+strlen(prefix),strlen(tmp+strlen(prefix))+1);
    if(!strcmp(tmp,"kernel.macho.gpuaddon")) return EFI_NOT_FOUND;''')
    once('    UNIXNU_LOADER_BOOT_REQUEST request={.Volume=&volume,.KernelPath=L"kernel.macho",.BootArgs=L"-v"};','')
    once('return mLoader.Boot(&mLoader,&request);','return K70Dispatch();')
    once('for(unsigned i=0;i<4;i++) {\n        FILE *f=', 'for(unsigned i=0;i<5;i++) {\n        FILE *f=')
    once('for(unsigned i=0;i<4;i++) free(contents[i]);','for(unsigned i=0;i<5;i++) free(contents[i]);')
    once('    exception_level=8;', '''    K70ReadConfig(&volume);
    assert(attempt()==EFI_UNSUPPORTED && !exits);
    puts("PASS missing loader protocol refused before handoff");
    expose=1;
    exception_level=8;''')
    require(code.count('"-v"')==2,'command line checks')
    return code.replace('"-v"',json.dumps(LINE)).encode()


def verify(trace=False):
    BASE.mkdir(exist_ok=True)
    library,driver,includes=LIB,CODE,PKG/'Include'
    if trace:
        from display_trace import UI,DRIVER,PROGRESS,SHADOW
        library,driver,includes=UI,DRIVER,SHADOW/'package/UniXNUPkg/Include'
        require(sha(library/PROGRESS.name)==sha(driver/PROGRESS.name)==sha(PROGRESS),'wrong progress UI')
    ref=load(LONG.evidence)
    require(sha(LONG_IMAGE)==ref['sha256']==load(REPORT/'migration-45-boot.json')['sha256']
            and sha(LONG_FAT)==ref['fat_sha256'],'phone trial mismatch')
    wrapper(LONG_IMAGE.read_bytes(),LONG_FAT.read_bytes(),MENU.read_bytes())
    data=readback(LONG_FAT)
    require(data[CONFIG]==CONFIG_DATA and {k:digest(v) for k,v in data.items()}==ref['members'],'FAT changed')
    require(r'PcdUniXNUConfigPath|L"\\EFI\\UniXNU\\unixnu.toml"' in (PKG/'UniXNUPkg.dec').read_text(),'wrong config path')
    edk=FW/'Mu_Basecore/MdePkg/Include'
    sparse=LONG.stage/'drivers/RamBlock'
    original=['Toml.c','Volume.c','Boot.c','Config.c','Kext.c','Internal.h']
    records={s:sha(LIB/s) for s in original}
    require(all(sha(ROOT/'src/UniXNU/package/UniXNUPkg/Library/UniXNULib'/k)==v for k,v in records.items()),'source mismatch')
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        tmp=Path(folder)
        src=tmp/'harness.c'
        test=source()
        if trace:
            test=test.replace(b'static EFI_STATUS attempt(void) {',
                b'#include "host-display-check.h"\nstatic EFI_STATUS attempt(void) {')
            test=test.replace(b'K70ReadConfig(&volume);',b'K70ReadConfig(&volume); start_trace();')
            test=test.replace(b'assert(successful);free(final_map);',b'assert(successful);finish_trace();free(final_map);')
        atomic(src,test)
        exe=tmp/'menu'
        obj=tmp/'ramdisk.o'
        subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror','-I',sparse,'-c',
                        PORT/'host-ramdisk.cpp','-o',obj],check=True)
        args=['clang','-O2','-std=c11','-Wall','-Wextra','-Werror','-DMDEPKG_NDEBUG','-fshort-wchar',
              '-ffunction-sections','-fdata-sections','-Wl,-dead_strip']
        for path in (edk,edk/'AArch64',LONG.stage/'.cache/xnu-work/pexpert',driver,PORT,includes,library):
            args+=['-I',path]
        if trace:
            args+=['-I/opt/homebrew/opt/libpng/include','-L/opt/homebrew/opt/libpng/lib','-lpng']
        subprocess.run([*args,src,PORT/'menu-dispatch.c',library/'Toml.c',library/'Volume.c',library/'Kext.c',obj,'-o',exe],check=True)
        for name,blob in data.items():
            atomic(tmp/Path(name).name,blob)
        log=subprocess.check_output([exe],cwd=tmp,timeout=35,text=True)
        require('PASS TryVolume and ApplyRoot:' in log and 'PASS missing loader protocol refused' in log
                and 'PASS boot_args 18 fields' in log and
                f"HANDOFF {ref['segments']} {ref['bootstrap_bytes']} {ref['window_bytes']} 18432000 2" in log
                and 'stopped at DarwinEnter, no guest executed' in log,'missing menu-to-loader handoff')
        print(log,end='')
        report=dict(host_only=True,simulated_efi=True,actual_hardware_handoff_verified=False,guest_executed=False,
            image_sha256=sha(LONG_IMAGE),firmware_library=records,fixture_sha256=sha(src),
            dispatch_fixture_sha256=sha(PORT/'menu-dispatch.c'),darwinboot_sha256=sha(CODE/'DarwinBoot.c'),
            config_sha256=digest(data[CONFIG]),config_path='EFI/UniXNU/unixnu.toml',resolved_kernel=MACHO,
            menu_default='xnu',timeout_seconds=4,negative_cases=12,output=log.strip().splitlines())
        if trace:
            require('12 decoded error panels, all nine stages' in log,'incomplete display verification')
            frames={}
            for filename in ['host-read-04.png','host-error-08.png','host-ready-09.png']:
                target=REPORT/'display-test'/filename
                if target.exists():
                    require(sha(target)==sha(tmp/filename),'unexpected drawing change '+filename)
                else:
                    atomic(target,(tmp/filename).read_bytes())
                frames[filename]=sha(target)
            report.update(firmware_library={s:sha(library/s) for s in original},darwinboot_sha256=sha(driver/'DarwinBoot.c'),
                          simulated_frames=frames,progress_sha256=sha(PROGRESS),diagnostic_host_only=True,
                          input_payload_sha256=sha(LONG_FAT))
            del report['image_sha256']
        else:
            dest=REPORT/'migration-menu-dispatch.json'
            if dest.exists():
                require(load(dest)==report,'different dispatch evidence')
            else:
                save(dest,report)
        return report

if __name__=='__main__':
    os.umask(0o077)
    verify()
