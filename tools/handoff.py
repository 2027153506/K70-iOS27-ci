"""Compile the FD's actual DarwinBoot parsers for host validation, without executing the guest."""
import ast,ctypes,struct,subprocess,sys,os,itertools
from pathlib import Path
from vermeer_map import (ROOT,SRC,FW,LAB,TREE,REPORT,require,descriptors,MEM,alloc,WINDOW,inside,digest,save,sha)
DRIVER=TREE/'drivers/DarwinBoot'
CODE=DRIVER/'DarwinBootPkg/Driver'
TEST=DRIVER/'Test/test-kernel-parser.py'
OUT=LAB/'parser'
WINDOW_SIZE=1<<30
def compile_host():
    OUT.mkdir(parents=True,exist_ok=True)
    code=(CODE/'DarwinBoot.c').read_text()
    fixture=ast.parse(TEST.read_text())
    preamble=next(ast.literal_eval(n.value) for n in fixture.body if isinstance(n,ast.Assign) and n.targets[0].id=='preamble')
    types=code[code.index('typedef struct {'):code.index('STATIC EFI_HANDLE')]
    parser=code[code.index('STATIC\nEFI_STATUS\nParseKernelHeader'):code.index('STATIC\nEFI_STATUS\nGetMap')]
    runend=code[code.index('STATIC\nUINT64\nRunEnd'):code.index('// Large diagnostic text')]
    shims=r"""
#include "WindowSize.h"
typedef char CHAR8;
typedef void VOID;
#define MAX(a,b) ((a)>(b)?(a):(b))
#define MAX_UINTN SIZE_MAX
#define ALIGN_VALUE(a,b) (((a)+(b)-1)&~((UINTN)(b)-1))
#define ScanMem8(b,n,c) memchr((b),(c),(n))
#define AsciiStrCmp strcmp
#define EFI_PAGE_SIZE 4096
#define EFI_PAGES_TO_SIZE(n) ((UINT64)(n)*EFI_PAGE_SIZE)
#define EfiConventionalMemory 7
typedef struct {UINT64 Type,PhysicalStart,NumberOfPages;} EFI_MEMORY_DESCRIPTOR;
"""
    wrappers=r"""
int check_kernel(const UINT8 *p,UINTN n,UINT64 *out) {
  KERNEL k; int rc=ParseKernel(p,n,&k);
  if(!rc) {out[0]=k.Base;out[1]=k.End;out[2]=k.Entry;out[3]=k.Count;}
  return rc;
}
int check_adt(const UINT8 *p,UINTN n,UINT64 *out) {
  UINTN off=0,ram=MAX_UINTN,tc=MAX_UINTN,addon=MAX_UINTN,policy=MAX_UINTN;
  BOOLEAN packed=FALSE; UINT64 window=0;
  if(!AdtNode(p,n,&off,0,3,&ram,&tc,&addon,&policy,&window,&packed)||off!=n ||
     ram!=MAX_UINTN || packed || addon!=MAX_UINTN || tc==MAX_UINTN || policy==MAX_UINTN ||
     U64(p+tc) || U64(p+tc+8) || U64(p+policy) || U64(p+policy+8))return 1;
  out[0]=window;out[1]=tc;out[2]=policy;
  return 0;
}
int check_trust(const UINT8 *p,UINTN n) {return ValidTrustCaches(p,n)?0:1;}
UINT64 map_candidate(EFI_MEMORY_DESCRIPTOR *map,UINTN count,UINT64 kernelBase,UINT64 bytes) {
  for (UINTN i=0;i<count;++i) {
    EFI_MEMORY_DESCRIPTOR d=map[i];
    if (d.Type!=EfiConventionalMemory || !d.NumberOfPages) continue;
    UINT64 end=RunEnd(map,count*sizeof(*map),sizeof(*map),d.PhysicalStart,
                        d.PhysicalStart+EFI_PAGES_TO_SIZE(d.NumberOfPages));
    UINT64 a=ALIGN_VALUE(d.PhysicalStart,SIZE_2MB)+(kernelBase&(SIZE_2MB-1));
    if(a>=d.PhysicalStart && end>=a && end-a>=bytes)return a;
  }
  return 0;
}
"""
    host=OUT/'darwinboot.c'
    host.write_text(preamble+shims+types+parser+runend+wrappers)
    so=OUT/'darwinboot.dylib'
    subprocess.run(['clang','-std=c11','-O2','-Wall','-Wextra','-Werror','-I',CODE,'-dynamiclib',host,'-o',so],check=True)
    lib=ctypes.CDLL(str(so))
    pointer=ctypes.POINTER(ctypes.c_uint64)
    for f in [lib.check_kernel,lib.check_adt]:
        f.argtypes=[ctypes.c_char_p,ctypes.c_size_t,pointer]
    lib.check_trust.argtypes=[ctypes.c_char_p,ctypes.c_size_t]
    lib.map_candidate.argtypes=[pointer,ctypes.c_size_t,ctypes.c_uint64,ctypes.c_uint64]
    lib.map_candidate.restype=ctypes.c_uint64
    return lib
