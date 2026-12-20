// SPDX-License-Identifier: BSD-3-Clause
// macOS-only test. The production loader operates on inert bytes from a local FAT extraction.
// No guest entry, privileged system registers, EFI variables, device handles or executable mappings.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <setjmp.h>
#include "host-boot-abi.h"
#include "DarwinBoot.c"
static EFI_SYSTEM_TABLE system_table;
static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS=&services;
EFI_SYSTEM_TABLE *gST=&system_table;
EFI_GUID gEfiGraphicsOutputProtocolGuid, gEfiSimpleFileSystemProtocolGuid, gEfiLoadedImageProtocolGuid;
EFI_GUID gUniXNULoaderProtocolGuid, gEfiFileInfoGuid;
static EFI_GRAPHICS_OUTPUT_PROTOCOL display;
static EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE mode;
static EFI_GRAPHICS_OUTPUT_MODE_INFORMATION panel;
static EFI_SIMPLE_FILE_SYSTEM_PROTOCOL fs;
static EFI_FILE_PROTOCOL volume,opened;
static VOID *dram;
static UINTN simulated_size;
static jmp_buf end_jump;
static UINT64 exception_level=4;
static unsigned exits,queries,allocated,successful,wrong_gop;
static unsigned fail_open=99, corrupt=99, current;
static const char *members[]={"kernel.macho","kernel.macho.adt","kernel.macho.trustcache","kernel.macho.vroot"};
static UINT8 *contents[4];
static UINTN lengths[4];
static KERNEL expected;
static void *final_map;
UINT64 EFIAPI DarwinCurrentEl(VOID) {return exception_level;}
UINT32 EFIAPI ReadUnaligned32(CONST VOID *p) {UINT32 n;memcpy(&n,p,4);return n;}
UINT64 EFIAPI ReadUnaligned64(CONST VOID *p) {UINT64 n;memcpy(&n,p,8);return n;}
UINT64 EFIAPI WriteUnaligned64(VOID *p,UINT64 n) {memcpy(p,&n,8);return n;}
VOID *EFIAPI ZeroMem(VOID *p,UINTN n) {return memset(p,0,n);}
VOID *EFIAPI CopyMem(VOID *p,CONST VOID *q,UINTN n) {return memmove(p,q,n);}
INTN EFIAPI CompareMem(CONST VOID *p,CONST VOID *q,UINTN n) {return memcmp(p,q,n);}
VOID *EFIAPI ScanMem8(CONST VOID *p,UINTN n,UINT8 ch) {return memchr(p,ch,n);}
INTN EFIAPI AsciiStrCmp(CONST CHAR8 *p,CONST CHAR8 *q) {return strcmp(p,q);}
UINTN EFIAPI StrSize(CONST CHAR16 *s) {UINTN n=0;while(s[n])++n;return (n+1)*sizeof(*s);}
RETURN_STATUS EFIAPI StrCatS(CHAR16 *dst,UINTN cap,CONST CHAR16 *src) {
    UINTN used=StrSize(dst)/2-1;
    assert(used+StrSize(src)/2<=cap);memcpy(dst+used,src,StrSize(src));return 0;
}
VOID *EFIAPI AllocatePool(UINTN n) {return malloc(n);}
VOID EFIAPI FreePool(VOID *p) {free(p);}
UINTN EFIAPI Print(CONST CHAR16 *fmt,...) {(void)fmt;return 0;}
UINTN EFIAPI UnicodeSPrint(CHAR16 *p,UINTN n,CONST CHAR16 *fmt,...) {(void)fmt;assert(n>=2);*p=0;return 0;}
VOID EFIAPI CpuDeadLoop(VOID) {abort();}
static EFI_STATUS EFIAPI get_protocol(EFI_HANDLE h,EFI_GUID *id,VOID **p) {
    (void)h;
    if(id==&gEfiGraphicsOutputProtocolGuid) {*p=&display;return EFI_SUCCESS;}
    if(id==&gEfiSimpleFileSystemProtocolGuid) {*p=&fs;return EFI_SUCCESS;}
    return EFI_NOT_FOUND;
}
static EFI_STATUS EFIAPI locate(EFI_GUID *id,VOID *registration,VOID **out) {
    (void)id;(void)registration;(void)out;return EFI_NOT_FOUND;
}
static EFI_STATUS EFIAPI open_volume(EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *self,EFI_FILE_PROTOCOL **out) {
    assert(self==&fs);*out=&volume;return EFI_SUCCESS;
}
static EFI_STATUS EFIAPI open_file(EFI_FILE_PROTOCOL *root,EFI_FILE_PROTOCOL **out,CHAR16 *path,UINT64 access,UINT64 attr) {
    assert(root==&volume && access==EFI_FILE_MODE_READ && !attr);
    char tmp[96]={0};
    for (unsigned i=0;path[i];++i) {assert(i<sizeof(tmp)-1 && path[i]<128);tmp[i]=(char)path[i];}
    if(!strcmp(tmp,"kernel.macho.gpuaddon")) return EFI_NOT_FOUND;
    for(unsigned i=0;i<4;i++) if(!strcmp(tmp,members[i])) {
        if(i==fail_open)return EFI_NOT_FOUND;
        *out=&opened;current=i;return EFI_SUCCESS;
    }
    abort();
}
static EFI_STATUS EFIAPI close_file(EFI_FILE_PROTOCOL *self) {(void)self;return EFI_SUCCESS;}
static EFI_STATUS EFIAPI info_file(EFI_FILE_PROTOCOL *self,EFI_GUID *id,UINTN *size,VOID *buf) {
    assert(self==&opened && id==&gEfiFileInfoGuid);
    if (!buf || *size<sizeof(EFI_FILE_INFO)){*size=sizeof(EFI_FILE_INFO);return EFI_BUFFER_TOO_SMALL;}
    EFI_FILE_INFO *info=buf;
    memset(info,0,sizeof(*info));info->FileSize=lengths[current];
    return EFI_SUCCESS;
}
static EFI_STATUS EFIAPI read_file(EFI_FILE_PROTOCOL *self,UINTN *n,VOID *buf) {
    assert(self==&opened && *n==lengths[current]);
    memcpy(buf,contents[current],*n);
    if(current==corrupt) ((UINT8 *)buf)[0]^=0xff;
    return EFI_SUCCESS;
}
static EFI_STATUS EFIAPI get_map(UINTN *n,EFI_MEMORY_DESCRIPTOR *map,UINTN *key,UINTN *stride,UINT32 *ver) {
    *stride=sizeof(*map);*ver=1;*key=++queries;
    if (*n<*stride || !map) {*n=*stride;return EFI_BUFFER_TOO_SMALL;}
    *n=*stride;memset(map,0,*n);map->Type=EfiConventionalMemory;
    map->PhysicalStart=(UINTN)dram;map->NumberOfPages=simulated_size/EFI_PAGE_SIZE;
    final_map=map;
    return EFI_SUCCESS;
}
static EFI_STATUS EFIAPI take_pages(EFI_ALLOCATE_TYPE type,EFI_MEMORY_TYPE purpose,UINTN n,EFI_PHYSICAL_ADDRESS *addr) {
    assert(type==AllocateAddress && purpose==EfiLoaderCode && n*EFI_PAGE_SIZE==SIZE_1GB);
    assert(*addr>=(UINTN)dram && *addr+n*EFI_PAGE_SIZE<=(UINTN)dram+simulated_size);
    ++allocated;return EFI_SUCCESS;
}
static EFI_STATUS EFIAPI drop_pages(EFI_PHYSICAL_ADDRESS addr,UINTN n) {
    (void)addr;(void)n;assert(allocated);--allocated;return EFI_SUCCESS;
}
static EFI_STATUS EFIAPI exit_services(EFI_HANDLE handle,UINTN key) {
    (void)handle;assert(key==queries);
    // Exercise DarwinBoot's retry once, as if another allocation invalidated the map key.
    return (++exits==1)?EFI_INVALID_PARAMETER:EFI_SUCCESS;
}
VOID EFIAPI DarwinEnter(UINT64 args,UINT64 entry,UINT64 start,UINT64 size,UINT64 fb,UINT64 bytes) {
    assert(exits==2 && allocated==1 && !wrong_gop && fail_open==99 && corrupt==99);
    assert(start>=(UINTN)dram && size==SIZE_1GB && start+size<=(UINTN)dram+simulated_size);
    assert(entry==start+expected.Entry-expected.Base && args>=start && args+sizeof(DARWIN_BOOT_ARGS)<start+size);
    DARWIN_BOOT_ARGS *a=(VOID *)(UINTN)args;
    assert(a->Revision==2 && a->Version==2 && a->MemorySize==size && a->MemorySizeActual==size);
    assert(a->PhysicalBase==start && a->VirtualBase==expected.Base && a->TopOfKernelData-start<size);
    assert(a->Video[0]==fb && fb==0xb8000000 && a->Video[2]==5760 && a->Video[3]==1440 && a->Video[4]==3200);
    assert(a->Video[5]==32 && bytes==18432000 && !strcmp(a->CommandLine,"-v"));
    // Consume the actual loader output again through this kernel's PExpert ABI.
    boot_args xnu;
    memcpy(&xnu,a,sizeof(xnu));
    assert(xnu.Revision==kBootArgsRevision2 && xnu.Version==kBootArgsVersion2);
    assert(xnu.virtBase==expected.Base && xnu.physBase==start && xnu.memSize==size && xnu.memSizeActual==size);
    assert(xnu.topOfKernelData==a->TopOfKernelData && (uintptr_t)xnu.deviceTreeP==a->DeviceTree);
    assert(xnu.deviceTreeLength==lengths[1] && !strcmp(xnu.CommandLine,"-v"));
    assert(xnu.Video.v_baseAddr==fb && xnu.Video.v_display==1 && xnu.Video.v_rowBytes==5760);
    assert(xnu.Video.v_width==1440 && xnu.Video.v_height==3200 && xnu.Video.v_depth==32);
    assert(xnu.Video.v_rowBytes*xnu.Video.v_height==bytes);
    puts("PASS boot_args 18 fields, host reads 1440x3200x32 framebuffer and device tree via XNU header");
    for (UINTN i=0;i<expected.Count;i++) {
        SEGMENT s=expected.Segments[i];
        assert(s.FileOffset+s.FileSize<=lengths[0] && s.Address>=expected.Base && s.Address-expected.Base+s.Size<=size);
        assert(!memcmp((VOID *)(UINTN)(start+(s.Address-expected.Base)),contents[0]+s.FileOffset,s.FileSize));
    }
    UINTN tree=start+(a->DeviceTree-a->VirtualBase);
    assert(tree>start && tree+a->DeviceTreeLength<=a->TopOfKernelData && a->DeviceTreeLength==lengths[1]);
    UINTN off=0,rd=MAX_UINTN,tc=MAX_UINTN,addon=MAX_UINTN,policy=MAX_UINTN;
    UINT64 window=0;BOOLEAN packed=FALSE;
    UINT8 *data=(VOID *)tree;
    assert(AdtNode(data,lengths[1],&off,0,3,&rd,&tc,&addon,&policy,&window,&packed));
    assert(off==lengths[1] && !packed && rd==MAX_UINTN && addon==MAX_UINTN && window==size);
    UINTN slots[2]={tc,policy};
    for (unsigned i=0;i<2;i++) {
        assert(slots[i]<=lengths[1]-16);
        UINT64 address=U64(data+slots[i]),len=U64(data+slots[i]+8);
        assert(len==lengths[i+2] && address>=start && address+len<=a->TopOfKernelData);
        assert(!memcmp((VOID *)(UINTN)address,contents[i+2],len));
        memset(data+slots[i],0,16);
    }
    assert(!memcmp(data,contents[1],lengths[1]));
    printf("HANDOFF %llu %llu %llu %llu %u\n",(unsigned long long)expected.Count,
            (unsigned long long)(a->TopOfKernelData-start),(unsigned long long)size,(unsigned long long)bytes,exits);
    successful=1;longjmp(end_jump,1);
}
static EFI_STATUS attempt(void) {
    UNIXNU_LOADER_BOOT_REQUEST request={.Volume=&volume,.KernelPath=L"kernel.macho",.BootArgs=L"-v"};
    panel.PixelFormat=wrong_gop?PixelBitMask:PixelBlueGreenRedReserved8BitPerColor;
    return mLoader.Boot(&mLoader,&request);
}
int check_sparse_disk(const uint8_t *input, uint64_t n, uint64_t *logical);
static void ramdisk_limits(void) {
    // Exercise the actual loader and kernel parsers on the same DBRDISK1 header.
    // Encode a single extent at the two page-aligned sizes straddling their limit.
    UINT8 *src=calloc(1,SIZE_256MB+48);
    assert(src);
    memcpy(src,"DBRDISK1",8);
    UINT32 meta[2]={1,4096};
    memcpy(src+8,meta,sizeof meta);
    for (unsigned i=0; i<2; ++i) {
        UINT64 length=SIZE_256MB-(i?0:4096);
        UINT64 range[4]={16ULL<<30,1,0,length};
        memcpy(src+16,range,sizeof range);
        UINTN expanded=0;
        BOOLEAN packed=FALSE;
        uint64_t logical=0;
        int loader=RamdiskLayout(src,48+length,&expanded,&packed);
        int driver=check_sparse_disk(src,48+length,&logical);
        assert(loader==driver && loader==!i);
        if (loader) assert(packed && expanded==range[0] && logical==range[0]);
    }
    free(src);
    puts("PASS DarwinBoot and RamBlock sparse input limit, below and above 256 MiB");
}
int main(void) {
    ramdisk_limits();
    for(unsigned i=0;i<4;i++) {
        FILE *f=fopen(members[i],"rb");assert(f);
        assert(!fseek(f,0,SEEK_END));long n=ftell(f);assert(n>0 && n<=SIZE_128MB);rewind(f);
        contents[i]=malloc((size_t)n);assert(contents[i]);lengths[i]=(UINTN)n;
        assert(fread(contents[i],1,(size_t)n,f)==(size_t)n);fclose(f);
    }
    assert(ParseKernel(contents[0],lengths[0],&expected)==EFI_SUCCESS);
    services.HandleProtocol=get_protocol;services.LocateProtocol=locate;services.GetMemoryMap=get_map;
    services.AllocatePages=take_pages;services.FreePages=drop_pages;services.ExitBootServices=exit_services;
    fs.OpenVolume=open_volume;volume.Open=open_file;volume.Close=close_file;
    opened.GetInfo=info_file;opened.Read=read_file;opened.Close=close_file;
    display.Mode=&mode;mode.Info=&panel;mode.SizeOfInfo=sizeof(panel);
    mode.FrameBufferBase=0xb8000000;mode.FrameBufferSize=18432000;
    panel.HorizontalResolution=1440;panel.VerticalResolution=3200;panel.PixelsPerScanLine=1440;
    simulated_size=SIZE_1GB+SIZE_2MB;
    assert(!posix_memalign(&dram,SIZE_2MB,simulated_size));
    exception_level=8;assert(attempt()==EFI_UNSUPPORTED);exception_level=4;
    for(unsigned i=0;i<4;i++){
        fail_open=i;assert(EFI_ERROR(attempt()));fail_open=99;
        corrupt=i;assert(EFI_ERROR(attempt()));corrupt=99;
    }
    wrong_gop=1;assert(EFI_ERROR(attempt()));wrong_gop=0;
    simulated_size=SIZE_256MB;assert(attempt()==EFI_OUT_OF_RESOURCES);simulated_size=SIZE_1GB+SIZE_2MB;
    assert(!allocated && !successful && !exits);
    if(!setjmp(end_jump)) {attempt();abort();}
    assert(successful);free(final_map);
    for(unsigned i=0;i<4;i++) free(contents[i]);
    free(dram);
    puts("PASS production Boot(), 11 rejected inputs, stopped at DarwinEnter, no guest executed");
}
