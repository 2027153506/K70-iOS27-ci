"""Build unified production addon r2-20261216-1149-camlive1400 on /Volumes/data2:
- Patched arm64e NativeAdrenoMetal.bundle (from adreno-plugin-cam14):
  * Fixes permanent 10-frame preview freeze (BWPixelBufferPool.m:655 err=-6689) caused by
    NBTexture countUse pinning IOSurfaceUseCount on QuartzCore-cached 2-plane CAImageQueue
    surfaces in backboardd. Moves planar (>=2 planes) use-counting to per-NBCommandBuffer
    execution while keeping 1-plane UI/CAMetalLayer surfaces 100% bit-identical.
- Real-frame-only ISP.mediacapture v12:
  1. Upgrades to K70CameraClientV5.h / K70CameraDemosaicV5.h:
     - ARM64 NEON full-res 3-line bilinear Bayer demosaic + NEON RGB->YUV (6-core, ~11.9 ms host).
     - Physical radial barrel undistortion (LDC k1=-0.18, k2=+0.02, zero black borders) for
       Redmi K70's 120-deg IMX355 ultra-wide lens.
     - Real digital zoom (ZoomFactor 1.0x..16.0x) with active-ROI demosaic pruning and matching
       FinalCropRect metadata (zero double-zoom).
     - Frees 12 MB intermediate YUV cache on stream stop (0 bytes retained when Camera closes).
  2. Fixes TotalSensorCropRect 4224x3024 vs 4032x3024 (4.8% aspect mismatch) to exact centered 4:3.
  3. Clamps BWMemoryPool preallocation to 48 MiB (useOptimized=NO, maxSysMem=NO) and skips
     _maximizeAvailableSystemMemory Model Manager stall, eliminating 502-635 MB InactiveHard 150 MB
     Jetsam kills and slow cold-start black screen on Camera launch.
  4. Adds read-only observer telemetry on BWFigVideoCaptureDevice setZoomFactor:continueExistingRamp:
     and ZoomFactor stream property updates.
- Reuses verified Apple ID / iCloud / App Store runtime v5 (appleid-1000).
- Reuses verified V57AP UniXNUAppSync 24A446 adapter (appsync-1200).
- Stages 100% on /Volumes/data2 (0 MB on /Volumes/data)."""
from pathlib import Path
import hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys, tempfile, zlib

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'ports/vermeer-v57ap-full/scripts'))
import build_k70_camera_hal as hal
sys.path.insert(0, str(D))
import build_live120cam4_addon as cam4
import build_live120cam13_addon as cam13
from vermeer_payload import trust_bundle

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive1400'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

