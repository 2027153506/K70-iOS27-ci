// SPDX-License-Identifier: BSD-2-Clause-Patent
// Redmi K70 (vermeer) HID + M1 peripheral coordinator.
// Loads com.apple.iokit.IOHIDFamily & IOHIDEventDriver, registers K70HidButtons (IOHIDEventService)
// and NativeHidInput (IOHIDDevice) with Built-In / DisplayIntegrated / (0x0d, 4) digitizer properties,
// and coordinates Buttons, Haptics, Backlight, and later M2-M6 probes.
#include <IOKit/IOService.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/c++/OSSymbol.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSKext.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <mach/kmod.h>
#include <mach/mach_time.h>

extern kmod_info_t g_kernel_kmod_info;
extern "C" void k70_motion_init(void) __asm__("__GLOBAL__sub_I_K70MotionHid.cpp");
extern "C" void k70_motion_provider(IOService *);
extern "C" void native_hid_static_init(void) __asm__("__GLOBAL__sub_I_NativeHidInput.cpp");
extern "C" void fuxi_hid_buttons_static_init(void) __asm__("__GLOBAL__sub_I_K70HidButtons.cpp");
extern "C" IOService *native_hid_input_allocate(void);
extern "C" IOService *native_hid_touch_allocate(void);
extern "C" IOService *fuxi_hid_buttons_allocate(void);
extern "C" void fuxi_buttons_probe(void);
extern "C" void fuxi_haptics_probe(void);
extern "C" void fuxi_backlight_probe(void);
extern "C" void sheng_wifi_probe(void);
extern "C" void sheng_bluetooth_probe(void);
extern "C" void sheng_adsp_probe(void);
extern "C" void sheng_battery_probe(void);
extern "C" void sheng_audio_probe(void);
extern "C" void fuxi_camera_probe(void);
extern "C" void fuxi_usb_probe(void);
extern "C" void fuxi_cpufreq_wake(void);
extern "C" void fuxi_gpu_dcvs_wake(void);

