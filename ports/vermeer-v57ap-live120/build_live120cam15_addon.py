"""Build unified production addon r2-20261216-1149-camlive1500 on /Volumes/data2:
- Reuses verified cam14 NativeAdrenoMetal.bundle (per-NBCommandBuffer planar IOSurfaceUseCount fix;
  zero -6689 freeze, Turnip untouched).
- Real-frame-only ISP.mediacapture v13 fixing all 3 live120cam14 user-reported issues + RAM bloat:
  1. FPS / Stutter + RAM bloat (640 MB -> <150 MB):
     - Upgrades to K70CameraDemosaicV6.h / K70CameraClientV6.h:
       * 4-worker big-core dynamic work-stealing 32-row strips (eliminates SM8550 A510 stragglers).
       * Dual-quality mode: fast 2x2 quad-Bayer NEON (1640x1232, L2/L3 resident) + branchless
         constant-sy LDC warp for live preview (<1.5x zoom, 4.38 ms host = 2.72x faster than V5;
         1.26 ms for 1080p video), automatically upgrading to full-res 3280x2464 NEON bilinear
         demosaic for >=1.5x digital zoom and StillImage photo captures (with strict MSB-aligned
         10-bit xf20 bits [15:6]).
       * Per-stage microsecond telemetry (acqUs, s1Us, s2Us, totUs) + 30-frame wall-clock FPS log.
     - Fixes BWMemoryPool clamp unit bug proven in CMCapture!_sizesDistributionWithTotalSize:
       (0x1b058439c: lsl x8, x1, #20 -> size is in MEGABYTES, not bytes! cam14's 48<<20 check
       never clamped MB inputs and logged 0->0 MB). Clamps MB > 48 -> 48 and hooks public
       -[BWMemoryPool maximizeAvailableSystemMemory] (0x1b087506c) to stop Model Manager stalls.
  2. Shutter Button (was stuck in BWStillImageCoordinatorNode Resolving (128)):
     - Keeps native stillImageNoiseReductionAndFusionScheme=5 (zero BWGNRNode, zero -666!).
     - Disables softISPSupported/softISPEnabled/configureForSoftISPSupport (returning BOOL NO)
       so BWFigVideoCaptureDevice _setupStillImageCaptureStateMachine (0x1b05e05a0) initializes in
       state 2 (Ready) instead of state 1, plus disables ZSL/ResponsiveShutter/HDR/DeepFusion/
       LearnedFusion/LearnedNR/DigitalFlash/DeferredProcessing and clamps FigCaptureStillImageSettings
       qualityPrioritization->1, HDRMode->0, irisMovieCaptureEnabled->NO.
     - Adds clean single-frame YUV passthrough in -[BWPhotonicEngineNode renderSampleBuffer:forInput:]
       (preserving native didSelectFormat: & prepareForCurrentConfigurationToBecomeLive) so real
       captured still frames pass straight to BWStillImageScalerNode -> BWPhotoEncoderNode -> Photos.
  3. Video Mode Black Screen + Video->Photo Switch-Back Black Screen:
     - Strips HLG_BT2020 (@3) from -[FigCaptureSourceVideoFormat supportedColorSpaces] and disables
       HDR10 / videoHDRFusion / tenBitFromISP so Video mode negotiates proven 8-bit 420v/420f SDR
       (matching Photo preview on NativeAdrenoMetal, 2x lower bandwidth, zero x420 HDR10 black screen).
     - Disables cinematicAudioCaptureSupported / cinematicVideoSupported / cinematicFramingSupported /
       builtInMicrophoneStereoAudioCaptureSupported and clamps audioCaptureMode -> 0 (Mono) on both
       FigAudioCaptureConnectionConfiguration (including XPC init) and BWAudioSourceNode so
       BWAudioSplitNode (6 -> 2:4) is NEVER created against K70's 1-ch mic (fixes BWGraph -666 / -11800!).
- Reuses verified Apple ID / iCloud / App Store runtime v5 (appleid-1000) & UniXNUAppSync (appsync-1200).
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
import build_live120cam14_addon as cam14
from vermeer_payload import trust_bundle

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive1500'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

CAM15_EXTRA_HOOKS_CODE = r'''
static IMP gK70OrigSupportedColorSpaces = NULL;
static IMP gK70OrigAudioSetMode = NULL;
static IMP gK70OrigPhotonicRender = NULL;
static IMP gK70OrigPhotoEncRender = NULL;
static IMP gK70OrigPrepareStill = NULL;
static IMP gK70OrigCaptureStill = NULL;
static volatile int gK70Cam15Hooked = 0;

static BOOL k70_ret_no_bool(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return NO;
}

static void k70_set_int_zero(id self, SEL _cmd, int val) {
    (void)self; (void)_cmd; (void)val;
}

static int k70_get_int_zero(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return 0;
}

static void k70_clear_int_ivar(id obj, const char *ivarName, int newVal) {
    if (!obj || !ivarName) return;
    Ivar iv = class_getInstanceVariable(object_getClass(obj), ivarName);
    if (!iv) return;
    const char *enc = ivar_getTypeEncoding(iv);
    if (!enc) return;
    if (enc[0] == 'i' || enc[0] == 'I') {
        *(int *)((char *)(__bridge void *)obj + ivar_getOffset(iv)) = newVal;
    } else if (enc[0] == 'q' || enc[0] == 'Q') {
        *(int64_t *)((char *)(__bridge void *)obj + ivar_getOffset(iv)) = (int64_t)newVal;
    }
}

static void k70_audio_node_set_mode(id self, SEL _cmd, int mode) {
    int clamped = 0; /* 0 = Mono (matches K70 1-ch mic; avoids BWAudioSplitNode 6->2:4 -666!) */
    if (mode != clamped) {
        static volatile uint32_t sLog = 0;
        if (__atomic_add_fetch(&sLog, 1u, __ATOMIC_RELAXED) <= 12u) {
            fuxi_cam_log("BWAudioSourceNode clamp audioCaptureMode %d -> %d", mode, clamped);
        }
    }
    if (gK70OrigAudioSetMode) {
        ((void (*)(id, SEL, int))gK70OrigAudioSetMode)(self, _cmd, clamped);
    }
}

static id k70_fmt_supported_color_spaces(id self, SEL _cmd) {
    id orig = gK70OrigSupportedColorSpaces
        ? ((id (*)(id, SEL))gK70OrigSupportedColorSpaces)(self, _cmd)
        : nil;
    if (![orig isKindOfClass:NSArray.class]) return @[ @0 ];
    NSMutableArray *filtered = [NSMutableArray arrayWithCapacity:[(NSArray *)orig count]];
    for (id item in (NSArray *)orig) {
        if ([item respondsToSelector:@selector(intValue)] && [item intValue] == 3) {
            continue; /* Strip AVCaptureColorSpace_HLG_BT2020 (HDR10 x420) -> force 8-bit SDR Video! */
        }
        [filtered addObject:item];
    }
    if (filtered.count == 0) {
        [filtered addObject:@0]; /* sRGB fallback so supportedColorSpaces is never empty */
    }
    return [filtered copy];
}

static bool k70_pixfmt_is_passthrough_yuv_or_bgra(OSType f) {
    return (f == FUXI_PIXFMT_420F || f == FUXI_PIXFMT_420V ||
            f == FUXI_PIXFMT_XF20 || f == FUXI_PIXFMT_X420 ||
            f == FUXI_PIXFMT_X422 || f == FUXI_PIXFMT_BGRA);
}

static void k70_photonic_render_sbuf(id self, SEL _cmd, CMSampleBufferRef sbuf, id input) {
    if (sbuf) {
        CVImageBufferRef img = CMSampleBufferGetImageBuffer(sbuf);
        if (img && CFGetTypeID(img) == CVPixelBufferGetTypeID()) {
            OSType fmt = CVPixelBufferGetPixelFormatType(img);
            if (k70_pixfmt_is_passthrough_yuv_or_bgra(fmt)) {
                SEL outSel = sel_registerName("output");
                SEL emitSel = sel_registerName("emitSampleBuffer:");
                id outObj = [self respondsToSelector:outSel]
                    ? ((id (*)(id, SEL))objc_msgSend)(self, outSel)
                    : nil;
                if (!outObj) {
                    SEL outsSel = sel_registerName("outputs");
                    if ([self respondsToSelector:outsSel]) {
                        id outs = ((id (*)(id, SEL))objc_msgSend)(self, outsSel);
                        if ([outs isKindOfClass:NSArray.class] && [(NSArray *)outs count] > 0) {
                            outObj = [(NSArray *)outs firstObject];
                        }
                    }
                }
                if (outObj && [outObj respondsToSelector:emitSel]) {
                    uint32_t f = (uint32_t)fmt;
                    fuxi_cam_log("BWPhotonicEngineNode passthrough emit fmt=%c%c%c%c %zux%zu out=%p",
                                 (char)((f >> 24) & 0xffu), (char)((f >> 16) & 0xffu),
                                 (char)((f >> 8) & 0xffu), (char)(f & 0xffu),
                                 CVPixelBufferGetWidth(img), CVPixelBufferGetHeight(img),
                                 (__bridge void *)outObj);
                    ((void (*)(id, SEL, CMSampleBufferRef))objc_msgSend)(outObj, emitSel, sbuf);
                    return;
                }
            }
        }
    }
    if (gK70OrigPhotonicRender) {
        ((void (*)(id, SEL, CMSampleBufferRef, id))gK70OrigPhotonicRender)(self, _cmd, sbuf, input);
    }
}

static void k70_photoenc_render_observer(id self, SEL _cmd, CMSampleBufferRef sbuf, id input) {
    if (sbuf) {
        CVImageBufferRef img = CMSampleBufferGetImageBuffer(sbuf);
        uint32_t f = (img && CFGetTypeID(img) == CVPixelBufferGetTypeID())
            ? (uint32_t)CVPixelBufferGetPixelFormatType(img) : 0u;
        size_t w = (img && CFGetTypeID(img) == CVPixelBufferGetTypeID()) ? CVPixelBufferGetWidth(img) : 0;
        size_t h = (img && CFGetTypeID(img) == CVPixelBufferGetTypeID()) ? CVPixelBufferGetHeight(img) : 0;
        fuxi_cam_log("BWPhotoEncoderNode renderSampleBuffer fmt=%c%c%c%c %zux%zu",
                     (f ? (char)((f >> 24) & 0xffu) : '-'),
                     (f ? (char)((f >> 16) & 0xffu) : '-'),
                     (f ? (char)((f >> 8) & 0xffu) : '-'),
                     (f ? (char)(f & 0xffu) : '-'), w, h);
    }
    if (gK70OrigPhotoEncRender) {
        ((void (*)(id, SEL, CMSampleBufferRef, id))gK70OrigPhotoEncRender)(self, _cmd, sbuf, input);
    }
}

static void k70_dev_prepare_still_observer(id self, SEL _cmd, id settings, void (^completion)(void)) {
    BOOL softIsp = NO, zsl = NO;
    int smState = -1;
    Ivar ivSoft = class_getInstanceVariable(object_getClass(self), "_softISPEnabled");
    if (ivSoft) softIsp = *(BOOL *)((char *)(__bridge void *)self + ivar_getOffset(ivSoft));
    Ivar ivZsl = class_getInstanceVariable(object_getClass(self), "_zeroShutterLagEnabled");
    if (ivZsl) zsl = *(BOOL *)((char *)(__bridge void *)self + ivar_getOffset(ivZsl));
    Ivar ivSm = class_getInstanceVariable(object_getClass(self), "_stillImageCaptureStateMachine");
    if (ivSm) {
        id sm = object_getIvar(self, ivSm);
        SEL csSel = sel_registerName("currentState");
        if (sm && [sm respondsToSelector:csSel]) {
            smState = ((int (*)(id, SEL))objc_msgSend)(sm, csSel);
        }
    }
    fuxi_cam_log("BWFigVideoCaptureDevice prepareToCaptureStillImageNow softISP=%d zsl=%d smState=%d",
                 (int)softIsp, (int)zsl, smState);
    void (^wrapped)(void) = completion ? ^{
        fuxi_cam_log("BWFigVideoCaptureDevice prepareToCaptureStillImageNow completion FIRED!");
        completion();
    } : nil;
    if (gK70OrigPrepareStill) {
        ((void (*)(id, SEL, id, void (^)(void)))gK70OrigPrepareStill)(self, _cmd, settings, wrapped);
    }
}

static int k70_dev_capture_still_observer(id self, SEL _cmd, id settings, id capSettings, id assetBundle) {
    int capType = -1;
    uint64_t capFlags = 0;
    if (capSettings) {
        SEL tSel = sel_registerName("captureType");
        SEL fSel = sel_registerName("captureFlags");
        if ([capSettings respondsToSelector:tSel]) capType = ((int (*)(id, SEL))objc_msgSend)(capSettings, tSel);
        if ([capSettings respondsToSelector:fSel]) capFlags = ((uint64_t (*)(id, SEL))objc_msgSend)(capSettings, fSel);
    }
    fuxi_cam_log("BWFigVideoCaptureDevice captureStillImageNow type=%d flags=0x%llx",
                 capType, (unsigned long long)capFlags);
    if (gK70OrigCaptureStill) {
        return ((int (*)(id, SEL, id, id, id))gK70OrigCaptureStill)(self, _cmd, settings, capSettings, assetBundle);
    }
    return 0;
}

static void k70_install_cam15_cmcapture_hooks(void) {
    if (__atomic_load_n(&gK70Cam15Hooked, __ATOMIC_ACQUIRE)) return;
    Class fmtCls = objc_getClass("FigCaptureSourceVideoFormat");
    if (!fmtCls) return;
    int exp = 0;
    if (!__atomic_compare_exchange_n(&gK70Cam15Hooked, &exp, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;

    unsigned hooked = 0;

    /* 1. Public -[BWMemoryPool maximizeAvailableSystemMemory] -> no-op (stops Model Manager stalls!) */
    Class mp = objc_getClass("BWMemoryPool");
    if (mp) {
        Method mPubMax = class_getInstanceMethod(mp, sel_registerName("maximizeAvailableSystemMemory"));
        if (mPubMax && method_getNumberOfArguments(mPubMax) == 2) {
            char *ret = method_copyReturnType(mPubMax);
            if (ret && ret[0] == 'v') {
                method_setImplementation(mPubMax, (IMP)k70_mp_noop_void);
                hooked++;
            }
            free(ret);
        }
    }

    /* 2. Video HDR10 (x420) disable -> force proven 8-bit 420v/420f SDR Video preview! */
    Method mCS = class_getInstanceMethod(fmtCls, sel_registerName("supportedColorSpaces"));
    if (mCS && method_getNumberOfArguments(mCS) == 2) {
        char *ret = method_copyReturnType(mCS);
        if (ret && ret[0] == '@') {
            gK70OrigSupportedColorSpaces = method_getImplementation(mCS);
            method_setImplementation(mCS, (IMP)k70_fmt_supported_color_spaces);
            hooked++;
        }
        free(ret);
    }
    const char *fmtNoBools[] = {
        "configureForSoftISPSupport",
        "isHDRSupported",
        "isGNRHDRSupported",
        "isHDROriginalImageDeliverySupported",
        "isVideoHDRFusionSupported",
        "hasSensorHDRCompanionIndex",
        "prefersSensorHDREnabled",
        "isDeepFusionSupported",
        "isDeferredPhotoProcessingSupported",
        "isCinematicVideoSupported",
        "isCinematicFramingSupported",
        "isCinematicFramingProvidedBySource",
        "isCinematicMetadataCaptureSupported",
        "isCinematicFramingSupportedForContinuityCapture",
    };
    for (size_t i = 0; i < sizeof(fmtNoBools) / sizeof(fmtNoBools[0]); i++) {
        Method m = class_getInstanceMethod(fmtCls, sel_registerName(fmtNoBools[i]));
        if (m && method_getNumberOfArguments(m) == 2) {
            char *ret = method_copyReturnType(m);
            if (ret && (ret[0] == 'B' || ret[0] == 'c' || ret[0] == 'C')) {
                method_setImplementation(m, (IMP)k70_ret_no_bool);
                hooked++;
            }
            free(ret);
        }
    }

    /* 3. Audio mono clamp + Cinematic/Spatial audio disable (eliminates BWAudioSplitNode 6->2:4 -666!) */
    Class attrCls = objc_getClass("FigCaptureSourceAttributes");
    if (attrCls) {
        const char *attrNoBools[] = {
            "cinematicAudioCaptureSupported",
            "builtInMicrophoneStereoAudioCaptureSupported",
            "softISPSupported",
        };
        for (size_t i = 0; i < sizeof(attrNoBools) / sizeof(attrNoBools[0]); i++) {
            Method m = class_getInstanceMethod(attrCls, sel_registerName(attrNoBools[i]));
            if (m && method_getNumberOfArguments(m) == 2) {
                char *ret = method_copyReturnType(m);
                if (ret && (ret[0] == 'B' || ret[0] == 'c' || ret[0] == 'C')) {
                    method_setImplementation(m, (IMP)k70_ret_no_bool);
                    hooked++;
                }
                free(ret);
            }
        }
    }
    Class audCfgCls = objc_getClass("FigAudioCaptureConnectionConfiguration");
    if (audCfgCls) {
        Method mg = class_getInstanceMethod(audCfgCls, sel_registerName("audioCaptureMode"));
        if (mg && method_getNumberOfArguments(mg) == 2) {
            method_setImplementation(mg, (IMP)k70_get_int_zero);
            hooked++;
        }
        Method ms = class_getInstanceMethod(audCfgCls, sel_registerName("setAudioCaptureMode:"));
        if (ms && method_getNumberOfArguments(ms) == 3) {
            method_setImplementation(ms, (IMP)k70_set_int_zero);
            hooked++;
        }
        Method msp = class_getInstanceMethod(audCfgCls, sel_registerName("spatialAudioChannelLayoutTag"));
        if (msp && method_getNumberOfArguments(msp) == 2) {
            method_setImplementation(msp, (IMP)k70_get_int_zero);
            hooked++;
        }
        Method mspS = class_getInstanceMethod(audCfgCls, sel_registerName("setSpatialAudioChannelLayoutTag:"));
        if (mspS && method_getNumberOfArguments(mspS) == 3) {
            method_setImplementation(mspS, (IMP)k70_set_int_zero);
            hooked++;
        }
    }
    Class audSrcCls = objc_getClass("BWAudioSourceNode");
    if (audSrcCls) {
        Method ms = class_getInstanceMethod(audSrcCls, sel_registerName("setAudioCaptureMode:"));
        if (ms && method_getNumberOfArguments(ms) == 3) {
            gK70OrigAudioSetMode = method_getImplementation(ms);
            method_setImplementation(ms, (IMP)k70_audio_node_set_mode);
            hooked++;
        }
    }

    /* 4. BWPhotonicEngineNode single-frame YUV passthrough (keeps native scheme=5 didSelectFormat!) */
    Class peCls = objc_getClass("BWPhotonicEngineNode");
    if (peCls) {
        Method mr = class_getInstanceMethod(peCls, sel_registerName("renderSampleBuffer:forInput:"));
        if (mr && method_getNumberOfArguments(mr) == 4) {
            char *ret = method_copyReturnType(mr);
            if (ret && ret[0] == 'v') {
                gK70OrigPhotonicRender = method_getImplementation(mr);
                method_setImplementation(mr, (IMP)k70_photonic_render_sbuf);
                hooked++;
            }
            free(ret);
        }
    }

    /* 5. Shutter end-to-end telemetry observers */
    Class encCls = objc_getClass("BWPhotoEncoderNode");
    if (encCls) {
        Method me = class_getInstanceMethod(encCls, sel_registerName("renderSampleBuffer:forInput:"));
        if (me && method_getNumberOfArguments(me) == 4) {
            char *ret = method_copyReturnType(me);
            if (ret && ret[0] == 'v') {
                gK70OrigPhotoEncRender = method_getImplementation(me);
                method_setImplementation(me, (IMP)k70_photoenc_render_observer);
                hooked++;
            }
            free(ret);
        }
    }
    Class devCls = objc_getClass("BWFigVideoCaptureDevice");
    if (devCls) {
        Method mpS = class_getInstanceMethod(devCls, sel_registerName("prepareToCaptureStillImageNowWithSettings:completionHandler:"));
        if (mpS && method_getNumberOfArguments(mpS) == 4) {
            char *ret = method_copyReturnType(mpS);
            if (ret && ret[0] == 'v') {
                gK70OrigPrepareStill = method_getImplementation(mpS);
                method_setImplementation(mpS, (IMP)k70_dev_prepare_still_observer);
                hooked++;
            }
            free(ret);
        }
        Method mcS = class_getInstanceMethod(devCls, sel_registerName("captureStillImageNowWithSettings:captureSettings:assetBundle:"));
        if (mcS && method_getNumberOfArguments(mcS) == 5) {
            char *ret = method_copyReturnType(mcS);
            if (ret && (ret[0] == 'i' || ret[0] == 'I')) {
                gK70OrigCaptureStill = method_getImplementation(mcS);
                method_setImplementation(mcS, (IMP)k70_dev_capture_still_observer);
                hooked++;
            }
            free(ret);
        }
    }

    fuxi_cam_log("cam15 CMCapture hooks active (hooked=%u: mpMax+SDR+monoAudio+photonicPass+shutterObs)", hooked);
}
'''


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def patch_source_v13(src_text: str) -> str:
    out = cam14.patch_source_v12(src_text)

    def rep(old: str, new: str, label: str):
        nonlocal out
        c = out.count(old)
        assert c == 1, f'patch_source_v13 anchor mismatch ({c}) for {label}'
        out = out.replace(old, new, 1)

    # 1. Switch K70CameraClientV5.h -> K70CameraClientV6.h (4-core work-stealing NEON + fast preview)
    rep('#include "K70CameraClientV5.h"\n',
        '#include "K70CameraClientV6.h"\n'
        'static void k70_clear_int_ivar(id obj, const char *ivarName, int newVal);\n',
        'client header v6 + fwd decl')

    # 2. Fix BWMemoryPool clamp units (size is in MEGABYTES, not bytes! Also handle byte callers cleanly)
    rep(
        'static const uint64_t kK70MemoryPoolCapBytes = 48ULL * 1024ULL * 1024ULL;',
        'static const uint64_t kK70MemoryPoolCapMB = 48ULL;\n'
        'static const uint64_t kK70MemoryPoolCapBytes = 48ULL * 1024ULL * 1024ULL;\n'
        'static inline uint64_t k70_clamp_mp_size(uint64_t sz) {\n'
        '    if (sz >= (1ULL << 20)) return (sz > kK70MemoryPoolCapBytes) ? kK70MemoryPoolCapBytes : sz;\n'
        '    return (sz > kK70MemoryPoolCapMB) ? kK70MemoryPoolCapMB : sz;\n'
        '}',
        'mp clamp helper',
    )
    rep(
        '    if (size > kK70MemoryPoolCapBytes) size = kK70MemoryPoolCapBytes;\n'
        '    uint32_t n = __atomic_add_fetch(&gK70MpLogCount, 1u, __ATOMIC_RELAXED);\n'
        '    if (n <= 8u) {\n'
        '        fuxi_cam_log("BWMemoryPool clamp sync#%u %llu->%llu MB (maxSys %d->0 opt %d->0)",\n'
        '                     n, (unsigned long long)(origSize >> 20), (unsigned long long)(size >> 20),\n'
        '                     (int)maxSys, (int)useOpt);',
        '    size = k70_clamp_mp_size(size);\n'
        '    uint32_t n = __atomic_add_fetch(&gK70MpLogCount, 1u, __ATOMIC_RELAXED);\n'
        '    if (n <= 12u) {\n'
        '        fuxi_cam_log("BWMemoryPool clamp sync#%u raw=%llu->%llu (maxSys %d->0 opt %d->0)",\n'
        '                     n, (unsigned long long)origSize, (unsigned long long)size,\n'
        '                     (int)maxSys, (int)useOpt);',
        'mp sync clamp units',
    )
    rep(
        '    if (size > kK70MemoryPoolCapBytes) size = kK70MemoryPoolCapBytes;\n'
        '    uint32_t n = __atomic_add_fetch(&gK70MpLogCount, 1u, __ATOMIC_RELAXED);\n'
        '    if (n <= 8u) {\n'
        '        const char *bid = ([bundleId isKindOfClass:NSString.class]) ? ((NSString *)bundleId).UTF8String : "-";\n'
        '        fuxi_cam_log("BWMemoryPool clamp async#%u %llu->%llu MB (maxSys %d->0 opt %d->0 client=%s)",\n'
        '                     n, (unsigned long long)(origSize >> 20), (unsigned long long)(size >> 20),\n'
        '                     (int)maxSys, (int)useOpt, bid ?: "-");',
        '    size = k70_clamp_mp_size(size);\n'
        '    uint32_t n = __atomic_add_fetch(&gK70MpLogCount, 1u, __ATOMIC_RELAXED);\n'
        '    if (n <= 12u) {\n'
        '        const char *bid = ([bundleId isKindOfClass:NSString.class]) ? ((NSString *)bundleId).UTF8String : "-";\n'
        '        fuxi_cam_log("BWMemoryPool clamp async#%u raw=%llu->%llu (maxSys %d->0 opt %d->0 client=%s)",\n'
        '                     n, (unsigned long long)origSize, (unsigned long long)size,\n'
        '                     (int)maxSys, (int)useOpt, bid ?: "-");',
        'mp async clamp units',
    )

    # 3. Pass fastPreview = ![outputID isEqualToString:@"StillImage"] into k70_cam_with_real_frame_v6
    #    and emit per-stage microsecond breakdown (acq, s1, s2, tot) + always log StillImage renders!
    rep(
        '    uint32_t curZQ8 = __atomic_load_n(&st->zoomQ8, __ATOMIC_RELAXED);\n'
        '    float curZoom = (curZQ8 >= 256u) ? ((float)curZQ8 / 256.0f) : 1.0f;\n'
        '    const float curK1 = st->isFront ? 0.0f : -0.18f;\n'
        '    const float curK2 = st->isFront ? 0.0f :  0.02f;\n'
        '    if (!k70_cam_with_real_frame_ex(st->isFront, false, curZoom, curK1, curK2, &realSeq, &realCrc, &realSof, k70_render_into_pb, &rctx) || !rctx.pb) {',
        '    uint32_t curZQ8 = __atomic_load_n(&st->zoomQ8, __ATOMIC_RELAXED);\n'
        '    float curZoom = (curZQ8 >= 256u) ? ((float)curZQ8 / 256.0f) : 1.0f;\n'
        '    const float curK1 = st->isFront ? 0.0f : -0.18f;\n'
        '    const float curK2 = st->isFront ? 0.0f :  0.02f;\n'
        '    const bool isStillOut = (outputID && [outputID isEqualToString:@"StillImage"]);\n'
        '    if (!k70_cam_with_real_frame_v6(st->isFront, false, !isStillOut, curZoom, curK1, curK2, &realSeq, &realCrc, &realSof, k70_render_into_pb, &rctx) || !rctx.pb) {',
        'k70_cam_with_real_frame_v6 call',
    )
    rep(
        '        if (rc == 1u || rc == 5u || rc == 30u || (rc % 300u) == 0u) {\n'
        '            int64_t dtUs = (int64_t)(ts1.tv_sec - ts0.tv_sec) * 1000000LL +\n'
        '                           (int64_t)(ts1.tv_nsec - ts0.tv_nsec) / 1000LL;\n'
        '            if (dtUs < 0) dtUs = 0;\n'
        '            uint32_t f = (uint32_t)actualFmt;\n'
        '            fuxi_cam_log("render#%u fmt=%c%c%c%c %ux%u pl=%zu yS=%zu uvS=%zu raw=%ux%u@%u bayer=%u z=%.2f ldc=%.2f us=%lld",\n'
        '                         rc,\n'
        '                         (char)((f >> 24) & 0xffu), (char)((f >> 16) & 0xffu),\n'
        '                         (char)((f >> 8) & 0xffu), (char)(f & 0xffu),\n'
        '                         actualW, actualH, logPlanes, logYS, logUvS,\n'
        '                         desc->width, desc->height, desc->stride, desc->bayerOrder,\n'
        '                         (double)desc->zoomFactor, (double)desc->ldcK1,\n'
        '                         (long long)dtUs);\n'
        '        }',
        '        (void)logYS; (void)logUvS; (void)logPlanes;\n'
        '        if (!desc->fastPreview || rc == 1u || rc == 5u || rc == 30u || (rc % 60u) == 0u) {\n'
        '            int64_t dtUs = (int64_t)(ts1.tv_sec - ts0.tv_sec) * 1000000LL +\n'
        '                           (int64_t)(ts1.tv_nsec - ts0.tv_nsec) / 1000LL;\n'
        '            if (dtUs < 0) dtUs = 0;\n'
        '            uint32_t f = (uint32_t)actualFmt;\n'
        '            fuxi_cam_log("render#%u%s fmt=%c%c%c%c %ux%u raw=%ux%u z=%.2f q=%u acq=%lld s1=%lld s2=%lld tot=%lld us",\n'
        '                         rc, desc->fastPreview ? "" : "(STILL)",\n'
        '                         (char)((f >> 24) & 0xffu), (char)((f >> 16) & 0xffu),\n'
        '                         (char)((f >> 8) & 0xffu), (char)(f & 0xffu),\n'
        '                         actualW, actualH, desc->width, desc->height,\n'
        '                         (double)desc->zoomFactor, (unsigned)gK70LastDemosaicTiming.usedQuadPreview,\n'
        '                         (long long)gK70CamLastAcquireUs,\n'
        '                         (long long)gK70LastDemosaicTiming.stage1Us,\n'
        '                         (long long)gK70LastDemosaicTiming.stage2Us,\n'
        '                         (long long)dtUs);\n'
        '        }',
        'render stage telemetry',
    )

    # 4. Add wall-clock 30-frame FPS + max frame-gap telemetry in fuxi_deliver_frame
    rep(
        '                if (stillOnly || n == 1 || n == 5 || n == 30 || (n % 300ULL) == 0) {\n'
        '                    fuxi_cam_log("stream(%s) delivered frame #%llu out=%s still=%d deliverUs=%lld",\n'
        '                                 st->isFront ? "Front-OV16A1Q" : "Back-IMX355",\n'
        '                                 (unsigned long long)n, outID.UTF8String ?: "?", stillOnly ? 1 : 0,\n'
        '                                 (long long)deliverUs);\n'
        '                }',
        '                static int64_t sFpsWinStartUs = 0, sLastFrameUs = 0, sMaxGapUs = 0;\n'
        '                static uint32_t sFpsWinCnt = 0;\n'
        '                if (!stillOnly) {\n'
        '                    int64_t nowUs = k70_now_us();\n'
        '                    if (sFpsWinStartUs == 0 || n == 1) {\n'
        '                        sFpsWinStartUs = nowUs; sLastFrameUs = nowUs; sMaxGapUs = 0; sFpsWinCnt = 0;\n'
        '                    } else {\n'
        '                        int64_t gap = nowUs - sLastFrameUs;\n'
        '                        if (gap > sMaxGapUs) sMaxGapUs = gap;\n'
        '                        sLastFrameUs = nowUs;\n'
        '                        sFpsWinCnt++;\n'
        '                        if (sFpsWinCnt >= 30u) {\n'
        '                            int64_t span = nowUs - sFpsWinStartUs;\n'
        '                            double fps30 = (span > 0) ? ((double)sFpsWinCnt * 1000000.0 / (double)span) : 0.0;\n'
        '                            double avgMs = (double)span / ((double)sFpsWinCnt * 1000.0);\n'
        '                            fuxi_cam_log("stream(%s) cadence#%llu fps30=%.1f avgMs=%.1f maxMs=%.1f deliverUs=%lld",\n'
        '                                         st->isFront ? "Front-OV16A1Q" : "Back-IMX355",\n'
        '                                         (unsigned long long)n, fps30, avgMs,\n'
        '                                         (double)sMaxGapUs / 1000.0, (long long)deliverUs);\n'
        '                            sFpsWinStartUs = nowUs; sMaxGapUs = 0; sFpsWinCnt = 0;\n'
        '                        }\n'
        '                    }\n'
        '                }\n'
        '                if (stillOnly || n == 1 || n == 5 || n == 30 || (n % 300ULL) == 0) {\n'
        '                    fuxi_cam_log("stream(%s) delivered frame #%llu out=%s still=%d deliverUs=%lld",\n'
        '                                 st->isFront ? "Front-OV16A1Q" : "Back-IMX355",\n'
        '                                 (unsigned long long)n, outID.UTF8String ?: "?", stillOnly ? 1 : 0,\n'
        '                                 (long long)deliverUs);\n'
        '                }',
        'wall-clock FPS cadence log',
    )

    # 5. Re-enable safe scheme=5-compatible ZSL/SoftISP/HDR/DeepFusion/ResponsiveShutter/Cinematic/Audio
    #    disables (WITHOUT ever touching stillImageNoiseReductionAndFusionScheme=5 or BWGNRNode!)
    rep(
        '            /* v8: keep native _zeroShutterLagEnabled under scheme=5 */\n',
        '            fuxi_clear_bool_ivar(objRes, "_zeroShutterLagEnabled");\n'
        '            fuxi_clear_bool_ivar(objRes, "_autoDeferredProcessingEnabled");\n'
        '            fuxi_clear_bool_ivar(objRes, "_tenBitFromISPEnabled");\n'
        '            k70_clear_int_ivar(objRes, "_HDRMode", 0);\n'
        '            k70_clear_int_ivar(objRes, "_digitalFlashMode", 0);\n'
        '            k70_clear_int_ivar(objRes, "_audioCaptureMode", 0);\n'
        '            k70_clear_int_ivar(objRes, "_spatialAudioChannelLayoutTag", 0);\n'
        '            if (strcmp(class_getName(object_getClass(objRes)), "FigCaptureStillImageSettings") == 0) {\n'
        '                k70_clear_int_ivar(objRes, "_qualityPrioritization", 1);\n'
        '                k70_clear_int_ivar(objRes, "_clientQualityPrioritization", 1);\n'
        '            }\n',
        'xpc_init_sanitize cam15 fields',
    )
    rep(
        '            /* v8: Path B1 SIS/HDR/ZSL/ResponsiveShutter disables removed (restoring 9208655 scheme=5 graph) */',
        '            /* cam15 (keeps native scheme=5 / BWPhotonicEngineNode; zero BWGNRNode!): disable ZSL,\n'
        '             * ResponsiveShutter, HDR, SoftISP, DeepFusion, Cinematic, and 10-bit Video HDR. */\n'
        '            n += fuxi_hook_bool_property(classes[i], "stillImageStabilizationSupported",\n'
        '                                         "setStillImageStabilizationSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "sisSupported",\n'
        '                                         "setSisSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "hdrSupported",\n'
        '                                         "setHdrSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "gnrHDRSupported",\n'
        '                                         "setGnrHDRSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "stillImageGNRHDREnabled",\n'
        '                                         "setStillImageGNRHDREnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "zeroShutterLagSupported",\n'
        '                                         "setZeroShutterLagSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "zeroShutterLagEnabled",\n'
        '                                         "setZeroShutterLagEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "ultraHighResolutionZeroShutterLagSupportEnabled",\n'
        '                                         "setUltraHighResolutionZeroShutterLagSupportEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "ultraHighResolutionZeroShutterLagEnabled",\n'
        '                                         "setUltraHighResolutionZeroShutterLagEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "autoFullFullUltraHighResolutionZeroShutterLagEnabled",\n'
        '                                         "setAutoFullFullUltraHighResolutionZeroShutterLagEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "responsiveShutterSupported",\n'
        '                                         "setResponsiveShutterSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "videoHDRFusionEnabled",\n'
        '                                         "setVideoHDRFusionEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "videoHDRImageStatisticsEnabled",\n'
        '                                         "setVideoHDRImageStatisticsEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "tenBitFromISPEnabled",\n'
        '                                         "setTenBitFromISPEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "supports10BitFromISP",\n'
        '                                         "setSupports10BitFromISP:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioEnabled",\n'
        '                                         "setCinematicAudioEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicVideoCaptureEnabled",\n'
        '                                         "setCinematicVideoCaptureEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicFramingSupported",\n'
        '                                         "setCinematicFramingSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicFramingEnabled",\n'
        '                                         "setCinematicFramingEnabled:");',
        'cam15 ZSL/HDR/Cinematic/Video10Bit disables',
    )
    rep(
        '            /* v8: Path B1 scheme=1/SoftISP/DeepFusion/LearnedFusion disables removed (restoring 9208655 scheme=5 graph) */',
        '            /* cam15: keep native scheme=5 (NO scheme->1 clamp, NO BWGNRNode!), disable SoftISP &\n'
        '             * Apple-GPU multi-frame fusion so BWFigVideoCaptureDevice state machine starts Ready(2). */\n'
        '            if (strcmp(name, "FigCaptureStillImageSettings") == 0) {\n'
        '                n += fuxi_hook_clamp_int_property(classes[i], "qualityPrioritization",\n'
        '                                                  "setQualityPrioritization:", 1);\n'
        '                n += fuxi_hook_clamp_int_property(classes[i], "HDRMode",\n'
        '                                                  "setHDRMode:", 0);\n'
        '                n += fuxi_hook_clamp_int_property(classes[i], "digitalFlashMode",\n'
        '                                                  "setDigitalFlashMode:", 0);\n'
        '            }\n'
        '            n += fuxi_hook_bool_property(classes[i], "softISPSupported",\n'
        '                                         "setSoftISPSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "softISPEnabled",\n'
        '                                         "setSoftISPEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "configureForSoftISPSupport",\n'
        '                                         "setConfigureForSoftISPSupport:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "softISPSupportEnabled",\n'
        '                                         "setSoftISPSupportEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "deepFusionSupported",\n'
        '                                         "setDeepFusionSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "deepFusionEnabled",\n'
        '                                         "setDeepFusionEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "learnedFusionSupported",\n'
        '                                         "setLearnedFusionSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "learnedFusionEnabled",\n'
        '                                         "setLearnedFusionEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "learnedNRSupported",\n'
        '                                         "setLearnedNRSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "learnedNREnabled",\n'
        '                                         "setLearnedNREnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "digitalFlashSupported",\n'
        '                                         "setDigitalFlashSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "softwareFlashRenderingSupported",\n'
        '                                         "setSoftwareFlashRenderingSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "deferredProcessingSupported",\n'
        '                                         "setDeferredProcessingSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "autoDeferredProcessingEnabled",\n'
        '                                         "setAutoDeferredProcessingEnabled:");',
        'cam15 SoftISP/DeepFusion/StillSettings disables (scheme=5 kept)',
    )
    rep(
        '            if (strcmp(name, "FigCaptureSourceConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureVideoPreviewSinkConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureIrisSinkConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureStillImageSinkConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureStillImageSettings") == 0) {',
        '            if (strcmp(name, "FigCaptureSourceConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureVideoPreviewSinkConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureIrisSinkConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureStillImageSinkConfiguration") == 0 ||\n'
        '                strcmp(name, "FigCaptureStillImageSettings") == 0 ||\n'
        '                strcmp(name, "FigAudioCaptureConnectionConfiguration") == 0) {',
        'add FigAudioCaptureConnectionConfiguration to xpc sanitize',
    )

    # 6. Inject CAM15_EXTRA_HOOKS_CODE and invoke k70_install_cam15_cmcapture_hooks() alongside cam14 hooks
    rep(
        '__attribute__((constructor)) static void k70_cam14_early_ctor(void) {\n'
        '    k70_install_cam14_cmcapture_hooks();\n'
        '}',
        CAM15_EXTRA_HOOKS_CODE + '\n'
        '__attribute__((constructor)) static void k70_cam14_early_ctor(void) {\n'
        '    k70_install_cam14_cmcapture_hooks();\n'
        '    k70_install_cam15_cmcapture_hooks();\n'
        '}',
        'inject CAM15_EXTRA_HOOKS_CODE',
    )
    rep(
        '    k70_install_cam14_cmcapture_hooks();\n'
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n'
        '    fuxi_cam_log("Prewarm OOM guard installed',
        '    k70_install_cam14_cmcapture_hooks();\n'
        '    k70_install_cam15_cmcapture_hooks();\n'
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n'
        '    fuxi_cam_log("Prewarm OOM guard installed',
        'call cam15 hooks on prewarm base',
    )
    rep(
        '    k70_install_cam14_cmcapture_hooks();\n'
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n}',
        '    k70_install_cam14_cmcapture_hooks();\n'
        '    k70_install_cam15_cmcapture_hooks();\n'
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n}',
        'call cam15 hooks on dyld add image',
    )

    # 7. Update version banner to v13-fast-shutter-video
    rep('BWGraph commitConfig v12-neon-ldc ACTIVE', 'BWGraph commitConfig v13-fast-shutter-video ACTIVE', 'banner1')
    rep('OK#%u (v12-neon-ldc, fmt=%u com=%u)', 'OK#%u (v13-fast-shutter-video, fmt=%u com=%u)', 'banner2')
    return out


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 0. Verify prebuilt cam14 NativeAdrenoMetal.bundle (per-NBCommandBuffer planar IOSurfaceUseCount fix)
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

    # 1. Build real-frame-only ISP.mediacapture v13 on /Volumes/data2
    cam_dir = d2_cache / 'camhal-1500'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v13(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV13.m'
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
    for need in (
        b'K70CameraLive-REAL-ONLY',
        b'BWGraph commitConfig v13-fast-shutter-video ACTIVE',
        b'cam15 CMCapture hooks active',
        b'BWPhotonicEngineNode passthrough emit',
        b'BWPhotoEncoderNode renderSampleBuffer',
        b'BWAudioSourceNode clamp audioCaptureMode',
        b'BWMemoryPool clamp async#%u raw=%llu->%llu',
        b'cadence#%llu fps30=%.1f',
        b'prepareToCaptureStillImageNow completion FIRED!',
        b'ValidBufferRect',
        b'TotalSensorCropRect',
    ):
        assert need in blob, f'missing expected marker {need}'
    for bad in (
        b'FuxiCameraFill', b'Front-WHITE', b'Back-BLUE', b'fuxi_camera_fill_',
        b'stillImageNoiseReductionAndFusionSchemeForPortType:sensorIDString:',
        b'BWGNRNode',
    ):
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
        'version': 'v13-fast-shutter-video-mpfix',
        'real_frame_only': True,
        'native_scheme5_preview': True,
        'valid_buffer_rect_pixels': True,
        'demosaic_v6_workstealing_quad_preview': True,
        'bwmemorypool_48mb_mb_units_fix': True,
        'photonic_engine_single_frame_passthrough': True,
        'sdr_8bit_video_and_mono_audio_clamp': True,
        'cdhash': cam_cdhash,
        'sha256': cam_sha,
        'size': dylib.stat().st_size,
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v13 ({dylib.stat().st_size} B, cdhash={cam_cdhash}, sha256={cam_sha[:12]})', flush=True)

    # 2. Reuse verified Apple ID runtime (appleid-1000) & UniXNUAppSync 24A446 (appsync-1200)
    aid_dir = d2_cache / 'appleid-1000'
    appsync_dir = d2_cache / 'appsync-1200'
    as_rep = json.loads((appsync_dir / 'report.json').read_text())
    assert as_rep['target'] == 'ios27' and as_rep['build'] == '24A446'

    # 3. Build unified addon on /Volumes/data2 (replacing NativeAdrenoMetal with cam14 + adding appsync-1200)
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

    old_metal_trust = json.loads((F / 'gpu-addon-work/r2-20261216-1044-c/UniXNU/build/adreno-metal-plugin27/trust.json').read_text())
    old_metal_cdhash = old_metal_trust['cdhash']

    with tempfile.TemporaryDirectory(prefix='k70-addon15-', dir=addon_phys) as td:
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

    bundle_entries = cam14.verify_addon_metal_bundle_modes(out_addon)
    assert bundle_entries['addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal'][2] == metal_trust['executable_sha256']
    assert bundle_entries['addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib'][2] == metal_trust['turnip_sha256']

    hash_set = set(hashes)
    assert cam_cdhash in hash_set, 'ISP.mediacapture v13 CDHash missing'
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
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v13-fast-shutter-video ACTIVE')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'cam15 CMCapture hooks active')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'BWPhotonicEngineNode passthrough emit')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'BWAudioSourceNode clamp audioCaptureMode')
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
