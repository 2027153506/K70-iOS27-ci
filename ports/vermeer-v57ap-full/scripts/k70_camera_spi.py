"""Stage an optional ArmCpu build for the camera. Do not edit a shared checkout."""
from pathlib import Path
import hashlib,shutil,difflib

BASE='6ad3c1bfc64420b82f920607fa73db22e61a1c58be7a89a85ddafc6831e0874a'
def change(s,a,b):
    if not __debug__ or s.count(a)!=1 or a==b:raise ValueError('ArmCpu source drift '+a[:40])
    return s.replace(a,b)

def stage(base,dest,patch,*,deferred=False):
    if type(deferred) is not bool:raise ValueError('bad registration mode')
    base,dest,patch=map(Path,(base,dest,patch))
    original=base/'ArmCpu.cpp'
    if (dest.exists() or dest.is_symlink() or patch.exists() or patch.is_symlink() or
        not original.is_file() or original.is_symlink() or hashlib.sha256(original.read_bytes()).hexdigest()!=BASE):
        raise ValueError('pinned, clean, private ArmCpu stage required')
    s=src=original.read_text()
    where='static uint32_t gSpiRoutes[1024];'
    s=change(s,where,where+'''
// Only the serialized publisher adds a bit, before publishing gSpiRoutes.
// Keep the slot immutable, like the handler and the context.
static uint32_t gParkedSlots;
static_assert(ARMCPU_SPI_SLOTS<=32, "SPI route width");''')
    where='static IOReturn spiAttachUnlocked (uint32_t intid, bool edge, void (*handler) (void *), void *context,\n                                   uint32_t *readback, uint64_t *router)'
    s=change(s,where,'''static bool spiHardwareIdle (uint32_t intid)
{
  const uint32_t word = (intid / 32) * 4, bit = 1U << (intid % 32);
  // Distributor RWP must be clear on both sides. Never acknowledge,
  // clear pending, or deactivate an interrupt here.
  for (unsigned pass = 0; pass < 2; pass++) {
    __asm__ volatile ("dsb sy" ::: "memory");
    if (read32 (gDist, 0) & (1U << 31)) { return false; }
    if ((read32 (gDist, 0x100 + word) | read32 (gDist, 0x200 + word) |
         read32 (gDist, 0x300 + word)) & bit) { return false; }
    __asm__ volatile ("dsb sy" ::: "memory");
    if (read32 (gDist, 0) & (1U << 31)) { return false; }
  }
  return true;
}
'''+where[:-1]+', bool parked = false)')
    where='  write32 (gDist, 0x180 + word, bit); // ICENABLER while it is reconfigured'
    s=change(s,where,'''  if (parked && (!readback || !context || (intid >= kIpiSpiBase && intid < kIpiSpiBase + 8) ||
                 !spiHardwareIdle (intid))) { return kIOReturnNotReady; }
'''+where)
    where='  gSpi[used] = {intid, handler, context, 0};\n  __atomic_store_n'
    s=change(s,where,'''  if (parked) { __atomic_fetch_or (&gParkedSlots, 1U << used, __ATOMIC_RELEASE); }
'''+where)
    s=change(s,'  write32 (gDist, 0x100 + word, bit); // ISENABLER',
        '  if (!parked) { write32 (gDist, 0x100 + word, bit); } // ISENABLER')
    where='// Level summary sources acknowledge their own pin/peripheral status.'
    s=change(s,where,'''// A failed post-registration verification still reserves the source.
// Only permanent contexts are valid. No line is implicitly enabled.
extern "C" IOReturn armcpu_spi_attach_masked (uint32_t intid, bool edge, void (*handler) (void *), void *context,
                                              uint32_t *readback, uint64_t *router)
{
  if (!handler || !context || !readback) { return kIOReturnBadArgument; }
  *readback = 0;
  IOLock *lock = spiRegistrationLock ();
  if (!lock) { return kIOReturnNoResources; }
  IOLockLock (lock);
  IOReturn result = spiAttachUnlocked (intid, edge, handler, context, readback, router, true);
  if (result == kIOReturnSuccess && (*readback != (edge ? 0xa005u : 0xa001u) ||
      !spiHardwareIdle (intid))) { result = kIOReturnNotReady; }
  IOLockUnlock (lock);
  return result;
}

// Worker-only observation. The caller separately proves peripheral idle
// and closes the callback gate before dropping any memory mapping.
extern "C" IOReturn armcpu_spi_check_masked (uint32_t intid, void (*handler) (void *), void *context)
{
  if (!gDist || !armcpu_gic_ready || !handler || !context || intid < 32 || intid >= 1020) {
    return kIOReturnBadArgument;
  }
  const uint32_t route = __atomic_load_n (&gSpiRoutes[intid], __ATOMIC_ACQUIRE);
  if (!route || (route & (route - 1)) || !(route & __atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE))) {
    return kIOReturnNotFound;
  }
  const ArmCpuSpi &slot = gSpi[__builtin_ctz (route)];
  if (slot.id != intid || slot.handler != handler || slot.context != context) { return kIOReturnExclusiveAccess; }
  return spiHardwareIdle (intid) ? kIOReturnSuccess : kIOReturnNotReady;
}

'''+where)
    where='    if (gSpi[slot].id != intid) { continue; }\n    found = true;'
    s=change(s,where,'''    if (gSpi[slot].id != intid) { continue; }
    if (__atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE) & (1U << slot)) {
      IOLockUnlock (lock); return kIOReturnExclusiveAccess;
    }
    found = true;''')
    # The inactive profile explicitly rejects unmask on these new lines,
    # including a legacy driver's accidental request.
    where='  if (!__atomic_load_n (&gSpiRoutes[intid], __ATOMIC_ACQUIRE)) { return kIOReturnNotFound; }'
    s=change(s,where,'''  const uint32_t routes = __atomic_load_n (&gSpiRoutes[intid], __ATOMIC_ACQUIRE);
  if (!routes) { return kIOReturnNotFound; }
  if (!masked && (routes & __atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE))) {
    return kIOReturnExclusiveAccess;
  }''')
    if deferred:
        from k70_camera_deferred import add,README
        s=add(s)
    dest.mkdir(parents=True)
    for name in ['Info.plist','AGENTS.md','LICENSE']:
        shutil.copy2(base/name,dest/name)
    (dest/'ArmCpu.cpp').write_text(s)
    before=(base/'README.md').read_text()
    after=before+'''
## Isolated registration option

The opt-in module adds armcpu_spi_attach_masked and armcpu_spi_check_masked.
Use a permanent callback and context. The registered source remains exclusive
and masked for this boot. The check probes distributor enable, pending,
active and register-write-pending state. It does not clear status or replace
a peripheral drain. After any ambiguous registration, retain the context.
Existing attach, share and mask behavior is unchanged on all other lines.
'''
    if deferred:after+=README
    (dest/'README.md').write_text(after)
    with patch.open('x') as f:
        for name,a,b in [('ArmCpu.cpp',src,s),('README.md',before,after)]:
            f.writelines(difflib.unified_diff(a.splitlines(True),b.splitlines(True),'a/'+name,'b/'+name))
    return hashlib.sha256(s.encode()).hexdigest()
