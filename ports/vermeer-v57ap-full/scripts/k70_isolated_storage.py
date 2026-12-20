"""Generate a local diagnostic RamBlock from a verified checkout. No phone I/O.
The only accepted mode for this component is volatile test Data. Never install this
component in a persistent profile. The shared driver remains unchanged.
"""
from pathlib import Path
import hashlib,shutil,difflib
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def stage(upstream,header,destination,diff):
    if not __debug__:raise ValueError('requires validation')
    assert not destination.exists() and not diff.exists()
    expected={'NativeRamBlock.cpp':'55eadd52153efcf7dbe2208c7eb0b380fbb015ddd85689a4be2486507d5b4d87',
              'SparseDisk.h':'5ab6516488b7daaef88e788fffef17195e7d2f74746da2206c6d9ed3a63c8c74',
              'SeedDisk.h':'d8a654529b5d56703bcf491c3834b407590995eebcb7a26004448990c200e4a0'}
    assert all(digest(upstream/k)==v for k,v in expected.items())
    destination.mkdir(parents=True)
    for n in [*expected,'DirectDisk.h','PersistOverlay.h','LICENSE','README.md']:
        shutil.copyfile(upstream/n,destination/n)
    shutil.copyfile(header,destination/header.name)
    policy=header.with_name("K70ScratchBudget.h")
    shutil.copyfile(policy,destination/policy.name)
    f=destination/'NativeRamBlock.cpp'
    original=src=f.read_text()
    def replace(a,b):
        nonlocal src
        if src.count(a)!=1:raise ValueError('RamBlock source changed at '+a[:38])
        src=src.replace(a,b)
    replace('#include "DirectDisk.h"','#include "DirectDisk.h"\n#include "K70RamScratch.h"')
    # Only the volatile build exports these two counters. Requiring them
    # at link time keeps this watchdog out of persistent profiles.
    replace('volatile uint64_t native_ram_block_resident_bytes = 0;',
            '''volatile uint64_t native_ram_block_resident_bytes = 0;
volatile uint64_t k70_scratch_charged = 0;
volatile uint32_t k70_scratch_failed = 0;''')
    replace('  bool isBig = false;', '''  bool isBig = false;
  K70Scratch::Volume scratch = {};
  uint64_t nextReport = 1;''')
    # A diagnostic disk must never attach even a read-only production overlay.
    a=src.index('  void attachStore() {');b=src.index('  bool available() const',a)
    assert src[a:b].count('native_ufs_store_open(')==1 and 'native_ufs_store_write' in src[a:b]
    src=src[:a]+'''  void attachStore() {
    if (!gate) return;
    IOLockLock(gate);
    if (!storeAttached) {
      storeAttached = true;
      IOLog("[k70-scratch] attach memory=1 persistent=0 direct=%u seed=%llu\\n",
            (unsigned)direct, (unsigned long long)big.bytes);
    }
    IOLockUnlock(gate);
  }
public:
'''+src[b:]
    replace('  if (!IOBlockStorageDevice::start(provider)) return false;', '''  uint32_t dataArg=9,logArg=9;
  if (!PE_parse_boot_argn("data-persist",&dataArg,sizeof dataArg) || dataArg ||
      !PE_parse_boot_argn("log",&logArg,sizeof logArg) || logArg ||
      !&native_ufs_store_mode || native_ufs_store_mode() || discardRequested())return false;
  if (!IOBlockStorageDevice::start(provider)) return false;''')
    replace('  capacity = logical / 512;', '''  if (!isBig || logical!=K70Scratch::Size || !packedInput) return false;
  capacity = logical / 512;''')
    a=src.index('  if(isBig && !direct) {');b=src.index('  IOReturn status = actual == bytes',a)
    assert 'kIOReturnNotReady' in src[a:b] and 'ramSparseIO' in src[a:b]
    src=src[:a]+'''  if (!isBig || overlay.active || direct) { IOLockUnlock(gate);return kIOReturnNotReady; }
  struct VolatileOps {
    IOMemoryDescriptor *buffer;
    void *zero(size_t bytes){return IOMallocZero(bytes);}
    uint64_t read(uint64_t at,void *p,uint64_t n){return buffer->readBytes(at,p,n);}
    uint64_t copy(uint64_t at,const void *p,uint64_t n){return buffer->writeBytes(at,p,n);}
  } ops={buffer};
  const bool write=buffer->getDirection()==kIODirectionOut;
  actual=scratch.transfer(big,write,block*512,bytes,ops,noMemory);
  __atomic_fetch_add(write ? &native_ram_block_writes : &native_ram_block_reads,1,__ATOMIC_RELAXED);
  native_ram_block_resident_bytes=big.resident+scratch.used();
  __atomic_store_n(&k70_scratch_charged,scratch.used(),__ATOMIC_RELEASE);
  if (noMemory || actual!=bytes)
    __atomic_store_n(&k70_scratch_failed,1u,__ATOMIC_RELEASE);
  if (actual!=bytes || scratch.count>=nextReport){
    IOLog("[k70-scratch] pages=%llu bytes=%llu ok=%u oom=%u writes_to_store=%llu\\n",
      (unsigned long long)scratch.count,(unsigned long long)native_ram_block_resident_bytes,
      (unsigned)(actual==bytes),(unsigned)noMemory,(unsigned long long)native_data_persist_writes);
    nextReport=scratch.count+8192;
  }
'''+src[b:]
    replace('void NativeRamBlock::free()\n{','''void NativeRamBlock::free()
{
  struct Released {void release(void *p,size_t n){IOFree(p,n);}} ops;
  scratch.destroy(ops);''')
    assert 'overlay.open(' not in src and 'native_ufs_store_open(persist' not in src
    f.write_text(src)
    with diff.open('x') as stream:stream.writelines(difflib.unified_diff(original.splitlines(True),src.splitlines(True),'a/NativeRamBlock.cpp','b/NativeRamBlock.cpp'))
    return {p.name:digest(p) for p in sorted(destination.iterdir())}
