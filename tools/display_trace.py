"""Offline-only instrumented UEFI. Reuses the tested map, DTB and T45 payload unchanged."""
import difflib
import os
import shutil
import struct
import subprocess
import sys
from types import SimpleNamespace
import tempfile

from diagnostic_kernel import replace_once
from handoff import CODE
from menu_dispatch import LIB, PKG as MENU_PKG
from migration_guard import LONG_FAT, LONG_IMAGE, LONG
from vermeer_map import (ROOT, LAB, PORT, REPORT, TREE, FW, FD, FDT, MEM, DSC, DXE, UPSTREAM,
                         atomic, save, load, require, digest, sha, toml)
from vermeer_firmware import BOARD, clang_bin
from vermeer_menu import bootimg, inspect_fd, verify_image
from ram_trial import wrapper, readback, CONFIG, CONFIG_DATA

BASE=LAB/'loader-display'
EFI=BASE/'firmware'
SHADOW=BASE/'tree'
OUT=BASE/'offline'
MODFD=EFI/FD.relative_to(FW)
PROGRESS=PORT/'K70Progress.h'
UI=SHADOW/'package/UniXNUPkg/Library/UniXNULib'
DRIVER=SHADOW/'drivers/DarwinBoot/DarwinBootPkg/Driver'
LABELS=['menu and loader protocol','extension staging and loader invocation','loader request and exception level',
        'open volume, read and parse kernel','Apple device tree','trust cache and signed root headers',
        'graphics mode','memory allocation, copies and initial memory map','before final memory map and ExitBootServices']
OFFLINE=OUT/'vermeer-display-validation.img'
RESULT=REPORT/'migration-display-build.json'


def ui_patch(src):
    src=replace_once(src,'#include <Protocol/UniXNULoader.h>','#include <Protocol/UniXNULoader.h>\n#include "K70Progress.h"')
    lo=src.index('  Status = gBS->LocateProtocol (&gUniXNULoaderProtocolGuid')
    hi=src.index('  ZeroMem (&Request, sizeof (Request));',lo)
    s=src[lo:hi]
    require(s.count('return EFI_UNSUPPORTED;')==3 and s.count('return Status;')==1,'menu branches')
    s=s.replace('return EFI_UNSUPPORTED;','K70Mark (CheckStage, EFI_UNSUPPORTED);\n    return EFI_UNSUPPORTED;')
    s=s.replace('return Status;','K70Mark (CheckStage, Status);\n    return Status;')
    s=replace_once(s,'  Status = UniXNUStageKexts','  CheckStage = 2;\n  K70Mark (CheckStage, EFI_SUCCESS);\n  Status = UniXNUStageKexts')
    return src[:lo]+'  UINTN CheckStage = 1;\n  K70Mark (CheckStage, EFI_SUCCESS);\n'+s+src[hi:]


def loader_patch(src):
    src=replace_once(src,'#include "WindowSize.h"','#include "WindowSize.h"\n#include "K70Progress.h"')
    start=src.index('  (VOID)This;\n  if ((Request == NULL)')
    end=src.index('  Status = ReadFile (Root, Request->KernelPath',start)
    s=src[start:end]
    require(s.count('return Status;')==2 and s.count('return EFI_')==4,'unexpected early return')
    for name in ['EFI_INVALID_PARAMETER','EFI_UNSUPPORTED','EFI_BAD_BUFFER_SIZE','Status']:
        s=s.replace('return '+name+';',f'K70Mark (CheckStage, {name}); return {name};')
    src=src[:start]+'  UINTN CheckStage = 3;\n  K70Mark (CheckStage, EFI_SUCCESS);\n'+s+src[end:]
    for code,label in [
        (4,'  Status = gBS->HandleProtocol (Request->Volume'),
        (5,'  Length = StrSize (Request->KernelPath);'),
        (6,'  StrCatS (TreePath, Length / sizeof (CHAR16) + 11, L".trustcache");'),
        (7,'  Status = ReadBootVideo (Video);'),
        (8,'  Status = AllocateWindow (&Kernel, WindowSize, &Address);'),
        (9,'  for (Attempt = 0; Attempt < 3; Attempt++) {\n    MapSize = Capacity;')]:
        src=replace_once(src,label,f'  CheckStage = {code};\n  K70Mark (CheckStage, EFI_SUCCESS);\n'+label)
    src=replace_once(src,'Fail:\n  if (Root != NULL)','Fail:\n  K70Mark (CheckStage, Status);\n  if (Root != NULL)')
    # No new calls after a successful ExitBootServices, including retry paths.
    after=src.split('  Status = gBS->ExitBootServices (mImage, Key);',1)[1].split('Fail:\n',1)[0]
    require('K70Mark' not in after and 'DarwinEnter (' in after,'handoff changed')
    return src


