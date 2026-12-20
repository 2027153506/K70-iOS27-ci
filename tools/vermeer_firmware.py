"""Stage a K70-only EDK II build. All changes are confined to the local build directory."""
import os, sys, shutil, subprocess, re, difflib
from vermeer_map import (ROOT, SRC, UPSTREAM, LAB, FW, PKG, MEM, DSC, DXE, FD, FV, TREE, PORT,
                         REPORT, CACHE, PANEL, check, sha, save, atomic, require, toml)
from iphone import BOARD, revision
from unixnu.util import clang_bin
PIN='1942071ab62043de5801b6515f94d9e1f22c52dc'
EDK='cfb93724a06ff86ff5ba971413368a7809ee42a5'
EDK2=FW/'Mu_Basecore'
SOURCES={MEM:'9289ec3334bf026daf4626df63c535e7b4218a3663ffe22feef20f3d8058e81b',
         DSC:'73bea693a1f2bc1f3eec7f4680346f7707d8192950c54600a8767c8028ea5e94',
         DXE:'89bfb09e1809dcd0fa7cc64cd9735694ed49207c892f12387c317cc0bb86ff6a'}
def stage():
    require(revision(UPSTREAM)==PIN and revision(UPSTREAM/'Mu_Basecore')==EDK,'firmware pin mismatch')
    require(not FW.is_symlink() and FW.resolve().parent==LAB.resolve(),'bad staging path')
    FW.mkdir(parents=True,exist_ok=True)
    subprocess.run(['/usr/bin/rsync','-a','--exclude=.git','--exclude=__pycache__','--exclude=/Build',
                 '--exclude=/Binaries','--exclude=/AGENTS.md',str(UPSTREAM)+'/',str(FW)+'/'],check=True)
    changes=''
    for rel,expected in SOURCES.items():
        f=FW/rel
        require(sha(f)==expected,'wrong source: '+str(rel))
        original=f.read_text()
        if rel==MEM:
            start=original.index('  // DRAM between')
            end=original.index('  {"IMEM Base"',start)
            revised=original[:start]+'''  // 23113RKC6C, 7.9.0, DTB 2 + DTBO 53（本机实测）. Keep the modem DSM carveout out of RAM.
  {"DRAM gap 0xC7CC0000", 0xC7CC0000, 0x05040000, AddMem, SYS_MEM, SYS_MEM_CAP, Conv, WRITE_BACK_XN},
  {"DRAM gap 0xCCF80000", 0xCCF80000, 0x07D80000, AddMem, SYS_MEM, SYS_MEM_CAP, Conv, WRITE_BACK_XN},
  {"mpss_dsm_region@d4d00000", 0xD4D00000, 0x03300000, HobOnlyNoCacheSetting, MEM_RES, UNCACHEABLE, Reserv, UNCACHED_UNBUFFERED_XN},
  // 本机适配：合计 6 GiB，按 live /memory 在 0x980000000 的实际分段划分（与 local_machine.UEFI_FREE_REGIONS 一致）。
  {"DRAM bank 1 high", 0x8C0000000, 0x0C0000000, AddMem, SYS_MEM, SYS_MEM_CAP, Conv, WRITE_BACK_XN},
  {"DRAM bank 2", 0x980000000, 0x0C0000000, AddMem, SYS_MEM, SYS_MEM_CAP, Conv, WRITE_BACK_XN},
'''+original[end:]
        else:
            revised=''.join(line for line in original.splitlines(keepends=True) if 'VermeerBootMemoryDxe.inf' not in line)
        require(revised!=original,'missing modification')
        changes+=''.join(difflib.unified_diff(original.splitlines(True),revised.splitlines(True),'a/'+str(rel),'b/'+str(rel)))
        atomic(f,revised.encode())
    atomic(LAB/'firmware.patch',changes.encode())
    # Raw board files are available for subsequent bring-up but deliberately not loaded by SimpleFb.
    for p in (CACHE/'RawFiles').iterdir():
        if p.name in (PANEL,'uefiplat.cfg','SecParti.cfg'):
            atomic(FW/'Binaries/vermeer/RawFiles'/p.name,p.read_bytes())
    check()
    for patch in toml(BOARD/'board.toml')['firmware']['patches']:
        for flags in [['--check'],[]]:
            subprocess.run(['git','apply',*flags,FW/patch],check=True,cwd=EDK2)
def build():
    config=toml(BOARD/'board.toml')['firmware']
    fd=toml(FW/'Resources/Configs/vermeer.toml')['uefi_fd']
    defs=dict(FD_BASE=hex(fd['base']),FD_SIZE=hex(fd['size']),FD_BLOCKS=str(fd['size']//0x1000),**config['defines'])
    defs['BUILDID_STRING']='vermeer-7.9-cn'
    conf=LAB/'edk2-conf'
    conf.mkdir(exist_ok=True)
    tools=EDK2/'BaseTools'
    for name in ('target','tools_def','build_rule'):
        shutil.copyfile(tools/'Conf'/(name+'.template'),conf/(name+'.txt'))
    packages=':'.join(item.format(uefi=FW,edk2=EDK2,tree=TREE) for item in config['packages'])
    epoch=subprocess.check_output(['git','-C',UPSTREAM,'log','-1','--format=%ct'],text=True).strip()
    env=dict(os.environ,WORKSPACE=str(FW),EDK_TOOLS_PATH=str(tools),CONF_PATH=str(conf),PACKAGES_PATH=packages,
        PYTHON_COMMAND='python3',CLANG_BIN=clang_bin(LAB/'toolchain'),SOURCE_DATE_EPOCH=epoch,
        PATH=os.pathsep.join([str(tools/'BinWrappers/PosixLike'),str(tools/'Source/C/bin'),os.environ['PATH']]))
    cmd=['build','-p',config['dsc'],'-a','AARCH64','-b','DEBUG','-t','CLANGPDB','-n','6']
    for name,value in defs.items():cmd.extend(['-D',name+'='+value])
    print(' '.join(cmd),flush=True)
    subprocess.run(cmd,cwd=FW,env=env,check=True)
    require(FD.stat().st_size==fd['size'] and sha(FD)!=sha(UPSTREAM/FD.relative_to(FW)),'FD size or stale result')
    import vermeer_map as _vm
    save(REPORT/'vermeer-firmware.json',dict(uefi=PIN,edk=EDK,ota_gate_unmet=_vm.OTA_GATE_UNMET,defines=defs,fd_bytes=FD.stat().st_size,fd_sha256=sha(FD),
         patch=sha(LAB/'firmware.patch'),memory=sha(FW/MEM),target='vermeer 7.9.0 CN',hardware_tested=False,
         preflight='signed vendor_boot/dtbo plus live FDT, stock uefiplat and proc iomem',vendor_storage=False))
    print('PASS firmware',sha(FD))
if __name__=='__main__':
    os.umask(0o077)
    stage()
    build()