extern "C" {
extern kern_return_t OSKextLoadKextWithIdentifier(const char *);
extern volatile uint32_t native_legacy_transfer_calls;
extern volatile uint32_t native_touch_stage_req, native_touch_stage_done, native_touch_step,
                         native_touch_frames, native_touch_valid, native_touch_contacts,
                         native_touch_hid_reports;
extern volatile int native_touch_error, native_touch_last_x, native_touch_last_y;
extern volatile uint32_t native_touch_irq_stats[4];
extern char native_touch_rows[4][120];
extern volatile int32_t native_buttons_stats[10];
extern volatile uint32_t fuxi_buttons_hid_events;
extern volatile int32_t native_backlight_stats[16];
extern volatile int32_t native_haptics_stats[10];

volatile uint32_t native_hid_stage, native_hid_resource_found;
volatile int native_hid_load_status = -1;
volatile int native_hid_matching_load_status = -1;
volatile uint32_t native_hid_class_sizes[5];
volatile int native_hid_input_meta_status = -1;
volatile uint64_t native_hid_input_object;
volatile uint32_t native_hid_input_events[8];
volatile int native_hid_input_results[8] = {-1, -1, -1, -1, -1, -1, -1, -1};
volatile uint32_t native_hid_input_command;
char native_hid_input_registry[512];
char native_hid_input_props[256];
volatile uint64_t *native_touch_report_ring;
volatile uint32_t native_touch_report_count;

void k70_input_stats(void);
void k70_m1_dump_status(void) {
    k70_input_stats();
    printf("[k70-m1] touch(req=%u done=%u step=%u err=%d frames=%u valid=%u contacts=%u irqs=%u/%u/%u hid_rep=%u)\n",
           native_touch_stage_req, native_touch_stage_done, native_touch_step, native_touch_error,
           native_touch_frames, native_touch_valid, native_touch_contacts,
           native_touch_irq_stats[0], native_touch_irq_stats[1], native_touch_irq_stats[2],
           native_touch_hid_reports);
    if (native_touch_rows[0][0]) printf("[k70-m1]   %s\n", native_touch_rows[0]);
    if (native_touch_rows[1][0]) printf("[k70-m1]   %s\n", native_touch_rows[1]);
    if (native_touch_rows[2][0]) printf("[k70-m1]   %s\n", native_touch_rows[2]);
    if (native_touch_rows[3][0]) printf("[k70-m1]   %s\n", native_touch_rows[3]);
    printf("[k70-m1] buttons(st=%d irqs=%d rep=%d hid_ev=%u mask=0x%x pon=%d gpio=%d pdc=0x%x err=%d)\n",
           native_buttons_stats[0], native_buttons_stats[1], native_buttons_stats[2],
           fuxi_buttons_hid_events, (unsigned)native_buttons_stats[3],
           native_buttons_stats[4], native_buttons_stats[5],
           (unsigned)native_buttons_stats[7], native_buttons_stats[8]);
    printf("[k70-m1] backlight(st=%d req=%d last=%d sent=%d fail=%d err=%d max_us=%d dsi_ctrl=0x%x)\n",
           native_backlight_stats[0], native_backlight_stats[1], native_backlight_stats[2],
           native_backlight_stats[7], native_backlight_stats[8], native_backlight_stats[9],
           native_backlight_stats[10], (unsigned)native_backlight_stats[4]);
    printf("[k70-m1] haptics(st=%d apid=(%d,%d,%d) rev=0x%x flags=0x%x taps=%d pulses=%d err=%d rc=%d)\n",
           native_haptics_stats[0], native_haptics_stats[1], native_haptics_stats[2],
           native_haptics_stats[3], (unsigned)native_haptics_stats[4],
           (unsigned)native_haptics_stats[5], native_haptics_stats[6],
           native_haptics_stats[7], native_haptics_stats[8], native_haptics_stats[9]);
    printf("[k70-m1] hid(stage=%u load=%d evt=%d res=%u meta=%d ev0..6=%u/%u/%u/%u/%u/%u/%u)\n",
           native_hid_stage, native_hid_load_status, native_hid_matching_load_status,
           native_hid_resource_found, native_hid_input_meta_status,
           native_hid_input_events[0], native_hid_input_events[1], native_hid_input_events[2],
           native_hid_input_events[3], native_hid_input_events[4], native_hid_input_events[5],
           native_hid_input_events[6]);
}

bool native_hid_input_requested(void) {
    if (native_legacy_transfer_calls < 2) return false;
    if (native_hid_input_command != 1) return false;
    native_hid_input_command = 0;
    return true;
}

static void describeInput(IORegistryEntry *entry, unsigned depth, size_t &used) {
    if (depth > 4 || used >= sizeof(native_hid_input_registry) - 64) return;
    int count = snprintf(native_hid_input_registry + used, sizeof(native_hid_input_registry) - used,
        "%u %s [%s]\n", depth, entry->getName(), entry->getMetaClass()->getClassName());
    if (count <= 0 || (size_t)count >= sizeof(native_hid_input_registry) - used) return;
    used += count;
    OSIterator *it = entry->getChildIterator(gIOServicePlane);
    if (!it) return;
    while (OSObject *child = it->getNextObject()) {
        IORegistryEntry *next = OSDynamicCast(IORegistryEntry, child);
        if (next) describeInput(next, depth + 1, used);
    }
    it->release();
}

static IORegistryEntry *findEventDriver(IORegistryEntry *parent, unsigned depth) {
    if (!depth) return nullptr;
    OSIterator *it = parent->getChildIterator(gIOServicePlane);
    if (!it) return nullptr;
    IORegistryEntry *found = nullptr;
    while (OSObject *child = it->getNextObject()) {
        IORegistryEntry *entry = OSDynamicCast(IORegistryEntry, child);
        if (!entry) continue;
        if (entry->metaCast("IOHIDEventDriver")) { found = entry; break; }
        if ((found = findEventDriver(entry, depth - 1))) break;
    }
    it->release();
    return found;
}

static bool hasDigitizerPair(IORegistryEntry *driver) {
    OSObject *pageValue = driver->copyProperty("PrimaryUsagePage");
    OSObject *usageValue = driver->copyProperty("PrimaryUsage");
    OSNumber *page = OSDynamicCast(OSNumber, pageValue);
    OSNumber *usage = OSDynamicCast(OSNumber, usageValue);
    bool paired = page && usage && page->unsigned32BitValue() == 0x0d && usage->unsigned32BitValue() == 4;
    OSSafeReleaseNULL(usageValue);
    OSSafeReleaseNULL(pageValue);
    return paired;
}

static void publishDigitizer(IORegistryEntry *driver) {
    driver->setProperty("Built-In", kOSBooleanTrue);
    driver->setProperty("DisplayIntegrated", kOSBooleanTrue);
    driver->setProperty("PrimaryUsagePage", (unsigned long long)0x0d, 32);
    driver->setProperty("PrimaryUsage", (unsigned long long)4, 32);
    if (IORegistryEntry *interface = driver->getParentEntry(gIOServicePlane)) {
        interface->setProperty("Built-In", kOSBooleanTrue);
        interface->setProperty("DisplayIntegrated", kOSBooleanTrue);
        interface->setProperty("PrimaryUsagePage", (unsigned long long)0x0d, 32);
        interface->setProperty("PrimaryUsage", (unsigned long long)4, 32);
    }
}

static void digitizerPairGuard(void *context, wait_result_t) {
    IORegistryEntry *device = static_cast<IORegistryEntry *>(context);
    unsigned stopAt = 180000;
    for (unsigned ms = 0; ms < stopAt; ms += 2) {
        if (IORegistryEntry *driver = findEventDriver(device, 4)) {
            if (device->getProperty("Built-In") && !hasDigitizerPair(driver)) {
                publishDigitizer(driver);
                printf("[k70-hid] digitizer usage pair (0x0d,4) published on %s at +%u ms\n",
                       driver->getMetaClass()->getClassName(), ms);
            }
            IOService *service = OSDynamicCast(IOService, driver);
            if (stopAt == 180000 && service && (service->getState() & kIOServiceRegisteredState) && ms + 10000 < stopAt)
                stopAt = ms + 10000;
        }
        IOSleep(2);
    }
}

__attribute__((noinline)) void native_hid_live_checkpoint(IOService *device) {
    size_t used = 0;
    native_hid_input_registry[0] = 0;
    describeInput(device, 0, used);
    if (IORegistryEntry *driver = findEventDriver(device, 4)) {
        static IORegistryEntry *publishedFor;
        if (device->getProperty("Built-In") && (publishedFor != driver || !hasDigitizerPair(driver))) {
            publishedFor = driver;
            publishDigitizer(driver);
        }
    }
    __asm__ volatile("" ::: "memory");
}

void native_hid_input_observed(unsigned event, int result) {
    if (event < 8) {
        native_hid_input_events[event] = native_hid_input_events[event] + 1;
        native_hid_input_results[event] = result;
    }
    if (event == 6) {
        if (native_touch_report_ring) {
            const uint32_t n = native_touch_report_count;
            native_touch_report_ring[n & 65535] = mach_absolute_time();
            native_touch_report_count = n + 1;
        }
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
        fuxi_cpufreq_wake();
        fuxi_gpu_dcvs_wake();
    } else if (event == 4 || event == 5) {
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
        fuxi_cpufreq_wake();
    }
}

__attribute__((noinline)) void native_hid_checkpoint(void) { __asm__ volatile("" ::: "memory"); }

void native_hid_input_probe(void) {
    unsigned enabled = 1;
    PE_parse_boot_argn("offline-hid-input", &enabled, sizeof(enabled));
    if (enabled != 1) return;
    if (native_hid_stage) return;
    native_hid_stage = 1;
    fuxi_buttons_probe();
    fuxi_haptics_probe();
    fuxi_backlight_probe();
    sheng_wifi_probe();
    sheng_bluetooth_probe();
    sheng_adsp_probe();
    sheng_battery_probe();
    sheng_audio_probe();
    fuxi_camera_probe();
    fuxi_usb_probe();
    native_hid_load_status = OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily");
    if (!native_hid_load_status)
        native_hid_matching_load_status = OSKext::loadKextWithIdentifier("com.apple.iokit.IOHIDEventDriver",
            true, false, kOSKextExcludeNone, kOSKextExcludeNone, nullptr);
    native_hid_stage = 2;
    const char *names[] = {"IOHIDUserDevice", "IOHIDEventDriver", "IOHIDEventService", "IOHIDResourceDeviceUserClient", "IOHIDDevice"};
    for (unsigned i = 0; i < 5; ++i) {
        const OSSymbol *name = OSSymbol::withCString(names[i]);
        const OSMetaClass *meta = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
        if (meta) native_hid_class_sizes[i] = meta->getClassSize();
        OSSafeReleaseNULL(name);
    }
    bool started = false;
    bool btnStarted = false;
    int btnMetaStatus = -1;
    if (native_hid_load_status == 0) {
        if (native_hid_class_sizes[2] == 0xc8) {
            if (void *btnHandle = OSMetaClass::preModLoad(g_kernel_kmod_info.name)) {
                fuxi_hid_buttons_static_init();
                btnMetaStatus = OSMetaClass::postModLoad(btnHandle);
                if (!btnMetaStatus) {
                    IOService *platform = IOService::getPlatform();
                    IOService *buttons = fuxi_hid_buttons_allocate();
                    bool btnValid = buttons && buttons->metaCast("IOHIDEventService") && buttons->init();
                    bool btnAttached = btnValid && platform && buttons->attach(platform);
                    btnStarted = btnAttached && buttons->start(platform);
                    if (!btnStarted && buttons) {
                        if (btnAttached) buttons->detach(platform);
                        OSSafeReleaseNULL(buttons);
                    }
                }
            }
        }
        OSDictionary *match = IOService::serviceMatching("IOHIDResource");
        IOService *resource = match ? IOService::waitForMatchingService(match, 5000000000ULL) : nullptr;
        native_hid_resource_found = resource != nullptr;
        unsigned sendHome = 1;
        PE_parse_boot_argn("offline-hid-home", &sendHome, sizeof(sendHome));
        if (resource && sendHome == 1 && native_hid_class_sizes[4] == 208) {
            void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
            if (handle) {
                native_hid_static_init();
                native_hid_input_meta_status = OSMetaClass::postModLoad(handle);
                if (!native_hid_input_meta_status) {
                    IOService *device = native_hid_input_allocate();
                    native_hid_input_object = (uintptr_t)device;
                    bool valid = device && device->metaCast("IOHIDDevice") && device->init();
                    native_hid_input_observed(0, valid ? 0 : kIOReturnError);
                    bool attached = valid && device->attach(resource);
                    native_hid_input_observed(1, attached ? 0 : kIOReturnError);
                    started = attached && device->start(resource);
                    if (!started) {
                        native_hid_input_observed(7, kIOReturnError);
                        if (attached) device->detach(resource);
                        OSSafeReleaseNULL(device);
                        native_hid_input_object = 0;
                    } else {
                        thread_t guard = nullptr;
                        if (kernel_thread_start(digitizerPairGuard, device, &guard) == KERN_SUCCESS)
                            thread_deallocate(guard);
                    }
                    unsigned touchHid = 0, split = 0;
                    PE_parse_boot_argn("touch-split", &split, sizeof(split));
                    if (started && split == 1 && PE_parse_boot_argn("touch-hid", &touchHid, sizeof(touchHid)) && touchHid == 1) {
                        IOService *touch = native_hid_touch_allocate();
                        bool touchStarted = touch && touch->metaCast("IOHIDDevice") && touch->init() &&
                                            touch->attach(resource) && touch->start(resource);
                        if (!touchStarted && touch) { touch->detach(resource); OSSafeReleaseNULL(touch); }
                    }
                }
            }
        }
        unsigned sensorMode=0;
        // IOHIDDevice lives in IOHIDFamily. On this OS the optional event
        // matcher can start later under DriverKit. Register only with a live
        // resource and the exact native ABI. Never report a deferred consumer
        // as attached or deliver anything before validated SSC input.
        const bool matcherPending=(uint32_t)native_hid_matching_load_status==(uint32_t)kOSKextReturnDeferred;
        if(started && resource && native_hid_class_sizes[4]==208 && native_hid_load_status==0 &&
           (!native_hid_matching_load_status || matcherPending) &&
           PE_parse_boot_argn("sensors",&sensorMode,sizeof sensorMode) && sensorMode==5){
            printf("[k70-motion] family=loaded matcher_pending=%u\n",matcherPending);
            void *motion=OSMetaClass::preModLoad(g_kernel_kmod_info.name);
            if(motion) {
                k70_motion_init();
                int mr=OSMetaClass::postModLoad(motion);
                printf("[k70-motion] init_rc=%d waiting_for_hardware=1\n",mr);
                if(!mr)k70_motion_provider(resource);
            }
        }
        OSSafeReleaseNULL(resource);
        OSSafeReleaseNULL(match);
    }
    native_hid_stage = 3;
    printf("[k70-hid] load=%d evt=%d res=%u devSize=%u evtSvcSize=%u meta=%d started=%u btnMeta=%d btnStarted=%u\n",
           native_hid_load_status, native_hid_matching_load_status, native_hid_resource_found,
           native_hid_class_sizes[4], native_hid_class_sizes[2], native_hid_input_meta_status,
           started ? 1u : 0u, btnMetaStatus, btnStarted ? 1u : 0u);
    native_hid_checkpoint();
}
}