def sync_sources():
    for src,dest in [(FW,EFI),(MENU_PKG,SHADOW/'package/UniXNUPkg'),(CODE.parent.parent,SHADOW/'drivers/DarwinBoot')]:
        require(not dest.is_symlink() and dest.resolve().is_relative_to(BASE.resolve()),'bad shadow destination')
        dest.mkdir(parents=True,exist_ok=True)
        subprocess.run(['/usr/bin/rsync','-a','--exclude=.git','--exclude=__pycache__','--exclude=/Build',
                        str(src.resolve())+'/',str(dest)+'/'],check=True)


def stage():
    require(not BASE.is_symlink() and BASE.resolve().parent==LAB.resolve(),'unsafe lab output')
    require(sha(FD)==load(REPORT/'vermeer-firmware.json')['fd_sha256'] and
            all(sha(EFI/name)==sha(FW/name) for name in (MEM,DSC,DXE)),'firmware source mismatch')
    diff=''
    for orig,dest,name,patcher in [(LIB,UI,'Boot.c',ui_patch),(CODE,DRIVER,'DarwinBoot.c',loader_patch)]:
        require(not dest.is_symlink() and dest.resolve().is_relative_to(SHADOW.resolve()),'unsafe source path')
        before=(orig/name).read_text()
        after=patcher(before)
        require((dest/name).read_text() in (before,after),'unexpected staged changes')
        atomic(dest/'K70Progress.h',PROGRESS.read_bytes())
        atomic(dest/name,after.encode())
        diff+=''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),'a/'+name,'b/'+name))
    atomic(BASE/'visible-stages.patch',diff.encode())
    print('PASS isolated source trees, two diagnostic changes',sha(PROGRESS),flush=True)


def build():
    spec=toml(BOARD/'board.toml')['firmware']
    defs=load(REPORT/'vermeer-firmware.json')['defines']
    require(defs['MEMORY_PROTECTION']=='TRUE' and defs['ENABLE_SECUREBOOT']=='1','firmware options')
    conf=BASE/'conf'
    conf.mkdir(exist_ok=True)
    edk=EFI/'Mu_Basecore'
    tools=edk/'BaseTools'
    for name in ('target','tools_def','build_rule'):
        shutil.copyfile(tools/'Conf'/(name+'.template'),conf/(name+'.txt'))
    packages=':'.join(item.format(uefi=EFI,edk2=edk,tree=SHADOW) for item in spec['packages'])
    epoch=subprocess.check_output(['git','-C',UPSTREAM,'log','-1','--format=%ct'],text=True).strip()
    env=dict(os.environ,WORKSPACE=str(EFI),EDK_TOOLS_PATH=str(tools),CONF_PATH=str(conf),PACKAGES_PATH=packages,
        PYTHON_COMMAND='python3',CLANG_BIN=clang_bin(LAB/'toolchain'),SOURCE_DATE_EPOCH=epoch,
        # Prefer the actual compiled tools. The generic shell wrapper assumes
        # Bash 4 negative array subscripts, whereas this Mac ships Bash 3.
        PATH=os.pathsep.join([str(tools/'Source/C/bin'),str(tools/'BinWrappers/PosixLike'),os.environ['PATH']]))
    args=['build','-p',spec['dsc'],'-a','AARCH64','-b','DEBUG','-t','CLANGPDB','-n','6']
    for k,v in defs.items():args.extend(['-D',k+'='+v])
    subprocess.run(args,cwd=EFI,env=env,check=True)
    require(MODFD.stat().st_size==FD.stat().st_size and sha(MODFD)!=sha(FD),'unexpected firmware output')
    print('PASS staged UEFI',sha(MODFD))


