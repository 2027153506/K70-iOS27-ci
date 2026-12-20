// SPDX-License-Identifier: BSD-3-Clause
// Compile the two real header layouts together, on the host and for arm64e.
// The two typedefs are used only by unrelated PExpert function prototypes.
#ifndef K70_BOOT_ABI_TEST_H
#define K70_BOOT_ABI_TEST_H
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#undef NULL
#include "BootArgs.h"
typedef uintptr_t vm_offset_t;
typedef int boolean_t;
#include <pexpert/arm64/boot.h>

#define K70_MATCH(xnu,efi) \
    _Static_assert(offsetof(boot_args, xnu) == offsetof(DARWIN_BOOT_ARGS, efi) && \
                   sizeof(((boot_args *)0)->xnu) == sizeof(((DARWIN_BOOT_ARGS *)0)->efi), #xnu)
_Static_assert(sizeof(boot_args)==sizeof(DARWIN_BOOT_ARGS) && sizeof(boot_args)==1152, "boot_args size");
_Static_assert(_Alignof(boot_args)==_Alignof(DARWIN_BOOT_ARGS), "boot_args alignment");
_Static_assert(kBootArgsRevision2==2 && kBootArgsVersion2==2, "boot_args version");
K70_MATCH(Revision,Revision);
K70_MATCH(Version,Version);
K70_MATCH(virtBase,VirtualBase);
K70_MATCH(physBase,PhysicalBase);
K70_MATCH(memSize,MemorySize);
K70_MATCH(topOfKernelData,TopOfKernelData);
K70_MATCH(Video.v_baseAddr,Video[0]);
K70_MATCH(Video.v_display,Video[1]);
K70_MATCH(Video.v_rowBytes,Video[2]);
K70_MATCH(Video.v_width,Video[3]);
K70_MATCH(Video.v_height,Video[4]);
K70_MATCH(Video.v_depth,Video[5]);
K70_MATCH(machineType,MachineType);
K70_MATCH(deviceTreeP,DeviceTree);
K70_MATCH(deviceTreeLength,DeviceTreeLength);
K70_MATCH(CommandLine,CommandLine);
K70_MATCH(bootFlags,BootFlags);
K70_MATCH(memSizeActual,MemorySizeActual);
#undef K70_MATCH
#endif
