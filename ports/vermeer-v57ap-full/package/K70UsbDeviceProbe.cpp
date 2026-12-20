// SPDX-License-Identifier: BSD-2-Clause-Patent
// K70 timed USB experiments. Both profiles check the actual kernel classes.
// Check mode keeps the CDC controller and never publishes a native provider.
#include <IOKit/IOLib.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/c++/OSSymbol.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <mach/kmod.h>
#include "K70UsbPolicy.h"

extern kmod_info_t g_kernel_kmod_info;
extern "C" {
kern_return_t OSKextLoadKextWithIdentifier(const char *);
void qcom_dwc3_static_init(void) __asm__("__GLOBAL__sub_I_QcomDwc3.cpp");
bool k70_usb_wait_for_services(void);
#ifdef K70_D6_PMIC_FIRST
void k70_usb_probe_finished(void);
#endif
bool qcom_dwc3_bring_up(void);
void k70_usb_observe_handoff(void);
void qcom_dwc3_publish(void);
bool k70_usb_return_armed(void);
extern volatile uint32_t native_usb_stats[54];
extern unsigned long gPhysBase, gPhysSize;
}
namespace {
unsigned parameter(const char *name, unsigned fallback) {
    unsigned v = fallback;
    return PE_parse_boot_argn(name,&v,sizeof(v)) ? v : fallback;
}
K70Usb::Mode requested() {
    const unsigned conflict = parameter("usb",0)|parameter("qcom-usb-debug",0)|
        parameter("usb-host",0)|parameter("usb-back",0)|parameter("ucsi",0)|
        parameter("charge-auth",0);
    return K70Usb::selectMode(parameter("k6usb",0),parameter("vermeer_usb",~0u),
                             conflict,parameter("k70_reset_s",0),k70_usb_return_armed());
}
unsigned classSize(const char *name) {
    unsigned bytes=0;
    if (const OSSymbol *s=OSSymbol::withCString(name)) {
        if (const OSMetaClass *meta=OSMetaClass::getMetaClassWithName(s)) bytes=meta->getClassSize();
        s->release();
    }
    return bytes;
}
void worker(void *, wait_result_t) {
    native_usb_stats[44]=3;
    IOSleep(2000);
    const auto mode=requested();
    native_usb_stats[45]=mode;
    if (mode==K70Usb::Off) return;
    native_usb_stats[44]=4;
    const kern_return_t x=OSKextLoadKextWithIdentifier("com.apple.driver.AppleUSBXDCI");
    native_usb_stats[21]=(uint32_t)x;
    native_usb_stats[44]=5;
    const kern_return_t m=OSKextLoadKextWithIdentifier("com.apple.driver.AppleUSBDeviceMux");
    native_usb_stats[46]=(uint32_t)m;
    const unsigned bytes=classSize("AppleUSBXDCI");
    const bool memory=K70Usb::validWindow(gPhysBase,gPhysSize);
    native_usb_stats[47]=bytes;
    native_usb_stats[48]=memory;
    native_usb_stats[44]=6;
    printf("[k70-d6] mode=%u xdci=0x%x mux=0x%x size=0x%x ram=%u timed=%u\n",
           (unsigned)mode,(unsigned)x,(unsigned)m,bytes,memory,k70_usb_return_armed());
    if (x!=KERN_SUCCESS || m!=KERN_SUCCESS || bytes!=0x2650 || !memory) return;
    void *handle=OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) { printf("[k70-d6] metaclass pre-load failed\n"); return; }
    native_usb_stats[44]=7;
    qcom_dwc3_static_init();
    const kern_return_t result=OSMetaClass::postModLoad(handle);
    const unsigned sub=classSize("QcomDwc3Xdci");
    native_usb_stats[49]=(uint32_t)result;
    native_usb_stats[50]=sub;
    native_usb_stats[44]=8;
    printf("[k70-d6] metaclasses kr=0x%x subclass=0x%x check_only=%u\n",
           (unsigned)result,sub,mode==K70Usb::Check);
    if (result!=KERN_SUCCESS || sub!=bytes || requested()!=mode) return;
    if (mode==K70Usb::Check) {
        // Measure at the same point as Device mode, then repeat the existing
        // delayed check. Neither sample programs the SID or enables the PHY.
        printf("[k70-d6] observation=early\n");
        k70_usb_observe_handoff();
        IOSleep(7500);
        printf("[k70-d6] observation=late\n");
        k70_usb_observe_handoff();
        native_usb_stats[44]=9;
        return;
    }
    if (mode!=K70Usb::Device) return;
    native_usb_stats[44]=10;
    // Keep the controller halted until PMIC and user-space have both
    // been observed. The real hardware, memory and role gates run afterwards.
    if (!k70_usb_wait_for_services() || requested()!=mode) {
#ifdef K70_D6_PMIC_FIRST
        k70_usb_probe_finished();
#endif
        return;
    }
    if (qcom_dwc3_bring_up()) qcom_dwc3_publish();
#ifdef K70_D6_PMIC_FIRST
    k70_usb_probe_finished();
#endif
    native_usb_stats[44]=11;
    printf("[k70-d6] board stage=%d controller_start=%u\n",(int)native_usb_stats[0],native_usb_stats[19]);
}
}
extern "C" void k70_native_device_probe(void) {
    static unsigned started;
    if (__atomic_load_n(&started,__ATOMIC_ACQUIRE)) return;
    native_usb_stats[44]=1;
    if (requested()==K70Usb::Off || __atomic_exchange_n(&started,1u,__ATOMIC_ACQ_REL)) return;
    native_usb_stats[44]=2;
    thread_t thread=nullptr;
    if (kernel_thread_start(worker,nullptr,&thread)==KERN_SUCCESS) thread_deallocate(thread);
    else printf("[k70-d6] thread unavailable\n");
}
