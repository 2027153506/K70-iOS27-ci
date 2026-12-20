// SPDX-License-Identifier: BSD-2-Clause-Patent
// Starts K70 panel brightness service (K70Backlight.cpp) when backlight=1.
#include <IOKit/IOService.h>
#include <libkern/OSKextLib.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>

extern kmod_info_t g_kernel_kmod_info;
extern "C" void native_backlight_static_init(void) __asm__("__GLOBAL__sub_I_K70Backlight.cpp");
extern "C" void fuxi_backlight_start(void);
extern "C" { extern volatile int32_t native_backlight_stats[16]; }

extern "C" void fuxi_backlight_probe(void) {
    unsigned enabled = 1;
    const bool asked = PE_parse_boot_argn("backlight", &enabled, sizeof enabled);
    printf("[k70-backlight] probe: backlight=%u%s stage=%d\n", enabled, asked ? "" : " (default)", native_backlight_stats[0]);
    if (enabled != 1 || native_backlight_stats[0]) return;
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) { native_backlight_stats[9] = -12; native_backlight_stats[0] = -8; printf("[k70-backlight] preModLoad failed\n"); return; }
    native_backlight_static_init();
    const OSReturn status = OSMetaClass::postModLoad(handle);
    if (status) { native_backlight_stats[9] = status; native_backlight_stats[0] = -8; printf("[k70-backlight] postModLoad 0x%x\n", status); return; }
    fuxi_backlight_start();
}