def align(n,k):return (n+k-1)//k*k
def verify(kernel,adt,trust,policy):
    lib=compile_host()
    vec=ctypes.c_uint64*4
    k=vec();a=vec()
    require(lib.check_kernel(kernel,len(kernel),k)==0,'DarwinBoot kernel')
    require(lib.check_adt(adt,len(adt),a)==0 and a[0]==WINDOW_SIZE,'DarwinBoot ADT')
    require(lib.check_trust(trust,len(trust))==0,'DarwinBoot trust modules')
    require(struct.unpack_from('<8sQQQ',policy)==(b'VROOTB01',1,2,len(policy)),'root policy bundle')
    bad=vec()
    for blob in [kernel[:31],kernel[:4096],bytes(32),b'ANDROID!'+kernel[8:128]]:
        require(lib.check_kernel(blob,len(blob),bad)!=0,'accepted bad kernel')
    for blob in [adt[:7],adt[:-1],adt+b'\x00',adt[:a[1]]+b'\x01'+adt[a[1]+1:],
                 adt.replace(b'RootPolicies\0',b'RootPoliciex\0'),adt.replace(b'TrustCache\0',b'TrustCachx\0')]:
        require(lib.check_adt(blob,len(blob),bad)!=0,'invalid ADT accepted')
    for blob in [trust[:20],trust[:-1],bytes(4)+trust[4:],trust[:4]+bytes(4)+trust[8:]]:
        require(lib.check_trust(blob,len(blob))!=0,'invalid trust cache accepted')
    base,end,entry,count=k
    require(base<entry<end and 0<count<=64,'Mach-O range')
    args=align(end-base,16384)
    tree=args+4096
    tc=align(tree+len(adt),4096)
    policies=align(tc+len(trust),16384)
    used=align(policies+len(policy),16384)
    require(used<=WINDOW_SIZE-(2<<20),'bootstrap overflow')
    ranges=list(alloc(descriptors(FW/MEM)).values())
    def candidate(regions,size):
        values=[field for r,n in regions for field in (7,r,n//4096)]
        return lib.map_candidate((ctypes.c_uint64*len(values))(*values),len(regions),base,size)
    positions=set();simulations=0
    for mapping in itertools.permutations(ranges):
        loc=candidate(mapping,WINDOW_SIZE)
        require(loc and inside((loc,WINDOW_SIZE),WINDOW),'modeled loader allocation outside ADT')
        positions.add(loc);simulations+=1
    low=[r for r in ranges if r[0]<1<<32]
    require(not candidate(low,WINDOW_SIZE),'unexpected low mapping')
    return dict(kernel_bytes=len(kernel),segments=count,kernel_vm_bytes=end-base,bootstrap_bytes=used,
        window_bytes=WINDOW_SIZE,trust_bytes=len(trust),root_bundle_bytes=len(policy),
        map_orderings=simulations,modeled_window_starts=sorted(map(hex,positions)),
        low_only_rejected=True,low_map_256m_candidate=hex(candidate(low,1<<28)),
        darwinboot_sha256=sha(CODE/'DarwinBoot.c'),darwinboot_parser=True,negative_cases=14,
        actual_uefi_allocation=False,hardware_boot=False)
if __name__=='__main__':
    compile_host()
    print('PASS DarwinBoot parser compilation')