CAM14_RUNTIME_HOOKS_CODE = r'''
static IMP gK70OrigMpEnsureSync = NULL;
static IMP gK70OrigMpEnsureAsync = NULL;
static IMP gK70OrigDevSetZoom = NULL;
static volatile int gK70MpHooked = 0;
static volatile int gK70DevZoomHooked = 0;
static volatile uint32_t gK70MpLogCount = 0;
static volatile uint32_t gK70DevZoomLogCount = 0;
static const uint64_t kK70MemoryPoolCapBytes = 48ULL * 1024ULL * 1024ULL;

static bool k70_arg_is_uint_encoding(const char *enc) {
    if (!enc || !enc[0]) return false;
    switch (enc[0]) {
        case 'Q': case 'q': case 'L': case 'l': case 'I': case 'i':
            return true;
        default:
            return false;
    }
}

static void k70_mp_noop_void(id self, SEL _cmd) {
    (void)self; (void)_cmd;
}

static intptr_t k70_mp_ensure_sync(id self, SEL _cmd, uint64_t size, BOOL maxSys, BOOL useOpt) {
    uint64_t origSize = size;
    if (size > kK70MemoryPoolCapBytes) size = kK70MemoryPoolCapBytes;
    uint32_t n = __atomic_add_fetch(&gK70MpLogCount, 1u, __ATOMIC_RELAXED);
    if (n <= 8u) {
        fuxi_cam_log("BWMemoryPool clamp sync#%u %llu->%llu MB (maxSys %d->0 opt %d->0)",
                     n, (unsigned long long)(origSize >> 20), (unsigned long long)(size >> 20),
                     (int)maxSys, (int)useOpt);
    }
    if (gK70OrigMpEnsureSync) {
        return ((intptr_t (*)(id, SEL, uint64_t, BOOL, BOOL))gK70OrigMpEnsureSync)(self, _cmd, size, NO, NO);
    }
    return 0;
}

static intptr_t k70_mp_ensure_async(id self, SEL _cmd, uint64_t size, BOOL maxSys, BOOL useOpt, id bundleId) {
    uint64_t origSize = size;
    if (size > kK70MemoryPoolCapBytes) size = kK70MemoryPoolCapBytes;
    uint32_t n = __atomic_add_fetch(&gK70MpLogCount, 1u, __ATOMIC_RELAXED);
    if (n <= 8u) {
        const char *bid = ([bundleId isKindOfClass:NSString.class]) ? ((NSString *)bundleId).UTF8String : "-";
        fuxi_cam_log("BWMemoryPool clamp async#%u %llu->%llu MB (maxSys %d->0 opt %d->0 client=%s)",
                     n, (unsigned long long)(origSize >> 20), (unsigned long long)(size >> 20),
                     (int)maxSys, (int)useOpt, bid ?: "-");
    }
    if (gK70OrigMpEnsureAsync) {
        return ((intptr_t (*)(id, SEL, uint64_t, BOOL, BOOL, id))gK70OrigMpEnsureAsync)(self, _cmd, size, NO, NO, bundleId);
    }
    return 0;
}

static void k70_dev_set_zoom_observer(id self, SEL _cmd, float z, BOOL cont) {
    uint32_t n = __atomic_add_fetch(&gK70DevZoomLogCount, 1u, __ATOMIC_RELAXED);
    if (n <= 30u) {
        fuxi_cam_log("BWFigVideoCaptureDevice setZoomFactor:%.3f cont=%d (#%u)", (double)z, (int)cont, n);
    }
    if (gK70OrigDevSetZoom) {
        ((void (*)(id, SEL, float, BOOL))gK70OrigDevSetZoom)(self, _cmd, z, cont);
    }
}

static void k70_install_cam14_cmcapture_hooks(void) {
    if (!__atomic_load_n(&gK70MpHooked, __ATOMIC_ACQUIRE)) {
        Class mp = objc_getClass("BWMemoryPool");
        if (mp) {
            int exp = 0;
            if (__atomic_compare_exchange_n(&gK70MpHooked, &exp, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
                unsigned hooked = 0;
                Method mMax = class_getInstanceMethod(mp, sel_registerName("_maximizeAvailableSystemMemory"));
                if (mMax && method_getNumberOfArguments(mMax) == 2) {
                    char *ret = method_copyReturnType(mMax);
                    if (ret && ret[0] == 'v') {
                        method_setImplementation(mMax, (IMP)k70_mp_noop_void);
                        hooked++;
                    }
                    free(ret);
                }
                Method mSync = class_getInstanceMethod(mp, sel_registerName("_ensureMemoryWithSize:withMaximizeSystemMemory:useOptimizedMemorySizeDistributionsIfAvailable:"));
                if (mSync && method_getNumberOfArguments(mSync) == 5) {
                    char *ret = method_copyReturnType(mSync);
                    char *a2 = method_copyArgumentType(mSync, 2);
                    if (k70_ret_encoding_safe_zero(ret) && k70_arg_is_uint_encoding(a2)) {
                        gK70OrigMpEnsureSync = method_getImplementation(mSync);
                        method_setImplementation(mSync, (IMP)k70_mp_ensure_sync);
                        hooked++;
                    }
                    free(ret); free(a2);
                }
                Method mAsync = class_getInstanceMethod(mp, sel_registerName("ensureMemoryAsyncWithSize:withMaximizeSystemMemory:useOptimizedMemorySizeDistributionsIfAvailable:forClientBundleId:"));
                if (mAsync && method_getNumberOfArguments(mAsync) == 6) {
                    char *ret = method_copyReturnType(mAsync);
                    char *a2 = method_copyArgumentType(mAsync, 2);
                    if (k70_ret_encoding_safe_zero(ret) && k70_arg_is_uint_encoding(a2)) {
                        gK70OrigMpEnsureAsync = method_getImplementation(mAsync);
                        method_setImplementation(mAsync, (IMP)k70_mp_ensure_async);
                        hooked++;
                    }
                    free(ret); free(a2);
                }
                fuxi_cam_log("BWMemoryPool clamp active (hooked=%u cap=48MB)", hooked);
            }
        }
    }
    if (!__atomic_load_n(&gK70DevZoomHooked, __ATOMIC_ACQUIRE)) {
        Class dev = objc_getClass("BWFigVideoCaptureDevice");
        if (dev) {
            int exp = 0;
            if (__atomic_compare_exchange_n(&gK70DevZoomHooked, &exp, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
                Method mZ = class_getInstanceMethod(dev, sel_registerName("setZoomFactor:continueExistingRamp:"));
                if (mZ && method_getNumberOfArguments(mZ) == 4) {
                    char *ret = method_copyReturnType(mZ);
                    char *a2 = method_copyArgumentType(mZ, 2);
                    if (ret && ret[0] == 'v' && a2 && a2[0] == 'f') {
                        gK70OrigDevSetZoom = method_getImplementation(mZ);
                        method_setImplementation(mZ, (IMP)k70_dev_set_zoom_observer);
                        fuxi_cam_log("BWFigVideoCaptureDevice setZoomFactor observer active");
                    }
                    free(ret); free(a2);
                }
            }
        }
    }
}

__attribute__((constructor)) static void k70_cam14_early_ctor(void) {
    k70_install_cam14_cmcapture_hooks();
}
'''


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def patch_source_v12(src_text: str) -> str:
    out = cam13.patch_source_v11(src_text)

    def rep(old: str, new: str, label: str):
        nonlocal out
        c = out.count(old)
        assert c == 1, f'patch_source_v12 anchor mismatch ({c}) for {label}'
        out = out.replace(old, new, 1)

    # 1. Switch K70CameraClientV4.h -> K70CameraClientV5.h (NEON + LDC + Zoom + stop cache free)
    rep('#include "K70CameraClientV4.h"\n', '#include "K70CameraClientV5.h"\n', 'client header v5')

    # 2. Add atomic zoomQ8 to FuxiStreamStorage and initialize to 256 (1.0x)
    rep(
        '    double maxAllowedFps;\n    bool multiOutputEnabled;',
        '    double maxAllowedFps;\n    uint32_t zoomQ8;\n    bool multiOutputEnabled;',
        'FuxiStreamStorage zoomQ8',
    )
    rep(
        '    st->maxAllowedFps = 30.0;\n    st->multiOutputEnabled = true;',
        '    st->maxAllowedFps = 30.0;\n    st->zoomQ8 = 256u;\n    st->multiOutputEnabled = true;',
        'fuxi_stream_create zoomQ8 init',
    )

    # 3. Handle ZoomFactor explicitly in fuxi_stream_set_property (store zoomQ8 + log changes)
    rep(
        '               [k isEqualToString:@"Streaming_YCbCrMatrix"] ||\n'
        '               [k isEqualToString:@"ZoomFactor"] ||\n'
        '               [k isEqualToString:@"MaxExposureDuration"] ||',
        '               [k isEqualToString:@"Streaming_YCbCrMatrix"] ||\n'
        '               [k isEqualToString:@"MaxExposureDuration"] ||',
        'remove ZoomFactor from generic extraProps branch',
    )
    rep(
        '    } else if ([k isEqualToString:@"MultipleOutputSupportEnabled"]) {\n'
        '        if (value && [(__bridge id)value respondsToSelector:@selector(boolValue)]) {\n'
        '            st->multiOutputEnabled = [(__bridge id)value boolValue];\n'
        '        }\n'
        '    } else if ([k isEqualToString:@"SensorRawOutputBufferPool"] ||',
        '    } else if ([k isEqualToString:@"MultipleOutputSupportEnabled"]) {\n'
        '        if (value && [(__bridge id)value respondsToSelector:@selector(boolValue)]) {\n'
        '            st->multiOutputEnabled = [(__bridge id)value boolValue];\n'
        '        }\n'
        '    } else if ([k isEqualToString:@"ZoomFactor"]) {\n'
        '        float z = 1.0f;\n'
        '        if (value && [(__bridge id)value respondsToSelector:@selector(floatValue)]) {\n'
        '            z = [(__bridge id)value floatValue];\n'
        '        }\n'
        '        if (!(z >= 1.0f)) z = 1.0f;\n'
        '        if (z > 16.0f) z = 16.0f;\n'
        '        uint32_t newQ8 = (uint32_t)(z * 256.0f + 0.5f);\n'
        '        uint32_t oldQ8 = __atomic_exchange_n(&st->zoomQ8, newQ8, __ATOMIC_RELAXED);\n'
        '        if (newQ8 != oldQ8) {\n'
        '            fuxi_cam_log("stream(%s) ZoomFactor -> %.3f (was %.3f)",\n'
        '                         st->isFront ? "Front-OV16A1Q" : "Back-IMX355",\n'
        '                         (double)newQ8 / 256.0, (double)oldQ8 / 256.0);\n'
        '        }\n'
        '        if (!st->extraProps) {\n'
        '            st->extraProps = CFDictionaryCreateMutable(kCFAllocatorDefault, 0,\n'
        '                                                       &kCFTypeDictionaryKeyCallBacks,\n'
        '                                                       &kCFTypeDictionaryValueCallBacks);\n'
        '        }\n'
        '        if (st->extraProps && value) {\n'
        '            CFDictionarySetValue((CFMutableDictionaryRef)st->extraProps, key, value);\n'
        '        }\n'
        '    } else if ([k isEqualToString:@"SensorRawOutputBufferPool"] ||',
        'explicit ZoomFactor handler',
    )

    # 4. Pass zoomFactor + IMX355 LDC (-0.18, +0.02) into k70_cam_with_real_frame_ex()
    rep(
        '    if (!k70_cam_with_real_frame(st->isFront, false, &realSeq, &realCrc, &realSof, k70_render_into_pb, &rctx) || !rctx.pb) {',
        '    uint32_t curZQ8 = __atomic_load_n(&st->zoomQ8, __ATOMIC_RELAXED);\n'
        '    float curZoom = (curZQ8 >= 256u) ? ((float)curZQ8 / 256.0f) : 1.0f;\n'
        '    const float curK1 = st->isFront ? 0.0f : -0.18f;\n'
        '    const float curK2 = st->isFront ? 0.0f :  0.02f;\n'
        '    if (!k70_cam_with_real_frame_ex(st->isFront, false, curZoom, curK1, curK2, &realSeq, &realCrc, &realSof, k70_render_into_pb, &rctx) || !rctx.pb) {',
        'k70_cam_with_real_frame_ex call',
    )

    # 5. Log zoom & ldc in render telemetry
    rep(
        'fuxi_cam_log("render#%u fmt=%c%c%c%c %ux%u pl=%zu yS=%zu uvS=%zu raw=%ux%u@%u bayer=%u us=%lld",\n'
        '                         rc,\n'
        '                         (char)((f >> 24) & 0xffu), (char)((f >> 16) & 0xffu),\n'
        '                         (char)((f >> 8) & 0xffu), (char)(f & 0xffu),\n'
        '                         actualW, actualH, logPlanes, logYS, logUvS,\n'
        '                         desc->width, desc->height, desc->stride, desc->bayerOrder,\n'
        '                         (long long)dtUs);',
        'fuxi_cam_log("render#%u fmt=%c%c%c%c %ux%u pl=%zu yS=%zu uvS=%zu raw=%ux%u@%u bayer=%u z=%.2f ldc=%.2f us=%lld",\n'
        '                         rc,\n'
        '                         (char)((f >> 24) & 0xffu), (char)((f >> 16) & 0xffu),\n'
        '                         (char)((f >> 8) & 0xffu), (char)(f & 0xffu),\n'
        '                         actualW, actualH, logPlanes, logYS, logUvS,\n'
        '                         desc->width, desc->height, desc->stride, desc->bayerOrder,\n'
        '                         (double)desc->zoomFactor, (double)desc->ldcK1,\n'
        '                         (long long)dtUs);',
        'render telemetry zoom/ldc',
    )

    # 6. Fix TotalSensorCropRect exact 4:3 alignment & FinalCropRect matching applied digital zoom
    rep(
        'static NSMutableDictionary *fuxi_make_frame_metadata_dims(bool isFront, int32_t fmtIdx, double maxFps, CMTime pts, uint64_t frameNum, uint32_t bufW, uint32_t bufH) {\n'
        '    const FuxiStreamFormatSpec *table = isFront ? kFuxiFrontFormats : kFuxiBackFormats;\n'
        '    const size_t count = isFront ? (sizeof(kFuxiFrontFormats) / sizeof(kFuxiFrontFormats[0]))\n'
        '                                 : (sizeof(kFuxiBackFormats) / sizeof(kFuxiBackFormats[0]));\n'
        '    size_t idx = (fmtIdx >= 0 && (size_t)fmtIdx < count) ? (size_t)fmtIdx : 0u;\n'
        '    const FuxiStreamFormatSpec *spec = &table[idx];\n'
        '    int64_t tsNs = (pts.timescale > 0) ? (int64_t)(((__int128)pts.value * 1000000000LL) / pts.timescale) : 0;\n'
        '    static const uint8_t kEmptyIspMotion[8] = { 0 }; /* version=0, sampleCount=0 (verified sub_1b054e454) */\n'
        '    const double defW = (double)(spec->fesW > 0 ? spec->fesW : spec->sensorW);\n'
        '    const double defH = (double)(spec->fesH > 0 ? spec->fesH : spec->sensorH);\n'
        '    const double vw = (bufW > 0u) ? (double)bufW : defW;\n'
        '    const double vh = (bufH > 0u) ? (double)bufH : defH;\n'
        '    NSDictionary *unitRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @1.0, @"Height": @1.0 };\n'
        '    NSDictionary *sensorRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @((double)spec->sensorW), @"Height": @((double)spec->sensorH) };\n'
        '    NSDictionary *validRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @(vw), @"Height": @(vh) };\n'
        '    return [NSMutableDictionary dictionaryWithDictionary:@{\n'
        '        @"PortType": isFront ? @"PortTypeFrontSuperWide" : @"PortTypeBack",\n'
        '        @"SensorID": isFront ? @0x0914 : @0x0904,\n'
        '        @"RawSensorWidth": @(spec->sensorW),\n'
        '        @"RawSensorHeight": @(spec->sensorH),\n'
        '        @"QuadraBinningFactor": @1,\n'
        '        @"FinalCropRect": [NSMutableDictionary dictionaryWithDictionary:unitRect],\n'
        '        @"TotalSensorCropRect": [NSMutableDictionary dictionaryWithDictionary:sensorRect],\n'
        '        @"ValidBufferRect": [NSMutableDictionary dictionaryWithDictionary:validRect],',
        'static NSMutableDictionary *fuxi_make_frame_metadata_dims(bool isFront, int32_t fmtIdx, double maxFps, CMTime pts, uint64_t frameNum, uint32_t bufW, uint32_t bufH, float zoomFactor) {\n'
        '    const FuxiStreamFormatSpec *table = isFront ? kFuxiFrontFormats : kFuxiBackFormats;\n'
        '    const size_t count = isFront ? (sizeof(kFuxiFrontFormats) / sizeof(kFuxiFrontFormats[0]))\n'
        '                                 : (sizeof(kFuxiBackFormats) / sizeof(kFuxiBackFormats[0]));\n'
        '    size_t idx = (fmtIdx >= 0 && (size_t)fmtIdx < count) ? (size_t)fmtIdx : 0u;\n'
        '    const FuxiStreamFormatSpec *spec = &table[idx];\n'
        '    int64_t tsNs = (pts.timescale > 0) ? (int64_t)(((__int128)pts.value * 1000000000LL) / pts.timescale) : 0;\n'
        '    static const uint8_t kEmptyIspMotion[8] = { 0 }; /* version=0, sampleCount=0 (verified sub_1b054e454) */\n'
        '    const double defW = (double)(spec->fesW > 0 ? spec->fesW : spec->sensorW);\n'
        '    const double defH = (double)(spec->fesH > 0 ? spec->fesH : spec->sensorH);\n'
        '    const double vw = (bufW > 0u) ? (double)bufW : defW;\n'
        '    const double vh = (bufH > 0u) ? (double)bufH : defH;\n'
        '    double z = (zoomFactor > 1.001f) ? (double)zoomFactor : 1.0;\n'
        '    if (z > 16.0) z = 16.0;\n'
        '    const double invZ = 1.0 / z;\n'
        '    const double zPad = (1.0 - invZ) * 0.5;\n'
        '    NSDictionary *finalCrop = @{ @"X": @(zPad), @"Y": @(zPad), @"Width": @(invZ), @"Height": @(invZ) };\n'
        '    double scX = 0.0, scY = 0.0, scW = (double)spec->sensorW, scH = (double)spec->sensorH;\n'
        '    if ((double)spec->sensorW > vw && (double)spec->sensorH == vh) {\n'
        '        scX = ((double)spec->sensorW - vw) * 0.5;\n'
        '        scW = vw;\n'
        '    }\n'
        '    NSDictionary *sensorRect = @{ @"X": @(scX), @"Y": @(scY), @"Width": @(scW), @"Height": @(scH) };\n'
        '    NSDictionary *validRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @(vw), @"Height": @(vh) };\n'
        '    return [NSMutableDictionary dictionaryWithDictionary:@{\n'
        '        @"PortType": isFront ? @"PortTypeFrontSuperWide" : @"PortTypeBack",\n'
        '        @"SensorID": isFront ? @0x0914 : @0x0904,\n'
        '        @"RawSensorWidth": @(spec->sensorW),\n'
        '        @"RawSensorHeight": @(spec->sensorH),\n'
        '        @"QuadraBinningFactor": @1,\n'
        '        @"FinalCropRect": [NSMutableDictionary dictionaryWithDictionary:finalCrop],\n'
        '        @"TotalSensorCropRect": [NSMutableDictionary dictionaryWithDictionary:sensorRect],\n'
        '        @"ValidBufferRect": [NSMutableDictionary dictionaryWithDictionary:validRect],',
        'fuxi_make_frame_metadata_dims zoom+4:3 crop',
    )

    rep(
        '            NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq,\n'
        '                                                                      (uint32_t)CVPixelBufferGetWidth(pb),\n'
        '                                                                      (uint32_t)CVPixelBufferGetHeight(pb));',
        '            float zNow = (float)__atomic_load_n(&st->zoomQ8, __ATOMIC_RELAXED) / 256.0f;\n'
        '            NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq,\n'
        '                                                                      (uint32_t)CVPixelBufferGetWidth(pb),\n'
        '                                                                      (uint32_t)CVPixelBufferGetHeight(pb), zNow);',
        'metadata call1',
    )
    rep(
        '                NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq,\n'
        '                                                                          (uint32_t)CVPixelBufferGetWidth(pb),\n'
        '                                                                          (uint32_t)CVPixelBufferGetHeight(pb));',
        '                float zNow = (float)__atomic_load_n(&st->zoomQ8, __ATOMIC_RELAXED) / 256.0f;\n'
        '                NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq,\n'
        '                                                                          (uint32_t)CVPixelBufferGetWidth(pb),\n'
        '                                                                          (uint32_t)CVPixelBufferGetHeight(pb), zNow);',
        'metadata call2',
    )
    rep(
        '        NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq, imgW, imgH);',
        '        float zNow = (float)__atomic_load_n(&st->zoomQ8, __ATOMIC_RELAXED) / 256.0f;\n'
        '        NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq, imgW, imgH, zNow);',
        'metadata call3',
    )

    # 7. Inject BWMemoryPool 48 MiB clamp + BWFigVideoCaptureDevice zoom observer + ShaderPreloader classes
    rep(
        '        "BWPocketDetectionFFTProcessor",\n    };',
        '        "BWPocketDetectionFFTProcessor",\n'
        '        "FigCaptureShaderPreloader",\n'
        '        "BWShaderPreloader",\n    };',
        'add ShaderPreloader classes',
    )
    rep(
        'static void k70_install_prewarm_base_hooks(void) {',
        CAM14_RUNTIME_HOOKS_CODE + '\nstatic void k70_install_prewarm_base_hooks(void) {',
        'inject CAM14_RUNTIME_HOOKS_CODE',
    )
    rep(
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n'
        '    fuxi_cam_log("Prewarm OOM guard installed',
        '    k70_install_cam14_cmcapture_hooks();\n'
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n'
        '    fuxi_cam_log("Prewarm OOM guard installed',
        'call cam14 hooks on prewarm base',
    )
    rep(
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n}',
        '    k70_install_cam14_cmcapture_hooks();\n'
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n}',
        'call cam14 hooks on dyld add image',
    )

    # 8. Update version banner to v12-neon-ldc
    rep('BWGraph commitConfig v11-demosaicv4 ACTIVE', 'BWGraph commitConfig v12-neon-ldc ACTIVE', 'banner1')
    rep('OK#%u (v11-demosaicv4, fmt=%u com=%u)', 'OK#%u (v12-neon-ldc, fmt=%u com=%u)', 'banner2')
    return out