def text_section(b):
    p=struct.unpack_from('<I',b,60)[0]
    count=struct.unpack_from('<H',b,p+6)[0]
    base=p+24+struct.unpack_from('<H',b,p+20)[0]
    for i in range(count):
        name,size,_,capacity,at=struct.unpack_from('<8s4I',b,base+40*i)
        if name.rstrip(b'\0')==b'.text':
            require(0<size<=capacity and at+capacity<=len(b) and capacity%4==0,'invalid code section')
            return b[at:at+capacity]
    raise ValueError('missing EFI code')


def module_check():
    first,table=inspect_fd(FD.read_bytes())
    current,new_table=inspect_fd(MODFD.read_bytes())
    require(first.keys()==current.keys() and table==new_table,'changed firmware layout')
    changed={}
    for k in first:
        name=FD.parent.parent.relative_to(FW)/'AARCH64'/(k+'.efi')
        orig=(FW/name).read_bytes()
        new=(EFI/name).read_bytes()
        require(digest(orig)==first[k]['sha256'] and digest(new)==current[k]['sha256'],'missing embedded PE32 image')
        a,b=map(text_section,(orig,new))
        if k in ('DarwinBoot','UniXNU'):
            require(len(b)>len(a),'marker code missing from '+k)
            changed[k]='progress display code'
        elif k=='Fat':
            # The longer shadow checkout moves .rdata strings by 16 bytes.
            require(len(a)==len(b),'unexpected FAT driver text size')
            diff=[(x[0],y[0]) for x,y in zip(struct.iter_unpack('<I',a),struct.iter_unpack('<I',b)) if x!=y]
            require(len(diff)==18 and all((x&0xffc00000)==0x91000000 and y-x==0x4000 and
                    x&31==(x>>5)&31 for x,y in diff),'different FAT code outside ADD +16')
            require(str(EFI/'Mu_Basecore/MdePkg/Library/BaseLib/SafeString.c').encode() in new,'unexpected FAT build path')
            changed[k]='18 ADD immediates +16, same instruction count'
        else:
            require(a==b,'different executable code for '+k)
            changed[k]='identical .text'
    return {'modules':current,'memory_map':table,'code_comparison':changed}


def clean_build_comparison():
    # Compare the two independent builds before LZMA compression. Only permit
    # differences in the LLD-generated CodeView ID at the same PcdDxe offset.
    prev=BASE/'first-build/vermeerPkg/DEBUG_CLANGPDB'
    cur=MODFD.parent.parent
    names=lambda d:{x.name for x in (d/'AARCH64').glob('*.efi')}
    require(names(prev)==names(cur) and len(names(cur))==56,'incomplete second build')
    for name in sorted(names(cur)):
        a,b=[(d/'AARCH64'/name).read_bytes() for d in (prev,cur)]
        if name=='PcdDxe.efi':
            require(text_section(a)==text_section(b),'PcdDxe text changed')
            require(a.count(b'LLD PDB.')==b.count(b'LLD PDB.')==1,'unrecognized CodeView record')
            p=a.index(b'LLD PDB.')-8
            require(a[p-4:p]==b'RSDS' and a[:p]==b[:p] and a[p+8:]==b[p+8:],'additional PcdDxe drift')
            record=a[p-4:p+16]
        else:
            require(a==b,'non-reproducible module '+name)
    a,b=[(d/'FV/FVMAIN.Fv').read_bytes() for d in (prev,cur)]
    require(a.count(record)==1,'CodeView record not embedded')
    p=a.index(record)+4
    require(a[:p]==b[:p] and a[p+8:]==b[p+8:],'unexplained decompressed firmware drift')
    return dict(efi_images=56,byte_identical_images=55,all_executable_sections_identical=True,
                differing_debug_id_bytes=sum(x!=y for x,y in zip(a[p:p+8],b[p:p+8])),
                differing_field='PcdDxe RSDS CodeView ID',first_fd_sha256=sha(prev/'FV'/FD.name),
                second_fd_sha256=sha(MODFD))


