"""Test actual K70 key definitions, firmware GOP and DarwinBoot video ABI on the Mac."""
import re,subprocess,sys
from vermeer_map import (FW,DSC,MEM,PKG,LAB,TREE,REPORT,inputs,registers,require,save,sha)
from handoff import CODE
def main():
    live,stock,_,_,vendor=inputs()
    p='/soc/qcom,spmi@c42d000'; pon=p+'/qcom,pmk8550@0/pon_hlos@1300'
    up='/soc/gpio_keys/vol_up'; gpio=p+'/qcom,pm8550@1/pinctrl@8800'
    for k in (p,pon,pon+'/pwrkey',pon+'/resin',up,gpio):
        require(live[k].enabled() and live[k].properties==stock[k].properties,'key node '+k)
    require(live[pon+'/pwrkey'].cells('interrupts')==[0,19,7,3] and
            live[pon+'/resin'].cells('interrupts')==[0,19,6,3] and live[pon].cells('reg')[0]==0x1300,'PON')
    require([live[k].scalar('linux,code') for k in [pon+'/pwrkey',pon+'/resin',up]]==[116,114,115],'key codes')
    require(live[up].cells('gpios')==[live[gpio].scalar('phandle'),6,1] and live[gpio].cells('reg')==[0x8800],'volume up')
    regions=dict(zip(live[p].strings('reg-names'),registers(live[p]),strict=True))
    require(regions['obsrvr'][0]==0xc440000 and regions['core'][0]==0xc400000 and live[p].scalar('qcom,ee')==0,'arbiter')
    keys=FW/PKG/'Drivers/VermeerKeyInputDxe'
    binary=LAB/'keys_host'
    subprocess.run(['clang','-std=c11','-Wall','-Wextra','-Werror','-pthread',keys/'Test/keys_host.c','-o',binary],check=True)
    host=subprocess.check_output([binary],timeout=10,text=True).strip()
    print(host)
    edk=FW/'Mu_Basecore/MdePkg/Include'
    silicon=FW/'Silicon/Silicium/SiliciumPkg'
    fb=silicon/'Drivers/SimpleFbDxe/SimpleFb.c'
    helper=silicon/'Library/MemoryMapHelperLib/MemoryMapHelper.c'
    source=fb.read_text()
    dsc=(FW/DSC).read_text()
    mode={key:int(re.search(r'PcdFrameBuffer'+key+r'\|(\d+)',dsc)[1]) for key in ('Width','Height','ColorDepth')}
    require(list(mode.values())==[1440,3200,32],'unexpected board defaults')
    pre='''#include <Uefi.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryMapHelperLib.h>
#include <Protocol/GraphicsOutput.h>
#include "BootArgs.h"
#include "BootVideo.h"
#define FixedPcdGet32(name) (name)
#define DEBUG(x) ((void)0)
static EFI_GRAPHICS_OUTPUT_PROTOCOL mFrameBuffer;
INTN EFIAPI AsciiStriCmp(CONST CHAR8 *a,CONST CHAR8 *b) {
  while (*a && *a==*b) {a++;b++;}
  return *a-*b;
}
VOID * EFIAPI ZeroMem(VOID *p,UINTN n) {return __builtin_memset(p,0,n);}
'''
    for key,n in mode.items():pre+=f'#define PcdFrameBuffer{key} {n}u\n'
    generated=LAB/'check_gop.c'
    generated.write_text(pre+source[source.index('EFI_STATUS\nGetFrameBufferInfos'):source.index('EFI_STATUS\nAllocateGopMemory')]+
            source[source.index('EFI_STATUS\nSetFrameBufferModeDetails'):source.index('EFI_STATUS\nCreateFrameBufferConfig')]+'''
int main(void) {
    EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE mode={0};
    EFI_GRAPHICS_OUTPUT_MODE_INFORMATION info={0};
    EFI_PHYSICAL_ADDRESS start=0;
    UINT32 w=0,h=0,bits=0;
    UINT64 video[6];
    mFrameBuffer.Mode=&mode;mode.Info=&info;
    if(GetFrameBufferInfos(&start,&w,&h,&bits)!=EFI_SUCCESS || start!=0xb8000000) return 1;
    if(SetFrameBufferModeDetails(start,w,h,bits)!=EFI_SUCCESS) return 2;
    if(DarwinBootVideoFromGop(&mFrameBuffer,video)!=EFI_SUCCESS) return 3;
    if(video[0]!=start || video[1]!=1 || video[2]!=5760 || video[3]!=1440 || video[4]!=3200 || video[5]!=32) return 4;
    if(mode.FrameBufferSize!=18432000) return 5;
    mode.FrameBufferSize--;if(DarwinBootVideoFromGop(&mFrameBuffer,video)==EFI_SUCCESS) return 6;
    mode.FrameBufferSize++;info.PixelsPerScanLine=1439;
    if(DarwinBootVideoFromGop(&mFrameBuffer,video)==EFI_SUCCESS) return 7;
    info.PixelsPerScanLine=1440;info.PixelFormat=PixelRedGreenBlueReserved8BitPerColor;
    if(DarwinBootVideoFromGop(&mFrameBuffer,video)==EFI_SUCCESS) return 8;
    info.PixelFormat=PixelBlueGreenRedReserved8BitPerColor;mode.FrameBufferBase++;
    if(DarwinBootVideoFromGop(&mFrameBuffer,video)==EFI_SUCCESS) return 9;
    return 0;
}
''')
    exe=LAB/'check_gop'
    subprocess.run(['clang','-std=c11','-fshort-wchar','-Wall','-Wextra','-Werror','-I',edk,'-I',edk/'AArch64',
        '-I',silicon/'Include','-I',CODE,generated,helper,FW/MEM,'-o',exe],check=True)
    subprocess.run([exe],check=True)
    save(REPORT/'vermeer-boot-ui.json',dict(key_protocol_host=host,key_bindings=['PON power','PON volume down','PM8550 GPIO6 volume up'],
        verified_active_keys=False,gop_firmware_code_sha256=sha(fb),gop_loader_code_sha256=sha(CODE/'BootVideo.h'),
        source_gop_handoff=True,address='0xb8000000',row_bytes=5760,geometry=mode,boot_args_bytes=1152,
        negative_gop_cases=4,physical_stride_measured=False,ios_display_verified=False))
    print('PASS K70 memory descriptor to SimpleFb GOP to DarwinBoot, 1440 x 3200, pitch 5760, 4 negative cases')
if __name__=='__main__':main()