def verify_addon_metal_bundle_modes(addon_path: Path):
    data = addon_path.read_bytes()
    assert data[:8] == b'NGPUADD2'
    count = struct.unpack_from('<I', data, 8)[0]
    at = 24
    found = {}
    for _ in range(count):
        plen, mode, size, packed = struct.unpack_from('<IIQQ', data, at)
        at += 24
        name = data[at:at + plen - 1].decode()
        at += (plen + 7) & ~7
        body = zlib.decompress(data[at:at + packed])
        assert len(body) == size
        at += (packed + 7) & ~7
        if name.startswith('addons/NativeAdrenoMetal.bundle/'):
            found[name] = (mode, size, hashlib.sha256(body).hexdigest())
    expected_exec = {
        'addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal',
        'addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib',
    }
    expected_data = {
        'addons/NativeAdrenoMetal.bundle/Info.plist',
        'addons/NativeAdrenoMetal.bundle/gpu-build.json',
        'addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources',
    }
    assert set(found.keys()) == (expected_exec | expected_data), f'unexpected bundle entries: {sorted(found)}'
    for k in expected_exec:
        assert found[k][0] == 0o755, f'{k} mode must be 0755, got {oct(found[k][0])}'
    for k in expected_data:
        assert found[k][0] == 0o644, f'{k} mode must be 0644, got {oct(found[k][0])}'
    return found


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 0. Verify prebuilt cam14 NativeAdrenoMetal.bundle
    metal_dir = d2_cache / 'adreno-plugin-cam14'
    metal_bundle = metal_dir / 'NativeAdrenoMetal.bundle'
    metal_trust = json.loads((metal_dir / 'trust.json').read_text())
    assert metal_trust.get('cam14_planar_usecount_fix') is True
    assert sha256_file(metal_bundle / 'NativeAdrenoMetal') == metal_trust['executable_sha256']
    assert sha256_file(metal_bundle / 'libvulkan_freedreno.dylib') == metal_trust['turnip_sha256']
    os.chmod(metal_bundle / 'NativeAdrenoMetal', 0o755)
    os.chmod(metal_bundle / 'libvulkan_freedreno.dylib', 0o755)
    subprocess.run(['codesign', '--verify', '--strict', str(metal_bundle)], check=True)
    print(f"VERIFIED patched NativeAdrenoMetal.bundle cdhash={metal_trust['cdhash']}", flush=True)

    # 1. Build real-frame-only ISP.mediacapture v12 on /Volumes/data2
    cam_dir = d2_cache / 'camhal-1400'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v12(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV12.m'
        p.write_text(patched)
        subprocess.run([
            'xcrun', 'clang', '-target', 'arm64e-apple-ios27.0', '-isysroot', sdk,
            '-I', str(D), '-I', str(ROOT / 'ports/vermeer-v57ap-full/camera'),
            '-O2', '-g0', '-fobjc-arc', '-fvisibility=hidden',
            '-Wall', '-Wextra', '-Wno-unused-function', '-Wno-unused-variable',
            '-dynamiclib', '-install_name', '/System/Library/MediaCapture/ISP.mediacapture',
            '-framework', 'Foundation', '-framework', 'CoreFoundation',
            '-framework', 'CoreMedia', '-framework', 'CoreVideo', '-framework', 'IOKit',
            str(p), '-o', str(dylib),
        ], check=True)
    exports = subprocess.check_output(['nm', '-gU', str(dylib)], text=True)
    assert ' _ISPCaptureDeviceCreate' in exports
    blob = dylib.read_bytes()
    for need in (b'K70CameraLive-REAL-ONLY', b'BWGraph commitConfig v12-neon-ldc ACTIVE',
                 b'BWMemoryPool clamp active', b'ZoomFactor -> %.3f', b'setZoomFactor observer active',
                 b'deliverUs=%lld', b'ValidBufferRect', b'TotalSensorCropRect'):
        assert need in blob, f'missing expected marker {need}'
    for bad in (b'FuxiCameraFill', b'Front-WHITE', b'Back-BLUE', b'fuxi_camera_fill_',
                b'stillImageNoiseReductionAndFusionSchemeForPortType:sensorIDString:',
                b'BWGNRNode'):
        assert bad not in blob, f'forbidden string in binary: {bad}'
    subprocess.run(['codesign', '--force', '--sign', '-', '--pagesize', '4096',
                    '--identifier', BUNDLE_ID, str(dylib)], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(dylib)], check=True)
    info = subprocess.run(['codesign', '-dvvv', str(dylib)], capture_output=True, text=True, check=True)
    cam_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', info.stderr, re.M).group(1)
    cam_sha = sha256_file(dylib)
    (cam_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID,
        'target': 'ios27',
        'version': 'v12-neon-ldc-zoom-mpclamp',
        'real_frame_only': True,
        'native_scheme5_preview': True,
        'valid_buffer_rect_pixels': True,
        'demosaic_v5_neon_ldc_zoom': True,
        'bwmemorypool_48mb_clamp': True,
        'cdhash': cam_cdhash,
        'sha256': cam_sha,
        'size': dylib.stat().st_size,
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v12 ({dylib.stat().st_size} B, cdhash={cam_cdhash}, sha256={cam_sha[:12]})', flush=True)

    # 2. Reuse verified Apple ID runtime (appleid-1000) & UniXNUAppSync 24A446 (appsync-1200)
    aid_dir = d2_cache / 'appleid-1000'
    appsync_dir = d2_cache / 'appsync-1200'
    as_rep = json.loads((appsync_dir / 'report.json').read_text())
    assert as_rep['target'] == 'ios27' and as_rep['build'] == '24A446'

    # 3. Build base addon via untouched build_k70_gpu_addon.py, then replace
    #    addons/NativeAdrenoMetal.bundle with cam14 patched bundle + add appsync-1200 + recompute trustcache.
    F = ROOT / 'build/vermeer-v57ap/full-bringup'
    addon_phys = d2_cache / ('addon-' + TAG)
    if addon_phys.exists():
        shutil.rmtree(addon_phys)
    addon_phys.mkdir(mode=0o700)
    A = F / 'gpu-addon-work' / TAG
    if A.is_symlink():
        A.unlink()
    elif A.exists():
        raise SystemExit(f'Refusing to overwrite existing dir {A}')
    A.symlink_to(addon_phys, target_is_directory=True)

    W = A / 'wifi'
    shutil.copytree(F / 'gpu-addon-work/r2-20261216-1149-camlive1524/wifi', W)
    shutil.copy2(aid_dir / 'bin/fuxi-anisetted', W / 'bin/fuxi-anisetted')
    shutil.copy2(aid_dir / 'daemons/org.unixnu.fuxi.anisetted.plist', W / 'daemons/org.unixnu.fuxi.anisetted.plist')

    B = A / 'bt'
    shutil.copytree(F / 'm4-userspace/bt', B)
    shutil.copy2(aid_dir / 'lib/libFuxiAppleID.dylib', B / 'userland/lib/libFuxiAppleID.dylib')

    subprocess.run([
        sys.executable, '-B', str(ROOT / 'ports/vermeer-v57ap-full/scripts/build_k70_gpu_addon.py'),
        '--tag', TAG,
        '--wifi-dir', str(W),
        '--bt-dir', str(B),
        '--audio-dir', str(F / 'm5-userspace/audio'),
        '--bt-audio-plugin', str(F / 'os-assets/BTAudioHALPlugin.driver'),
        '--launchd-plist', str(F / 'os-assets/launchd.plist'),
        '--camera-dir', str(cam_dir),
        '--extra-dir', 'etc', str(aid_dir / 'etc'),
        '--akd-mobile-tmp',
    ], check=True)

    base_rep = json.loads((A / f'k70-{TAG}-addon.json').read_text())
    out_addon = A / f'k70-{TAG}.gpuaddon'
    out_trust = A / f'k70-{TAG}-owner.trustcache'
    unixnu_ro = ROOT / 'src/UniXNU'
    spec = importlib.util.spec_from_file_location('k70_build_boot_runtime', unixnu_ro / 'scripts/build-boot-runtime.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Identify the old NativeAdrenoMetal CDHash being replaced so we assert exact diff
    old_metal_trust = json.loads((F / 'gpu-addon-work/r2-20261216-1044-c/UniXNU/build/adreno-metal-plugin27/trust.json').read_text())
    old_metal_cdhash = old_metal_trust['cdhash']

    with tempfile.TemporaryDirectory(prefix='k70-addon14-', dir=addon_phys) as td:
        tmp = Path(td)
        (tmp / 'trust-scratch').mkdir(parents=True, exist_ok=True)
        trust_bytes, _ = trust_bundle(tmp / 'trust-scratch')
        apple_trust = tmp / 'apple-static.trustcache'
        apple_trust.write_bytes(trust_bytes)

        extra_pairs = ['addons/NativeAdrenoMetal.bundle', str(metal_bundle)]
        for prefix, rel in as_rep['directories'].items():
            extra_pairs += [prefix, str(appsync_dir / rel)]
        cand_addon = tmp / 'gpuaddon-final.bin'
        subprocess.run([
            sys.executable, '-B', str(unixnu_ro / 'scripts/addon-add-dir.py'),
            str(out_addon), str(cand_addon), *extra_pairs,
        ], cwd=unixnu_ro, check=True)
        assert cand_addon.stat().st_size <= 64 * 1024 * 1024

        hashes = mod.addon_hashes(
            cand_addon, tmp / 'addon-verify',
            system_bundles=('BTAudioHALPlugin.driver',),
            system_executables=as_rep['system_executables'],
        )
        assert hashes
        cand_trust = tmp / 'owner-trust.bundle'
        subprocess.run([
            sys.executable, '-B', str(unixnu_ro / 'scripts/trust-append-module.py'),
            str(apple_trust), str(cand_trust), *hashes,
        ], cwd=unixnu_ro, check=True)
        shutil.copy2(cand_addon, out_addon)
        shutil.copy2(cand_trust, out_trust)

    bundle_entries = verify_addon_metal_bundle_modes(out_addon)
    assert bundle_entries['addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal'][2] == metal_trust['executable_sha256']
    assert bundle_entries['addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib'][2] == metal_trust['turnip_sha256']

    hash_set = set(hashes)
    assert cam_cdhash in hash_set, 'ISP.mediacapture v12 CDHash missing'
    assert metal_trust['cdhash'] in hash_set, 'patched NativeAdrenoMetal CDHash missing'
    assert metal_trust['turnip_cdhash'] in hash_set, 'Turnip CDHash missing'
    assert old_metal_cdhash not in hash_set, 'stale NativeAdrenoMetal CDHash still present'
    for h in base_rep['cdhashes']:
        if h == old_metal_cdhash:
            continue
        assert h in hash_set, f'base CDHash {h} missing'
    for rel, meta in as_rep['files'].items():
        assert meta['cdhash'] in hash_set, f'AppSync {rel} CDHash missing'

    cam4.verify_ngpuadd2_member(out_addon, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(out_addon, 'addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal', b'k70-cam14-planar-usecount active')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v12-neon-ldc ACTIVE')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'BWMemoryPool clamp active')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'ZoomFactor -> %.3f')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/lib/UniXNUAppSync.dylib', b'UniXNUAppSync')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/lib/libunixnu-ldid.dylib', b'unixnu_ldid_sign_bundle')

    rep = dict(
        tag=TAG,
        plugin_dir=str(metal_dir),
        native_metal_cam14=metal_trust,
        gpu_addon=str(out_addon.relative_to(ROOT)),
        gpu_addon_bytes=out_addon.stat().st_size,
        gpu_addon_sha256=sha256_file(out_addon),
        owner_trust=str(out_trust.relative_to(ROOT)),
        owner_trust_bytes=out_trust.stat().st_size,
        owner_trust_sha256=sha256_file(out_trust),
        cdhashes=hashes,
        include_vpu=True,
        appsync=as_rep,
    )
    (A / f'k70-{TAG}-addon.json').write_text(json.dumps(rep, indent=2) + '\n')
    print(f"DONE unified addon {TAG} bytes={rep['gpu_addon_bytes']} ({rep['gpu_addon_bytes']/(1024*1024):.2f} MiB) "
          f"addon_sha={rep['gpu_addon_sha256']} trust_sha={rep['owner_trust_sha256']} cdhashes={len(hashes)}", flush=True)


if __name__ == '__main__':
    main()
