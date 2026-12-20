// Only observe a real default Metal device owned by this process.
// No access to Photos, media, rendering surfaces or another task.
#pragma once
#include "K70MetalLayout.h"
static void k70ReadMetalDevice(void) {
    @autoreleasepool {
        printf("FXMTL request mono_ms=%llu\n",(unsigned long long)(now()*1000));
        @try {
            void *framework=dlopen("/System/Library/Frameworks/Metal.framework/Metal",RTLD_NOW|RTLD_LOCAL);
            if(!framework){printf("FXMTL framework_missing=1\n");return;}
            id (*makeDevice)(void)=(id (*)(void))dlsym(framework,"MTLCreateSystemDefaultDevice");
            if(!makeDevice){printf("FXMTL entry_missing=1\n");return;}
            __attribute__((objc_precise_lifetime)) id device=makeDevice();
            if(!device){printf("FXMTL device_missing=1\n");return;}
            Class base=objc_getClass("_MTLDevice");
            Class impl=object_getClass(device);
            Ivar iv=base?class_getInstanceVariable(base,"_limits"):NULL;
            const char *enc=iv?ivar_getTypeEncoding(iv):NULL;
            ptrdiff_t off=iv?ivar_getOffset(iv):-1;
            size_t baseSize=base?class_getInstanceSize(base):0;
            size_t size=class_getInstanceSize(impl);
            bool same=enc && !strcmp(enc,kIos27LimitsEncoding);
            bool native=impl && !strcmp(class_getName(impl),"NativeBridgeMetalDevice");
            printf("FXMTL device=1 bridge=%u abi_match=%u offset=%td base=%zu size=%zu\n",native,same,off,baseSize,size);
            if(!native || !same || class_getSuperclass(impl)!=base || off<=0 ||
               (size_t)off>baseSize || baseSize-(size_t)off<264 || size<baseSize)return;
            const uint8_t *limits=(const uint8_t *)(__bridge const void *)device + off;
            uint32_t w=0,h=0;
            memcpy(&w,limits+132,4);
            memcpy(&h,limits+136,4);
            printf("FXMTL readback=1 width2d=%u height2d=%u nonzero=%d scope=diagnostic\n",w,h,(w!=0 && h!=0));
        } @catch (NSException *unused) {
            (void)unused;
            printf("FXMTL exception=1\n");
        }
    }
}
