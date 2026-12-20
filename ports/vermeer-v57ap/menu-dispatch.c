// SPDX-License-Identifier: BSD-3-Clause
// Host-only application of the actual menu parser to the actual payload bytes.
// Config is on one simulated SimpleFileSystem. No OS load, EFI variables or MMIO.
#include <assert.h>
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#undef NULL
#include "Internal.h"
#undef PcdGetPtr
#define PcdGetPtr(Name) L"\\EFI\\UniXNU\\unixnu.toml"
#include "Config.c"
#include "Boot.c"

static UNIXNU_CONFIG cfg;
static UNIXNU_ENTRY *chosen;
VOID EFIAPI UniXNULog(const CHAR8 *fmt,...){(void)fmt;}
VOID *EFIAPI AllocateZeroPool(UINTN n){return calloc(1,n);}
VOID *EFIAPI AllocateCopyPool(UINTN n,const VOID *x){return memcpy(malloc(n),x,n);}
VOID *EFIAPI ReallocatePool(UINTN old,UINTN n,VOID *x){
    void *v=realloc(x,n);
    assert(v && n>=old);
    if(n>old)memset((char*)v+old,0,n-old);
    return v;
}
UINTN EFIAPI AsciiStrLen(const CHAR8 *x){return strlen(x);}
UINTN EFIAPI AsciiStrSize(const CHAR8 *x){return strlen(x)+1;}
UINTN EFIAPI StrLen(const CHAR16 *x){return StrSize(x)/2-1;}
INTN EFIAPI AsciiStrnCmp(const CHAR8 *a,const CHAR8 *b,UINTN n){return strncmp(a,b,n);}
RETURN_STATUS EFIAPI AsciiStrCpyS(CHAR8 *out,UINTN n,const CHAR8 *s){
    assert(strlen(s)<n);memcpy(out,s,strlen(s)+1);return 0;
}
RETURN_STATUS EFIAPI StrCpyS(CHAR16 *out,UINTN n,const CHAR16 *s){
    assert(StrSize(s)<=2*n);memcpy(out,s,StrSize(s));return 0;
}
UINTN EFIAPI AsciiVSPrint(CHAR8 *out,UINTN n,const CHAR8 *fmt,VA_LIST list){
    (void)list;return snprintf(out,n,"%s",fmt);
}
UINTN EFIAPI AsciiSPrint(CHAR8 *out,UINTN n,const CHAR8 *fmt,...){
    if(!strcmp(fmt,"entry %a")){
        va_list ap;va_start(ap,fmt);
        const char *s=va_arg(ap,const char*);
        int count=snprintf(out,n,"entry %s",s);
        va_end(ap);return (UINTN)count;
    }
    return snprintf(out,n,"%s",fmt);
}
// The trial does not contain kit, GUID, driver or device-tree additions.
// Abort if an unexpected branch asks for one of these services.
RETURN_STATUS EFIAPI AsciiStrToGuid(const CHAR8 *s,GUID *g){(void)s;(void)g;abort();}
CHAR16 *EFIAPI StrStr(const CHAR16 *s,const CHAR16 *sub){(void)s;(void)sub;abort();}
const CHAR8 *UniXNUFirmwareCompatible(UINTN *n){(void)n;abort();}
VOID EFIAPI QuickSort(VOID *b,UINTN n,UINTN size,BASE_SORT_COMPARE compare,VOID *tmp){
    (void)b;(void)n;(void)size;(void)compare;(void)tmp;abort();
}
UINT64 EFIAPI RShiftU64(UINT64 n,UINTN count){assert(count<64);return n>>count;}
INTN EFIAPI StrCmp(const CHAR16 *a,const CHAR16 *b){
    while(*a && *a==*b){a++;b++;}
    return (INTN)*a-(INTN)*b;
}

void K70ReadConfig(EFI_HANDLE volume) {
    assert(TryVolume(&cfg,volume));
    assert(cfg.Volume==volume && !cfg.Error[0] && cfg.EntryCount==3);
    assert(cfg.DefaultIndex==0 && cfg.Timeout==4 && !cfg.RotateSeconds);
    assert(!cfg.DriverCount && !cfg.PatchCount && !cfg.KextCount && !cfg.SliceCount);
    assert(!cfg.KextConfigError && !cfg.KitsLoaded && !cfg.KitsSkipped && !cfg.AcpiCount);
    chosen=&cfg.Entries[cfg.DefaultIndex];
    assert(chosen->Volume==volume && chosen->Type==UniXNUEntryXnu);
    assert(!chosen->KextCount && !chosen->KextConfigError && !chosen->VariableCount);
    assert(!chosen->Dtb && !chosen->Initrd && !chosen->PatchCount && !chosen->Confirm);
    assert(chosen->Args && chosen->Path && chosen->Title);
    assert(!strcmp(chosen->Id,"xnu"));
    assert(!UniXNUStriCmp(chosen->Title,L"K70 RAM Console Test"));
    assert(!UniXNUStriCmp(chosen->Path,L"\\EFI\\UniXNU\\Payloads\\kernel.macho"));
    assert(cfg.Entries[1].Action==UniXNUActionReset && cfg.Entries[2].Action==UniXNUActionShutdown);
    puts("PASS TryVolume and ApplyRoot: FAT config, 4 s, default xnu, resolved path, no injected kexts");
}
EFI_STATUS K70Dispatch(VOID) {
    assert(chosen!=NULL);
    return RunXnu(&cfg,chosen,NULL,0,NULL,0);
}
