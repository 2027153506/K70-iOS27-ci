"""Separate optional deferred registration. Existing parked slots remain immutable."""
import hashlib
from k70_camera_spi import change

def add(source):
    if hashlib.sha256(source.encode()).hexdigest()!='d6e0634d9fdc488323dfda6f125c8383ef971b5b01631fce948ecf72b4703cb3':
        raise ValueError('reviewed ArmCpu registration source required')
    s=change(source,'static bool spiHardwareIdle (uint32_t intid)',
        'static bool spiHardwareIdle (uint32_t intid, bool enabled = false)')
    s=change(s,'''    if ((read32 (gDist, 0x100 + word) | read32 (gDist, 0x200 + word) |
         read32 (gDist, 0x300 + word)) & bit) { return false; }''',
        '''    if (((read32 (gDist, 0x100 + word) & bit) != 0) != enabled ||
        ((read32 (gDist, 0x200 + word) | read32 (gDist, 0x300 + word)) & bit)) { return false; }''')
    s=change(s,'static uint32_t gParkedSlots;', '''static uint32_t gParkedSlots;
static uint32_t gDeferredSlots;
static uint32_t gStartedSlots;''')
    s=change(s,'uint64_t *router, bool parked = false)',
               'uint64_t *router, bool parked = false, bool deferred = false)')
    s=change(s,'  if (parked) { __atomic_fetch_or (&gParkedSlots, 1U << used, __ATOMIC_RELEASE); }',
        '''  if (deferred) { __atomic_fetch_or (&gDeferredSlots, 1U << used, __ATOMIC_RELEASE); }
  else if (parked) { __atomic_fetch_or (&gParkedSlots, 1U << used, __ATOMIC_RELEASE); }''')
    s=change(s,'    if (__atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE) & (1U << slot)) {',
        '''    if ((__atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE) |
         __atomic_load_n (&gDeferredSlots, __ATOMIC_ACQUIRE)) & (1U << slot)) {''')
    s=change(s,'  if (!masked && (routes & __atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE))) {',
        '''  if (!masked && (routes & (__atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE) |
                   __atomic_load_n (&gDeferredSlots, __ATOMIC_ACQUIRE)))) {''')
    mark='// Level summary sources acknowledge their own pin/peripheral status.'
    return change(s,mark,'''// Publish disabled, check disabled, or start a single edge-triggered
// session on this boot. The registration and its context are permanent.
// Operations 1 and 2 require the same sole owner. They neither allocate
// nor wait. An IRQ on a different CPU may run immediately after enable.
extern "C" IOReturn armcpu_spi_deferred (uint32_t intid, uint32_t op,
    void (*handler)(void *), void *context, uint32_t *readback)
{
  if (!gDist || !armcpu_gic_ready || !handler || !context || intid < 32 ||
      intid >= 1020 || op > 3 || (!op != (readback != nullptr))) {
    return kIOReturnBadArgument;
  }
  if (!op) {
    *readback = 0;
    IOLock *lock = spiRegistrationLock ();
    if (!lock) { return kIOReturnNoResources; }
    IOLockLock (lock);
    IOReturn result = spiAttachUnlocked (intid, true, handler, context, readback, nullptr, true, true);
    if (result == kIOReturnSuccess && (*readback != 0xa005U || !spiHardwareIdle (intid))) {
      result = kIOReturnNotReady;
    }
    IOLockUnlock (lock);
    return result;
  }
  const uint32_t route = __atomic_load_n (&gSpiRoutes[intid], __ATOMIC_ACQUIRE);
  if (!route || (route & (route - 1)) ||
      !(route & __atomic_load_n (&gDeferredSlots, __ATOMIC_ACQUIRE)) ||
      (route & __atomic_load_n (&gParkedSlots, __ATOMIC_ACQUIRE))) { return kIOReturnNotFound; }
  const ArmCpuSpi &slot = gSpi[__builtin_ctz (route)];
  if (slot.id != intid || slot.handler != handler || slot.context != context) {
    return kIOReturnExclusiveAccess;
  }
  if (op == 3) {
    if (!(__atomic_load_n (&gStartedSlots, __ATOMIC_ACQUIRE) & route) ||
        !spiHardwareIdle (intid, true)) { return kIOReturnNotReady; }
    return kIOReturnSuccess;
  }
  if (!spiHardwareIdle (intid)) { return kIOReturnNotReady; }
  if (op == 1) { return kIOReturnSuccess; }
  if (__atomic_fetch_or (&gStartedSlots, route, __ATOMIC_ACQ_REL) & route) {
    return kIOReturnExclusiveAccess;
  }
  if (!spiHardwareIdle (intid)) { return kIOReturnNotReady; }
  write32 (gDist, 0x100U + (intid / 32) * 4, 1U << (intid % 32));
  __asm__ volatile ("dsb sy" ::: "memory");
  return kIOReturnSuccess;
}

'''+mark)

README="""
## Deferred edge source

Only the separate armcpu_spi_deferred export can start a source that it
registered in this boot. Op 0 installs a permanent edge callback and
requires the initial readback. Op 1 verifies the disabled line. Op 2
enables it at most once, after the caller arms a permanent receive gate.
Op 3 checks a quiet, enabled source twice without changing its state.
Ops 1, 2 and 3 require the original handler and context and a null
readback. A failed enable consumes the start attempt if already reserved.
The existing mask call can stop the source. A deferred line cannot be
shared or re-enabled. The original parked API still never enables a line.
Before releasing a mapping, close the gate, quiesce hardware, mask the line,
wait for running callbacks to exit, and confirm the disabled line.
"""
