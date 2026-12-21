#!/usr/bin/env python3
"""Build isolated K70 (vermeer) iOS 27.0.1 Turnip + NativeAdrenoMetal GPU addon + owner trust bundle + K70 VPU/peripheral firmware.

Strictly isolated inside build/vermeer-v57ap/full-bringup/gpu-addon-work/:
  - Stages a private working copy of src/UniXNU (excluding .git/.cache/build/out) so src/* is NEVER modified.
  - Applies V57AP (iPhone 17 / 24A446) adaptations directly to the private copy.
  - Builds Turnip (libvulkan_freedreno.dylib) + metal2vulkan Rust bridge + NativeAdrenoMetal.bundle.
  - Packages K70 real-device firmware (vpu30_4v_16mb.mbn, plus optional extra dirs) into NGPUADD2 gpuaddon + owner trustcache.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'tools'))

from vermeer_payload import trust_bundle


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def replace_once(text: str, old: str, new: str, label: str) -> str:
    if text.count(old) != 1:
        raise SystemExit(f'Anchor mismatch ({text.count(old)} != 1) for {label}')
    return text.replace(old, new, 1)


def stage_private_unixnu(work_unixnu: Path):
    src_unixnu = ROOT / 'src/UniXNU'
    marker = work_unixnu / '.k70_staged_v4'
    if marker.is_file():
        return
    work_unixnu.mkdir(parents=True, exist_ok=True)
    for item in src_unixnu.iterdir():
        if item.name in ('.git', '.cache', 'build', 'out', '__pycache__'):
            continue
        dst = work_unixnu / item.name
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        if item.is_dir() and not item.is_symlink():
            shutil.copytree(item, dst, symlinks=True, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        elif item.is_symlink():
            os.symlink(os.readlink(item), dst)
        else:
            shutil.copy2(item, dst)
    apply_k70_v57ap_adaptations(work_unixnu)
    marker.write_text('staged and V57AP-adapted v4 (K70MetalLimits _MTLDevice._limits + Photos ImageIO + FIFO enqueue + XR10 + iconservices env) from read-only src/UniXNU\n')


def apply_k70_v57ap_adaptations(unixnu: Path):
    # 0. Fix Git 2.50+ `git apply` strictness on Mesa patches missing `new file mode 100644` before `--- /dev/null`
    for patch_file in sorted((unixnu / 'patches/mesa').glob('*.patch')):
        pt = patch_file.read_text()
        fixed = pt.replace('\n--- /dev/null\n', '\nnew file mode 100644\n--- /dev/null\n')
        # avoid doubling if already present
        fixed = fixed.replace('new file mode 100644\nnew file mode 100644\n', 'new file mode 100644\n')
        if fixed != pt:
            patch_file.write_text(fixed)

    # 1. Keep upstream pinned metal2vulkan@963f0e6 patch list unmodified (base_twos 16B check not present in 963f0e6)

    # 2. NativeBridgeMetalFrontend.mm V57AP fixes (MTLLimits _limits ivar, Weather, CoreImage, Photos/Files ImageIO, FIFO enqueue, Shared memcpy)
    shutil.copy2(ROOT / 'ports/vermeer-v57ap-full/tools/K70MetalLimits.h', unixnu / 'drivers/AdrenoMetal/K70MetalLimits.h')
    fe = unixnu / 'drivers/AdrenoMetal/NativeBridgeMetalFrontend.mm'
    ftext = fe.read_text()
    ftext = replace_once(
        ftext,
        '#include <sys/mman.h>',
        '#include <sys/mman.h>\n#include "K70MetalLimits.h"',
        'K70MetalLimits.h include',
    )
    ftext = replace_once(
        ftext,
        '- (void)initLimits {}',
        'static bool k70QueryMeasuredLimit(void *ctx, const char *name, uint64_t *outVal) {\n'
        ' (void)ctx;\n'
        ' if (!gDevice || !name || !outVal) return false;\n'
        ' if (!strcmp(name, "maxBufferLength")) {\n'
        '  const uint64_t v = nmb_device_max_buffer_length(gDevice);\n'
        '  if (v) { *outVal = v; return true; }\n'
        '  return false;\n'
        ' }\n'
        ' if (nmb_device_answer(gDevice, name, 0, outVal)) return true;\n'
        ' if (!strcmp(name, "maxTextureWidth1D") || !strcmp(name, "maxTextureDimensionCube")) {\n'
        '  return nmb_device_answer(gDevice, "maxTextureWidth2D", 0, outVal);\n'
        ' }\n'
        ' if (!strcmp(name, "iosurfaceTextureAlignmentBytes") || !strcmp(name, "iosurfaceReadOnlyTextureAlignmentBytes")) {\n'
        '  return nmb_device_answer(gDevice, "minimumLinearTextureAlignmentForPixelFormat:", MTLPixelFormatRGBA16Float, outVal);\n'
        ' }\n'
        ' return false;\n'
        '}\n'
        '- (void)initLimits {\n'
        ' if (!gDevice) return;\n'
        ' Class mtlBase = objc_getClass("_MTLDevice");\n'
        ' Ivar ivar = mtlBase ? class_getInstanceVariable(mtlBase, "_limits") : nullptr;\n'
        ' if (!ivar) return;\n'
        ' const char *enc = ivar_getTypeEncoding(ivar);\n'
        ' const ptrdiff_t ivOff = ivar_getOffset(ivar);\n'
        ' const size_t instSz = class_getInstanceSize(mtlBase);\n'
        ' if (!enc || ivOff <= 0 || (size_t)ivOff >= instSz) return;\n'
        ' uint8_t *dst = reinterpret_cast<uint8_t *>((__bridge void *)self) + ivOff;\n'
        ' size_t computed = 0;\n'
        ' const unsigned filled = k70_mtl_populate_limits_from_encoding(enc, dst, instSz - (size_t)ivOff, k70QueryMeasuredLimit, nullptr, &computed);\n'
        ' static bool loggedOnce;\n'
        ' if (!loggedOnce) {\n'
        '  loggedOnce = true;\n'
        '  uint64_t w2d = 0, h2d = 0;\n'
        '  nmb_device_answer(gDevice, "maxTextureWidth2D", 0, &w2d);\n'
        '  nmb_device_answer(gDevice, "maxTextureHeight2D", 0, &h2d);\n'
        '  const char *pn = getprogname();\n'
        '  if (!filled || (pn && (!strcmp(pn, "Photos") || !strcmp(pn, "MobileSlideShow")))) {\n'
        '   os_log_error(OS_LOG_DEFAULT, "k70-metal-limits: proc=%s filled=%u sz=%zu off=%td max2D=%llux%llu", pn ? pn : "?", filled, computed, ivOff, (unsigned long long)w2d, (unsigned long long)h2d);\n'
        '  }\n'
        ' }\n'
        '}',
        'NBDevice initLimits measured _limits population',
    )
    ftext = replace_once(
        ftext,
        ' gDeviceObject=[cls new];',
        ' gDeviceObject=[cls new];\n'
        ' if(gDeviceObject)((void (*)(id,SEL))objc_msgSend)(gDeviceObject,sel_registerName("initLimits"));',
        'native_bridge_metal_open eager initLimits',
    )
    old_scope = 'if(scope&~(MTLBarrierScopeBuffers|MTLBarrierScopeTextures|MTLBarrierScopeRenderTargets))'
    if old_scope in ftext:
        ftext = ftext.replace(old_scope, 'if(scope&~(MTLBarrierScopeBuffers|MTLBarrierScopeTextures|(MTLBarrierScope)(1UL<<2)))', 1)
    ftext = replace_once(
        ftext,
        '@property(nonatomic,getter=isRequired) BOOL required;\n@end\n@implementation NBFunctionConstant\n@end',
        '@property(nonatomic) BOOL required;\n@end\n@implementation NBFunctionConstant\n-(BOOL)isRequired {return _required;}\n@end',
        'NBFunctionConstant isRequired',
    )
    ftext = replace_once(
        ftext,
        '- (MTLPatchType)patchType {return _handle?(MTLPatchType)nmb_function_patch_type(_handle):MTLPatchTypeNone;}\n'
        '- (NSInteger)patchControlPointCount {return _handle?(NSInteger)nmb_function_patch_control_point_count(_handle):0;}\n'
        '@end',
        '- (MTLPatchType)patchType {return _handle?(MTLPatchType)nmb_function_patch_type(_handle):MTLPatchTypeNone;}\n'
        '- (NSInteger)patchControlPointCount {return _handle?(NSInteger)nmb_function_patch_control_point_count(_handle):0;}\n'
        '- (id)returnType {\n'
        ' static id unknown;\n'
        ' static dispatch_once_t once;\n'
        ' dispatch_once(&once,^{unknown=[NSClassFromString(@"NBFunctionUnknownReturnType") new];});\n'
        ' return unknown;\n'
        '}\n'
        '@end\n'
        '@interface NBFunctionUnknownReturnType : MTLType\n'
        '@end\n'
        '@implementation NBFunctionUnknownReturnType\n'
        '- (MTLDataType)dataType {return (MTLDataType)0xffff;}\n'
        '@end',
        'NBFunctionUnknownReturnType',
    )
    ftext = replace_once(
        ftext,
        'static bool isRenderServer() {static const bool renderServer=!strcmp(getprogname(),"backboardd");return renderServer;}',
        'static bool isRenderServer() {static const bool renderServer=!strcmp(getprogname(),"backboardd");return renderServer;}\n'
        'static bool k70NeedsXr10Remap() {\n'
        ' static const bool needed = []() {\n'
        '  const char *p = getprogname();\n'
        '  return p && (strstr(p, "Weather") != nullptr || strstr(p, "weather") != nullptr);\n'
        ' }();\n'
        ' return needed;\n'
        '}',
        'k70NeedsXr10Remap',
    )
    ftext = replace_once(
        ftext,
        '- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)d {\n'
        ' NmbTextureDescriptor descriptor;if(!textureDescriptor(d,&descriptor))return nil;',
        '- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)d {\n'
        ' NmbTextureDescriptor descriptor;if(!textureDescriptor(d,&descriptor))return nil;\n'
        ' if(k70NeedsXr10Remap() && descriptor.format>=552 && descriptor.format<=555)descriptor.format=MTLPixelFormatRGBA16Float;',
        'XR10 texture remap',
    )
    ftext = replace_once(
        ftext,
        '  p->colors[i]={(uint64_t)a.pixelFormat,(uint64_t)a.writeMask,',
        '  uint64_t k70Pf=(uint64_t)a.pixelFormat;\n'
        '  if(k70NeedsXr10Remap() && k70Pf>=552 && k70Pf<=555)k70Pf=MTLPixelFormatRGBA16Float;\n'
        '  p->colors[i]={k70Pf,(uint64_t)a.writeMask,',
        'XR10 pipeline color remap',
    )
    old_nbwb = (
        '- (id<MTLBuffer>)newBufferWithBytes:(const void *)bytes length:(NSUInteger)length options:(MTLResourceOptions)options {\n'
        ' if(!bytes)return nil;\n'
        ' NmbBuffer *handle=nmb_buffer_new(gDevice,length,options,bytes);\n'
    )
    new_nbwb = (
        '- (id<MTLBuffer>)newBufferWithBytes:(const void *)bytes length:(NSUInteger)length options:(MTLResourceOptions)options {\n'
        ' if(!bytes)return nil;\n'
        ' if(length && (options&MTLResourceStorageModeMask)==MTLResourceStorageModeShared) {\n'
        '  NmbBuffer *k70Handle=nmb_buffer_new(gDevice,length,options,nullptr);\n'
        '  void *k70Dst=k70Handle?nmb_buffer_contents(k70Handle):nullptr;\n'
        '  if(k70Dst && nmb_buffer_length(k70Handle)>=length) {\n'
        '   memcpy(k70Dst,bytes,length);\n'
        '   NBBuffer *buffer=[NBBuffer new];buffer.handle=k70Handle;buffer.options=options;return (id<MTLBuffer>)buffer;\n'
        '  }\n'
        '  if(k70Handle)nmb_buffer_release(k70Handle);\n'
        ' }\n'
        ' NmbBuffer *handle=nmb_buffer_new(gDevice,length,options,bytes);\n'
    )
    ftext = replace_once(ftext, old_nbwb, new_nbwb, 'newBufferWithBytes Shared memcpy')
    # Reject ImageIO HDR Metal library & binary archive so Files/Photos cleanly use ImageIO SIMD CPU fallback
    ftext = replace_once(
        ftext,
        '- (id<MTLLibrary>)newLibraryWithFile:(NSString *)path error:(NSError **)error {\n'
        ' NSData *bytes=path?[NSData dataWithContentsOfFile:path options:NSDataReadingMappedIfSafe error:error]:nil;',
        '- (id<MTLLibrary>)newLibraryWithFile:(NSString *)path error:(NSError **)error {\n'
        ' if(path && [path containsString:@"/ImageIO.framework/"]){if(error)*error=nbError(@"ImageIO HDR Metal disabled on AdrenoMetal");return nil;}\n'
        ' NSData *bytes=path?[NSData dataWithContentsOfFile:path options:NSDataReadingMappedIfSafe error:error]:nil;',
        'ImageIO newLibraryWithFile reject',
    )
    ftext = replace_once(
        ftext,
        '- (id<MTLBinaryArchive>)newBinaryArchiveWithDescriptor:(MTLBinaryArchiveDescriptor *)d error:(NSError **)error {\n'
        ' if(d.url && !d.url.isFileURL){if(error)*error=nbError(@"a file URL is required");return nil;}',
        '- (id<MTLBinaryArchive>)newBinaryArchiveWithDescriptor:(MTLBinaryArchiveDescriptor *)d error:(NSError **)error {\n'
        ' if(d.url && !d.url.isFileURL){if(error)*error=nbError(@"a file URL is required");return nil;}\n'
        ' if(d.url && d.url.path && [d.url.path containsString:@"/ImageIO.framework/"]){if(error)*error=nbError(@"ImageIO HDR Metal disabled on AdrenoMetal");return nil;}',
        'ImageIO newBinaryArchiveWithDescriptor reject',
    )
    fe.write_text(ftext)

    # 3. NativeAdrenoMetalPlugin.mm: remove J820AP hardcoded QuartzCore addresses, add dynamic V57AP fb-bgra scanner, select AGXAccelerator
    pl = unixnu / 'drivers/AdrenoMetal/NativeAdrenoMetalPlugin.mm'
    ptext = pl.read_text()
    ptext = replace_once(
        ptext,
        '#include <dlfcn.h>',
        '#include <dlfcn.h>\n#include <mach-o/loader.h>',
        'NativeAdrenoMetalPlugin <mach-o/loader.h>',
    )
    k70_bgra_helper = r'''static bool k70HasFourCC(const uint32_t *insns, size_t lo, size_t hi, uint32_t fourcc) {
    const uint32_t lo16 = fourcc & 0xffffu, hi16 = (fourcc >> 16) & 0xffffu;
    const uint32_t movzLo = 0x52800000u | (lo16 << 5), movkHi = 0x72a00000u | (hi16 << 5);
    const uint32_t movzHi = 0x52a00000u | (hi16 << 5), movkLo = 0x72800000u | (lo16 << 5);
    for (size_t i = lo; i + 1 < hi; ++i) {
        const uint32_t a = insns[i], b = insns[i + 1];
        const uint32_t rd = a & 31u;
        if ((a & 0xffffffe0u) == movzLo && (b & 0xffffffe0u) == movkHi && (b & 31u) == rd) return true;
        if ((a & 0xffffffe0u) == movzHi && (b & 0xffffffe0u) == movkLo && (b & 31u) == rd) return true;
        if (i + 2 < hi) {
            const uint32_t c = insns[i + 2];
            if ((a & 0xffffffe0u) == movzLo && (c & 0xffffffe0u) == movkHi && (c & 31u) == rd) return true;
            if ((a & 0xffffffe0u) == movzHi && (c & 0xffffffe0u) == movkLo && (c & 31u) == rd) return true;
        }
    }
    return false;
}
static unsigned patchK70FramebufferBranch(Gpu &gpu, void *caStartSym) {
    if (!caStartSym) return 0x6E40;
#if __has_feature(ptrauth_calls)
    void *rawSym = ptrauth_strip(caStartSym, ptrauth_key_function_pointer);
#else
    void *rawSym = caStartSym;
#endif
    Dl_info dli = {};
    if (!dladdr(rawSym, &dli) || !dli.dli_fbase) return 0x6E40;
    const auto *mh = reinterpret_cast<const struct mach_header_64 *>(dli.dli_fbase);
    if (mh->magic != MH_MAGIC_64) return 0x6E40;
    const uint8_t *cmdPtr = reinterpret_cast<const uint8_t *>(mh + 1);
    intptr_t slide = 0;
    uintptr_t textStart = 0;
    size_t textSize = 0;
    for (uint32_t c = 0; c < mh->ncmds; ++c) {
        const auto *lc = reinterpret_cast<const struct load_command *>(cmdPtr);
        if (lc->cmd == LC_SEGMENT_64) {
            const auto *seg = reinterpret_cast<const struct segment_command_64 *>(lc);
            if (!strncmp(seg->segname, "__TEXT", 16)) {
                slide = reinterpret_cast<intptr_t>(mh) - static_cast<intptr_t>(seg->vmaddr);
                const auto *secs = reinterpret_cast<const struct section_64 *>(seg + 1);
                for (uint32_t s = 0; s < seg->nsects; ++s) {
                    if (!strncmp(secs[s].sectname, "__text", 16)) {
                        textStart = static_cast<uintptr_t>(static_cast<intptr_t>(secs[s].addr) + slide);
                        textSize = static_cast<size_t>(secs[s].size);
                        break;
                    }
                }
                break;
            }
        }
        cmdPtr += lc->cmdsize;
    }
    const uintptr_t symAddr = reinterpret_cast<uintptr_t>(rawSym);
    if (!textStart || textSize < 4096 || symAddr < textStart || symAddr >= textStart + textSize) return 0x6E40;
    const auto *insns = reinterpret_cast<const uint32_t *>(textStart);
    const size_t count = textSize / 4;
    uintptr_t foundSite = 0;
    uint32_t foundWord = 0;
    unsigned foundCount = 0;
    auto scan = [&](bool strict) {
        foundSite = 0; foundWord = 0; foundCount = 0;
        for (size_t i = 8; i + 8 < count; ++i) {
            const uint32_t w = insns[i];
            if (strict) {
                if (w != 0x37000608u) continue;
            } else {
                if ((w & 0xfff80000u) != 0x37000000u) continue;
                const uint32_t imm14 = (w >> 5) & 0x3fffu;
                if (imm14 == 0 || imm14 >= 0x100u) continue;
            }
            const uint32_t rt = w & 31u;
            bool hasLdrb = false;
            for (size_t back = 1; back <= 6 && !hasLdrb; ++back) {
                const uint32_t p = insns[i - back];
                if ((p & 0xffc0001fu) == (0x39400000u | rt)) {
                    const uint32_t rn = (p >> 5) & 31u;
                    for (size_t b2 = back + 1; b2 <= back + 8 && b2 <= i; ++b2) {
                        const uint32_t q = insns[i - b2];
                        if ((q & 0x9f00001fu) == (0x90000000u | rn)) { hasLdrb = true; break; }
                    }
                }
            }
            if (!hasLdrb) continue;
            const size_t lo = i > 256 ? i - 256 : 0;
            const size_t hi = (i + 256 < count) ? i + 256 : count;
            if (!k70HasFourCC(insns, lo, hi, 0x52476841u)) continue;
            if (!k70HasFourCC(insns, lo, hi, 0x42475241u) && !k70HasFourCC(insns, lo, hi, 0x26424741u)) continue;
            foundSite = textStart + i * 4;
            foundWord = w;
            ++foundCount;
        }
    };
    scan(true);
    if (foundCount != 1) scan(false);
    if (foundCount != 1) return 0x6E41;
    if (foundWord == 0xd503201fu) return 0x6E42;
    const vm_address_t page = foundSite & ~(uintptr_t)(vm_page_size - 1);
    if (vm_protect(mach_task_self(), page, vm_page_size, FALSE, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) != KERN_SUCCESS) return 0x6E51;
    const uint32_t nop = 0xd503201fu;
    const bool wrote = vm_write(mach_task_self(), foundSite, (vm_offset_t)&nop, sizeof nop) == KERN_SUCCESS;
    const bool restored = vm_protect(mach_task_self(), page, vm_page_size, FALSE, VM_PROT_READ | VM_PROT_EXECUTE) == KERN_SUCCESS;
    sys_icache_invalidate((void *)foundSite, sizeof nop);
    if (!wrote) return 0x6E52;
    if (!restored) return 0x6E53;
    const uint64_t unslid = static_cast<uint64_t>(static_cast<intptr_t>(foundSite) - slide);
    char msg[64];
    snprintf(msg, sizeof msg, "BGRA %llx %08x", (unsigned long long)unslid, foundWord);
    (void)gpu; (void)msg;
    return 0x6E42;
}
'''
    ptext = replace_once(
        ptext,
        'static unsigned patchFramebufferBranch(uintptr_t slide) {',
        k70_bgra_helper + '[[maybe_unused]] static unsigned patchFramebufferBranch(uintptr_t slide) {',
        'patchFramebufferBranch anchor',
    )
    ptext = replace_once(
        ptext,
        'static bool readTask(uintptr_t address, void *out, size_t size) {',
        '[[maybe_unused]] static bool readTask(uintptr_t address, void *out, size_t size) {',
        'readTask unused guard',
    )
    ptext = replace_once(
        ptext,
        'static bool writeTask(uintptr_t address, const void *data, size_t size) {',
        '[[maybe_unused]] static bool writeTask(uintptr_t address, const void *data, size_t size) {',
        'writeTask unused guard',
    )
    ptext = replace_once(
        ptext,
        '        if (strcmp(getprogname(), "backboardd") != 0) return device = clientDevice(port);',
        '        setenv("TU_DARWIN_SERVICE", "AGXAccelerator", 1);\n'
        '        if (strcmp(getprogname(), "backboardd") != 0) return device = clientDevice(port);',
        'TU_DARWIN_SERVICE selection',
    )
    old_j820 = (
        '        if (void *start = dlsym(RTLD_DEFAULT, "CARenderServerStart")) {\n'
        '            const uintptr_t slide = (uintptr_t)ptrauth_strip(start, ptrauth_key_function_pointer) - 0x1846dce88;'
    )
    end_j820 = (
        '                pthread_detach(reader);\n'
        '        }\n'
        '#endif'
    )
    sidx = ptext.index(old_j820)
    eidx = ptext.index(end_j820, sidx) + len(end_j820)
    new_v57 = (
        '        if (!strcmp(getprogname(), "backboardd") && (bootArgSet("fb-bgra=1") || bootArgSet("sheng-fb-bgra=1"))) {\n'
        '            if (void *start = dlsym(RTLD_DEFAULT, "CARenderServerStart"))\n'
        '                gpu->mark(patchK70FramebufferBranch(*gpu, start));\n'
        '        }\n'
        '#endif'
    )
    ptext = ptext[:sidx] + new_v57 + ptext[eidx:]
    ptext += r'''
// K70 V57AP runtime compatibility hooks (Photos/Files HDRImageConverter_Metal + Weather CAMetalLayer XR10)
#include <objc/runtime.h>
static void (*k70OrigMetalLayerSetPF)(id, SEL, NSUInteger);
static void k70MetalLayerSetPF(id self, SEL cmd, NSUInteger pf) {
    if (pf >= 552 && pf <= 555) pf = 115;
    k70OrigMetalLayerSetPF(self, cmd, pf);
}
static void k70HookMetalLayer(void) {
    if (k70OrigMetalLayerSetPF) return;
    Class cls = objc_getClass("CAMetalLayer");
    if (!cls) return;
    Method m = class_getInstanceMethod(cls, sel_registerName("setPixelFormat:"));
    if (m && method_getNumberOfArguments(m) == 3) {
        k70OrigMetalLayerSetPF = (void (*)(id, SEL, NSUInteger))method_setImplementation(m, (IMP)k70MetalLayerSetPF);
    }
}
static id (*k70OrigHdrMetalCtxInit)(id, SEL);
static id k70HdrMetalCtxInit(id self, SEL cmd) {
    (void)cmd;
    if (self) CFRelease((__bridge CFTypeRef)self);
    return nil;
}
static void k70HookImageIOHdr(void) {
    if (k70OrigHdrMetalCtxInit) return;
    Class cls = objc_getClass("HDRMetalContext");
    if (!cls) return;
    Method m = class_getInstanceMethod(cls, sel_registerName("init"));
    if (m && method_getNumberOfArguments(m) == 2) {
        k70OrigHdrMetalCtxInit = (id (*)(id, SEL))method_setImplementation(m, (IMP)k70HdrMetalCtxInit);
    }
}
__attribute__((constructor)) static void k70InstallMetalCompatHooks(void) {
    k70HookMetalLayer();
    k70HookImageIOHdr();
    for (int i = 1; i <= 5; ++i) {
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)i * 500 * NSEC_PER_MSEC),
                       dispatch_get_main_queue(), ^{ k70HookMetalLayer(); k70HookImageIOHdr(); });
    }
}
'''
    pl.write_text(ptext)


def main():
    os.umask(0o077)
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tag', default='m2', help='Output addon tag (e.g. m2, m4, m5, m6, full)')
    ap.add_argument('--include-vpu', action='store_true', default=True)
    ap.add_argument('--no-vpu', action='store_true', default=False,
                    help='Skip packaging vpu30_4v.mbn (VPU firmware not extracted; K70VideoProbe falls back harmlessly)')
    ap.add_argument('--wifi-dir', type=Path, default=None, help='Prebuilt Wi-Fi userspace dir (bin/etc/daemons/firmware/report.json)')
    ap.add_argument('--bt-dir', type=Path, default=None, help='Prebuilt Bluetooth userspace dir (userland/{bin,lib}, firmware/qca, report.json)')
    ap.add_argument('--audio-dir', type=Path, default=None, help='Prebuilt ShengAudio.driver output dir')
    ap.add_argument('--bt-audio-plugin', type=Path, default=None, help='Extracted stock BTAudioHALPlugin.driver dir')
    ap.add_argument('--camera-dir', type=Path, default=None, help='Prebuilt ISP.mediacapture output dir')
    ap.add_argument('--akd-mobile-tmp',action='store_true',help='Only set TMPDIR for the verified mobile akd job')
    ap.add_argument('--launchd-plist', type=Path, default=None, help='Extracted stock System/Library/xpc/launchd.plist')
    ap.add_argument('--extra-dir', action='append', nargs=2, metavar=('PREFIX', 'LOCAL_DIR'), default=[],
                    help='Additional (addon_prefix, local_dir) pairs to append via addon-add-dir.py')
    args = ap.parse_args()
    include_vpu = bool(args.include_vpu and not args.no_vpu)

    base_work = ROOT / 'build/vermeer-v57ap/full-bringup/gpu-addon-work'
    r2 = args.tag.startswith('r2-')
    work = base_work / args.tag if r2 else base_work
    work.mkdir(parents=True, exist_ok=True)
    priv_unixnu = work / 'UniXNU'
    if r2 and (work / f'k70-{args.tag}.gpuaddon').exists():
        raise SystemExit('Choose a fresh addon tag')
    pinned_plugin=args.tag.startswith('r2-20261216-1149-')
    stage_private_unixnu(priv_unixnu)
    if pinned_plugin:
        if args.camera_dir is not None:
            cdir_chk = args.camera_dir.resolve()
            creport_chk = json.loads((cdir_chk / 'report.json').read_text())
            isp_bin = (cdir_chk / 'MediaCapture/ISP.mediacapture').read_bytes()
            if (creport_chk.get('real_frame_only') is not True
                    or b'K70CameraLive-REAL-ONLY' not in isp_bin
                    or any(m in isp_bin for m in (b'Front-WHITE', b'Back-BLUE', b'Front=WHITE', b'Back=BLUE', b'fuxi_camera_fill_'))):
                raise SystemExit('legacy camera refused')
            print('Verified real-frame-only ISP.mediacapture', sha256_file(cdir_chk / 'MediaCapture/ISP.mediacapture'), flush=True)
        src=base_work/'r2-20261216-1044-c/UniXNU/build/adreno-metal-plugin27'
        plugin_dir=priv_unixnu/'build/adreno-metal-plugin27'
        shutil.copytree(src,plugin_dir,symlinks=True)
        for key,pin in {
            'NativeAdrenoMetal':'77df86621857202e34d697086dee764ec88f89fb76e29a6469cc7800ee92e68f',
            'libvulkan_freedreno.dylib':'c57ecbd4c6d4c24f11386b52d2ddf6db51857a24fb7d3240a2053cf7e08bc9f4'
        }.items():
            member=plugin_dir/'NativeAdrenoMetal.bundle'/key
            if member.is_symlink() or sha256_file(member)!=pin:
                raise SystemExit('plugin changed')
            subprocess.run(['codesign','--verify','--strict',member],check=True)
            print('Verified pinned binary',key,pin,flush=True)
    elif r2:
        if args.camera_dir is not None:
            raise SystemExit("Diagnostic profile excludes legacy color generator")
        cache = priv_unixnu / '.cache'
        cache.mkdir(exist_ok=True)
        for part in ('mesa-work','gpu-reference'):
            if not (cache / part).exists():
                subprocess.run(['cp','-cR',base_work/'UniXNU/.cache'/part,cache/part],check=True)
        pin = priv_unixnu / 'scripts/data/adreno-compiler-inputs.json'
        pins = json.loads(pin.read_text())
        patch = 'patches/mesa/k70-turnip-first-reserve.patch'
        src_patch = Path(__file__).with_name(Path(patch).name)
        if patch not in pins['patches']:
            shutil.copy2(src_patch,priv_unixnu / patch)
            subprocess.run(['git','-C',cache/'mesa-work','apply',priv_unixnu / patch],check=True)
            pins['patches'].append(patch)
            pin.write_text(json.dumps(pins,indent=2))
        elif src_patch.read_bytes() != (priv_unixnu / patch).read_bytes():
            raise SystemExit('Changed patch, use new build directory')
    trust_scratch = work / 'trust-scratch'
    trust_scratch.mkdir(parents=True, exist_ok=True)
    trust_bytes, trust_entries = trust_bundle(trust_scratch)
    apple_trust = work / 'apple-static.trustcache'
    apple_trust.write_bytes(trust_bytes)
    print(f'Apple base trustcache ready ({len(trust_bytes)} B, entries={trust_entries})', flush=True)

    # Ensure cargo / bison / flex / llvm@22 / homebrew are on PATH inside this process for build_plugin()
    cargo_bin = str(Path.home() / '.cargo/bin')
    bison_bin = '/opt/homebrew/opt/bison/bin'
    flex_bin = '/opt/homebrew/opt/flex/bin'
    llvm_bin = '/opt/homebrew/opt/llvm@22/bin'
    hb_bin = '/opt/homebrew/bin'
    os.environ['PATH'] = f'{bison_bin}:{flex_bin}:{cargo_bin}:{llvm_bin}:{hb_bin}:' + os.environ.get('PATH', '')

    runtime_script = priv_unixnu / 'scripts/build-boot-runtime.py'
    spec = importlib.util.spec_from_file_location('k70_build_boot_runtime', runtime_script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    if not pinned_plugin: print('Building isolated arm64e iOS 27 Turnip + NativeAdrenoMetal.bundle...', flush=True)
    if not pinned_plugin: plugin_dir = mod.build_plugin('ios27')
    print(f'PASS selected plugin: {plugin_dir}', flush=True)

    out_addon = work / f'k70-{args.tag}.gpuaddon'
    out_trust = work / f'k70-{args.tag}-owner.trustcache'

    with tempfile.TemporaryDirectory(prefix='k70-addon-', dir=work) as td:
        tmp = Path(td)
        cand_addon = tmp / 'gpuaddon-base.bin'
        subprocess.run(
            [sys.executable, str(priv_unixnu / 'scripts/make-gpu-addon.py'), '--publish', '--no-daemon', str(cand_addon)],
            cwd=priv_unixnu,
            env=dict(os.environ, ADRENO_PLUGIN_DIR=str(plugin_dir)),
            check=True,
        )

        extra_pairs = []
        system_bundles = ()
        bt_job_overrides = None
        wifi_cache_report = None

        if include_vpu:
            vpu_fw = ROOT / 'build/vermeer-v57ap/full-bringup/fw/vpu/vpu30_4v.mbn'
            if not vpu_fw.is_file():
                raise SystemExit(f'Missing K70 ODM OEM-signed VPU firmware: {vpu_fw}')
            vpu_stage = tmp / 'vpu-fw'
            vpu_stage.mkdir(parents=True)
            shutil.copy2(vpu_fw, vpu_stage / 'vpu30_4v.mbn')
            extra_pairs += ['firmware/qcom/sm8550/vermeer', str(vpu_stage)]

        if args.audio_dir is not None:
            adir = args.audio_dir.resolve()
            extra_pairs += ['audio/ShengAudio.driver', str(adir / 'ShengAudio.driver')]
            if args.bt_audio_plugin is not None:
                extra_pairs += ['audio/BTAudioHALPlugin.driver', str(args.bt_audio_plugin.resolve())]
                system_bundles = ('BTAudioHALPlugin.driver',)

        if args.camera_dir is not None:
            cdir = args.camera_dir.resolve()
            creport = json.loads((cdir / 'report.json').read_text())
            for prefix, rel in creport.get('directories', {}).items():
                extra_pairs += [prefix, str(cdir / rel)]

        if args.bt_dir is not None:
            bdir = args.bt_dir.resolve()
            breport = json.loads((bdir / 'report.json').read_text())
            for prefix, rel in breport['directories'].items():
                extra_pairs += [prefix, str(bdir / rel)]
            bt_job_overrides = breport.get('launchd_job_overrides')

        if args.wifi_dir is not None:
            wdir = args.wifi_dir.resolve()
            wreport = json.loads((wdir / 'report.json').read_text())
            extra_pairs += [
                'wifi-bin', str(wdir / 'bin'),
                'etc/wifi', str(wdir / 'etc/wifi'),
                wreport.get('daemons_prefix', 'daemons'), str(wdir / 'daemons'),
            ]
            if wreport.get('firmware_prefix'):
                extra_pairs += [wreport['firmware_prefix'], str(wdir / 'firmware')]

        need_launchd = (args.wifi_dir is not None) or bool(bt_job_overrides) or (args.camera_dir is not None)
        if need_launchd:
            if args.launchd_plist is None or not args.launchd_plist.is_file():
                raise SystemExit('--launchd-plist is required when bundling Wi-Fi, Bluetooth, or Camera')
            daemons_src = (args.wifi_dir.resolve() / 'daemons') if args.wifi_dir is not None else (tmp / 'empty-daemons')
            daemons_src.mkdir(parents=True, exist_ok=True)
            xpc_out = tmp / 'xpc/launchd.plist'
            launchd_job_env = {
                'com.apple.iconservices.iconservicesagent': {
                    'FORCE_SOFTWARE_RENDERER': '0',
                    'CI_ENABLE_METAL_GPU': '0',
                },
            }
            if args.camera_dir is not None:
                launchd_job_env['com.apple.cameracaptured'] = {
                    'CI_ENABLE_METAL_GPU': '0',
                    'CI_SKIP_PREWARMING_SDOF_RENDERING': '1',
                }
            if args.akd_mobile_tmp:
                import plistlib as cacheplist
                jobs=cacheplist.loads(args.launchd_plist.read_bytes())['LaunchDaemons']
                job=jobs['/System/Library/LaunchDaemons/com.apple.akd.plist']
                if job.get('Label')!='com.apple.akd' or job.get('UserName')!='mobile' or 'TMPDIR' in job.get('EnvironmentVariables',{}):
                    raise SystemExit('Unexpected AuthKit daemon cache')
                launchd_job_env['com.apple.akd']={'TMPDIR':'/private/var/mobile/tmp/'}
            wifi_cache_report = mod.merge_launchd_cache(
                args.launchd_plist.resolve(), daemons_src, xpc_out,
                launchd_job_env, bt_job_overrides,
            )
            wifi_cache_report.update(mod.sign_launchd_cache(xpc_out))
            extra_pairs += ['xpc', str(xpc_out.parent)]

        for prefix, local_dir in args.extra_dir:
            extra_pairs += [prefix, str(Path(local_dir).resolve())]

        if extra_pairs:
            cand_final = tmp / 'gpuaddon-final.bin'
            subprocess.run(
                [sys.executable, str(priv_unixnu / 'scripts/addon-add-dir.py'),
                 str(cand_addon), str(cand_final), *extra_pairs],
                cwd=priv_unixnu,
                check=True,
            )
            cand_addon = cand_final

        hashes = mod.addon_hashes(cand_addon, tmp / 'addon-verify', system_bundles=system_bundles)
        if not hashes:
            raise SystemExit('No verified executable CDHashes extracted from GPU addon')

        cand_trust = tmp / 'owner-trust.bundle'
        subprocess.run(
            [sys.executable, str(priv_unixnu / 'scripts/trust-append-module.py'),
             str(apple_trust), str(cand_trust), *hashes],
            cwd=priv_unixnu,
            check=True,
        )
        shutil.copy2(cand_addon, out_addon)
        shutil.copy2(cand_trust, out_trust)

    report = dict(
        tag=args.tag,
        plugin_dir=str(plugin_dir.relative_to(ROOT)),
        gpu_addon=str(out_addon.relative_to(ROOT)),
        gpu_addon_bytes=out_addon.stat().st_size,
        gpu_addon_sha256=sha256_file(out_addon),
        owner_trust=str(out_trust.relative_to(ROOT)),
        owner_trust_bytes=out_trust.stat().st_size,
        owner_trust_sha256=sha256_file(out_trust),
        cdhashes=hashes,
        include_vpu=include_vpu,
        no_vpu=bool(args.no_vpu),
    )
    report_path = work / f'k70-{args.tag}-addon.json'
    report_path.write_text(json.dumps(report, indent=2) + '\n')
    print(f"PASS K70 {args.tag} GPU addon: {out_addon.name} ({report['gpu_addon_bytes']} B, "
          f"sha256={report['gpu_addon_sha256'][:16]}..., trust={len(hashes)} CDHashes)", flush=True)


if __name__ == '__main__':
    main()