def pack(recheck):
    from pathlib import Path
    from menu_dispatch import verify as simulate
    require(not OUT.is_symlink() and OUT.resolve().parent==BASE.resolve(),'unsafe output location')
    OUT.mkdir(exist_ok=True)
    require((DRIVER/'DarwinBoot.c').read_text()==loader_patch((CODE/'DarwinBoot.c').read_text())
            and (UI/'Boot.c').read_text()==ui_patch((LIB/'Boot.c').read_text()),'diagnostic code changed')
    require(sha(LONG_FAT)==load(LONG.evidence)['fat_sha256'] and readback(LONG_FAT)[CONFIG]==CONFIG_DATA
            and sha(LONG_IMAGE)==load(REPORT/'migration-45-boot.json')['sha256'],'input changed')
    original=load(REPORT/'vermeer-menu.json')
    require(sha(FD)==original['fd_sha256'] and sha(FDT)==original['dtb_sha256'] and sha(EFI/MEM)==sha(FW/MEM),
           'baseline firmware changed')
    proof=module_check()
    proof['clean_rebuild']=clean_build_comparison()
    host=simulate(True)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        tmp=Path(tmp)
        ctx=SimpleNamespace(board={'firmware':{'config':'vermeer'}},tree=TREE,work=tmp)
        menu=tmp/'empty/menu.img'
        bootimg.build(ctx,EFI,MODFD,FDT,output=menu)
        verify_image(menu.read_bytes(),MODFD.read_bytes(),FDT.read_bytes())
        first=OFFLINE if recheck else tmp/'a/image.img'
        second=tmp/'b/image.img'
        for result in ([second] if recheck else [first,second]):
            bootimg.build(ctx,EFI,MODFD,FDT,ramdisk=LONG_FAT,output=result)
        require(sha(first)==sha(second) and sha(first)!=sha(LONG_IMAGE),'different repack or stale image')
        wrapper(first.read_bytes(),LONG_FAT.read_bytes(),menu.read_bytes())
        report=dict(file=str(OFFLINE.relative_to(ROOT)),bytes=first.stat().st_size,sha256=sha(first),
                ramdisk_sha256=sha(LONG_FAT),fd_sha256=sha(MODFD),base_fd_sha256=sha(FD),
                second_pack_equal=True,dtb_sha256=sha(FDT),stages=LABELS,progress_ms=650,
                error_ms=9000,before_final_map_ms=5000,patch_sha256=sha(BASE/'visible-stages.patch'),
                host_test=host,firmware_check=proof,allow_flash=False,device_transfer=False,
                host_only=True,hardware_verified=False,controller_enabled=False)
        if recheck:
            require(load(RESULT)==report,'different diagnostic evidence')
        else:
            first.chmod(0o400)
            first.replace(OFFLINE)
            save(RESULT,report)
        print('PASS offline display package, seven embedded modules, original FAT, no transfer',report['sha256'])


if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1:]==['sync']:
        sync_sources()
    elif sys.argv[1:]==['build']:
        stage()
        build()
    elif sys.argv[1:] in (['pack'],['verify']):
        pack(sys.argv[1]=='verify')
    else:
        raise SystemExit('usage: display_trace.py sync|build|pack|verify')
