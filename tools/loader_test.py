"""Exercise actual DarwinBoot C, backed by an in-process host EFI test fixture."""
import json,os,re,sys,subprocess,tempfile
from pathlib import Path
from vermeer_payload import BASE,VOLUME,readback,MACHO,REPORT,require,load,sha,save,PORT,atomic
from handoff import CODE
from vermeer_map import FW, TREE
from diagnostic_kernel import STAGE
def exercise(base,stage,volume,report,arguments='-v'):
    edk=FW/'Mu_Basecore/MdePkg/Include'
    exe=base/'host-darwinboot'
    source=PORT/'host-darwinboot.c'
    if arguments!='-v':
        code=source.read_text()
        require(code.count('"-v"')==3 and re.fullmatch(r'[A-Za-z0-9_= .-]{1,1000}',arguments),'boot-args test boundary')
        source=base/'host-exact-args.c'
        atomic(source,code.replace('"-v"',json.dumps(arguments)).encode())
    headers=stage/'.cache/xnu-work/pexpert'
    abi=PORT/'host-boot-abi.h'
    sparse=stage/'drivers/RamBlock'
    obj=base/'host-ramdisk.o'
    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror','-I',sparse,'-c',
                    PORT/'host-ramdisk.cpp','-o',obj],check=True)
    sdk=subprocess.check_output(['xcrun','--sdk','iphoneos','--show-sdk-path'],text=True).strip()
    flags=['-std=c11','-Wall','-Wextra','-Werror','-DMDEPKG_NDEBUG','-fshort-wchar',
           '-I',edk,'-I',edk/'AArch64','-I',headers,'-I',CODE]
    subprocess.run(['clang',*flags,'-target','arm64e-apple-ios27.0','-isysroot',sdk,'-fsyntax-only','-x','c',abi],check=True)
    command=['clang','-O2',*flags,'-I',PORT,'-I',TREE/'package/UniXNUPkg/Include',source,obj,'-o',exe]
    subprocess.run(command,check=True)
    data=readback(volume)
    require(report['fat_sha256']==sha(volume),'FAT changed')
    with tempfile.TemporaryDirectory(dir=base) as temp:
        for tag in ['', '.adt','.trustcache','.vroot']:
            atomic(Path(temp)/('kernel.macho'+tag),data[MACHO+tag])
        log=subprocess.check_output([exe],cwd=temp,timeout=40,text=True)
    match=re.search('HANDOFF ([0-9 ]+)',log)
    require('PASS boot_args 18 fields' in log,'PExpert interpretation not checked')
    require('PASS DarwinBoot and RamBlock sparse input limit' in log,'missing sparse input boundary')
    require(match and list(map(int,match[1].split()))==[report['segments'],report['bootstrap_bytes'],report['window_bytes'],18432000,2],'handoff mismatch')
    print(log,end='')
    return dict(host_result=log.strip().splitlines(),actual_c_loader=True,
        driver_sha256=sha(CODE/'DarwinBoot.c'),test_sha256=sha(source),fat_sha256=sha(volume),
        abi_test_sha256=sha(abi),loader_abi_sha256=sha(CODE/'BootArgs.h'),
        packed_ramdisk_limit=256<<20,packed_loader_header=sha(CODE/'PackedRamdisk.h'),
        packed_driver_header=sha(sparse/'SparseDisk.h'),packed_test_sha256=sha(PORT/'host-ramdisk.cpp'),
        xnu_abi_sha256=sha(headers/'pexpert/arm64/boot.h'),abi_fields=18,abi_compile_targets=['macOS','arm64e-apple-ios27.0'],
        simulated_efi=True,guest_instructions_executed=False,hardware_verified=False,negative_inputs=11)
def main():
    os.umask(0o077)
    save(REPORT/'vermeer-loader.json',exercise(BASE,STAGE,VOLUME,load(REPORT/'vermeer-payload.json')))
if __name__=='__main__':main()
