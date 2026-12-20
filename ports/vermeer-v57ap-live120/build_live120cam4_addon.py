"""Build unified production addon r2-20261216-1149-camlive0120 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v4:
  * K70CameraDemosaicV2.h (2.80 ms/frame LUT demosaic, EMA AWB, zero mock fallback)
  * K70CameraClientV2.h (strict AppleCameraUserClient IPC, zero fallback)
  * Complete CIContext Metal->SW guard (eliminates CoreImage+0x1a82c FAR=0x28 SIGSEGV)
  * Precompilation-queue guard on com.apple.coremedia.precompilation (skips loading 11
    Apple-GPU-only /System/Library/VideoProcessors/*.bundle + CVAVideoPipelineLibrary/CCPortrait
    + PTEffect/PTRenderPipeline/BWRedEyeReductionController/CMImagingShadersPrecompilation,
    eliminating the 560 MB InactiveHard 150 MB Jetsam OOM crash-loop every 18s!)
  * AudioRemix / CinematicAudio guard (disables cinematicAudioCaptureSupported/Enabled and
    stubs AudioRemixSessionManager so SoundAnalysis -> MIL2BNNS -> _BNNSGraphContextMakeStreaming
    never SIGSEGVs at FAR=0x300 when opening Camera.app!)
- Apple ID / iCloud / App Store runtime:
  * libFuxiAppleID.dylib + Redwood arm64e fuxi-anisetted (127.0.0.1:6969) + --akd-mobile-tmp
  * etc/absinthe-relay.txt -> <HOST_LAN_IP>:16969 (this Mac's native macOS AAAbsintheSigner relay)
- Stages 100% on /Volumes/data2 (0 MB on /Volumes/data)."""
from pathlib import Path
import hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile, zlib

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'ports/vermeer-v57ap-full/scripts'))
import build_k70_camera_hal as hal
sys.path.insert(0, str(D))
import build_live120cam1_addon as cam1
import build_live120cam3_addon as cam3

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive0120'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

PREWARM_AND_REMIX_GUARD_CODE = r'''
static IMP gK70OrigBundleWithPath = NULL;
static IMP gK70OrigInfPrepare = NULL;
static IMP gK70OrigVcInit = NULL;
static IMP gK70OrigAdpceInit = NULL;
static volatile int gK70PrewarmBaseHooked = 0;

static bool k70_is_precompilation_queue(void) {
    const char *lbl = dispatch_queue_get_label(DISPATCH_CURRENT_QUEUE_LABEL);
    return lbl && strcmp(lbl, "com.apple.coremedia.precompilation") == 0;
}

static intptr_t k70_noop_zero(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return 0;
}

static bool k70_ret_encoding_safe_zero(const char *enc) {
    if (!enc || !enc[0]) return false;
    switch (enc[0]) {
        case 'v': case 'c': case 'C': case 's': case 'S':
        case 'i': case 'I': case 'l': case 'L': case 'q': case 'Q':
        case 'B': case '@': case '#': case '^':
            return true;
        default:
            return false;
    }
}

static id k70_bundle_with_path(id self, SEL _cmd, NSString *path) {
    if (path && k70_is_precompilation_queue() &&
        [path containsString:@"/VideoProcessors/"]) {
        return nil;
    }
    if (gK70OrigBundleWithPath) {
        return ((id (*)(id, SEL, id))gK70OrigBundleWithPath)(self, _cmd, path);
    }
    return nil;
}

static int k70_inf_prepare_for_format_provider(id self, SEL _cmd, id provider) {
    if (k70_is_precompilation_queue()) {
        return 0;
    }
    if (gK70OrigInfPrepare) {
        return ((int (*)(id, SEL, id))gK70OrigInfPrepare)(self, _cmd, provider);
    }
    return 0;
}

static id k70_vcproc_init(id self, SEL _cmd) {
    if (k70_is_precompilation_queue()) {
        return nil;
    }
    if (gK70OrigVcInit) {
        return ((id (*)(id, SEL))gK70OrigVcInit)(self, _cmd);
    }
    return self;
}

static id k70_adpce_init(id self, SEL _cmd, NSInteger prio, id params) {
    if (k70_is_precompilation_queue()) {
        return nil;
    }
    if (gK70OrigAdpceInit) {
        return ((id (*)(id, SEL, NSInteger, id))gK70OrigAdpceInit)(self, _cmd, prio, params);
    }
    return self;
}

static unsigned k70_hook_class_prewarm_methods(const char *clsName) {
    Class cls = objc_getClass(clsName);
    if (!cls) return 0;
    Class meta = object_getClass(cls);
    if (!meta) return 0;
    unsigned int cnt = 0;
    Method *ml = class_copyMethodList(meta, &cnt);
    unsigned hooked = 0;
    for (unsigned int i = 0; i < cnt; ++i) {
        const char *sname = sel_getName(method_getName(ml[i]));
        if (!sname) continue;
        if (strncasecmp(sname, "prewarm", 7) == 0 ||
            strncasecmp(sname, "precompile", 10) == 0 ||
            strstr(sname, "Prewarm") != NULL ||
            strstr(sname, "Precompile") != NULL) {
            if (method_getImplementation(ml[i]) != (IMP)k70_noop_zero &&
                k70_ret_encoding_safe_zero(method_getTypeEncoding(ml[i]))) {
                method_setImplementation(ml[i], (IMP)k70_noop_zero);
                hooked++;
            }
        }
    }
    free(ml);
    return hooked;
}

static void k70_install_dynamic_prewarm_and_remix_hooks(void) {
    static const char *kPrewarmClasses[] = {
        "CVAVideoPipelineLibrary",
        "CMImagingShadersPrecompilation",
        "BWRedEyeReductionController",
        "PTEffect",
        "PTRenderPipeline",
        "PTDisparityPostProcessing",
        "BWVideoDepthInferenceConfiguration",
        "BWPocketDetectionFFTProcessor",
    };
    unsigned total = 0;
    for (size_t i = 0; i < sizeof(kPrewarmClasses) / sizeof(kPrewarmClasses[0]); ++i) {
        total += k70_hook_class_prewarm_methods(kPrewarmClasses[i]);
    }
    if (total > 0) {
        fuxi_cam_log("prewarm-guard hooked %u class methods", total);
    }

    /* Guard ADPCEDisparityColorPipeline / VCProcessor init on precompilation queue. */
    Class vc = objc_getClass("VCProcessor");
    if (vc && !gK70OrigVcInit) {
        Method m = class_getInstanceMethod(vc, sel_registerName("init"));
        if (m && method_getImplementation(m) != (IMP)k70_vcproc_init) {
            gK70OrigVcInit = method_getImplementation(m);
            method_setImplementation(m, (IMP)k70_vcproc_init);
        }
    }
    Class adpce = objc_getClass("ADPCEDisparityColorPipeline");
    if (adpce && !gK70OrigAdpceInit) {
        Method m = class_getInstanceMethod(adpce, sel_registerName("initWithInputPrioritization:andParameters:"));
        if (m && method_getImplementation(m) != (IMP)k70_adpce_init) {
            gK70OrigAdpceInit = method_getImplementation(m);
            method_setImplementation(m, (IMP)k70_adpce_init);
        }
    }

    /* Guard AudioRemixSessionManager (prevents SoundAnalysis -> MIL2BNNS -> _BNNSGraphContextMakeStreaming SIGSEGV FAR=0x300). */
    Class remix = objc_getClass("AudioRemixSessionManager");
    if (remix) {
        unsigned int cnt = 0;
        Method *ml = class_copyMethodList(remix, &cnt);
        unsigned rh = 0;
        for (unsigned int i = 0; i < cnt; ++i) {
            const char *sname = sel_getName(method_getName(ml[i]));
            if (!sname) continue;
            if (strcmp(sname, "startNewSessionBlocking") == 0 ||
                strncmp(sname, "submitAudioBuffer", 17) == 0 ||
                strncmp(sname, "finishAndGetResults", 19) == 0) {
                if (method_getImplementation(ml[i]) != (IMP)k70_noop_zero &&
                    k70_ret_encoding_safe_zero(method_getTypeEncoding(ml[i]))) {
                    method_setImplementation(ml[i], (IMP)k70_noop_zero);
                    rh++;
                }
            }
        }
        free(ml);
        if (rh > 0) {
            fuxi_cam_log("AudioRemixSessionManager BNNS crash guard installed (%u methods)", rh);
        }
    }
}

static void k70_install_prewarm_base_hooks(void) {
    int expected = 0;
    if (!__atomic_compare_exchange_n(&gK70PrewarmBaseHooked, &expected, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return;
    }
    Method mBundle = class_getClassMethod([NSBundle class], sel_registerName("bundleWithPath:"));
    if (mBundle) {
        gK70OrigBundleWithPath = method_getImplementation(mBundle);
        method_setImplementation(mBundle, (IMP)k70_bundle_with_path);
    }
    Class inf = objc_getClass("BWInferenceEngine");
    if (inf) {
        Method mPrep = class_getInstanceMethod(inf, sel_registerName("prepareForInferenceWithFormatProvider:"));
        if (mPrep) {
            gK70OrigInfPrepare = method_getImplementation(mPrep);
            method_setImplementation(mPrep, (IMP)k70_inf_prepare_for_format_provider);
        }
    }
    k70_install_dynamic_prewarm_and_remix_hooks();
    fuxi_cam_log("Prewarm OOM guard installed (bundle=%d inf=%d)",
                 gK70OrigBundleWithPath != NULL, gK70OrigInfPrepare != NULL);
}
'''


def patch_source_v4(src_text: str) -> str:
    out = cam3.patch_source_v3(src_text)

    # 1. Inject PREWARM_AND_REMIX_GUARD_CODE right before k70_ci_dyld_image_added and invoke from it + init
    dyld_anchor = 'static void k70_ci_dyld_image_added(const struct mach_header *mh, intptr_t slide) {\n    (void)mh; (void)slide;\n    if (!__atomic_load_n(&gK70CiHooked, __ATOMIC_RELAXED)) {\n        k70_install_ci_sw_hooks();\n    }\n}'
    assert out.count(dyld_anchor) == 1, 'dyld_anchor missing'
    out = out.replace(
        dyld_anchor,
        PREWARM_AND_REMIX_GUARD_CODE + '\n'
        'static void k70_ci_dyld_image_added(const struct mach_header *mh, intptr_t slide) {\n'
        '    (void)mh; (void)slide;\n'
        '    if (!__atomic_load_n(&gK70CiHooked, __ATOMIC_RELAXED)) {\n'
        '        k70_install_ci_sw_hooks();\n'
        '    }\n'
        '    k70_install_dynamic_prewarm_and_remix_hooks();\n'
        '}',
        1,
    )

    init_anchor = '    k70_install_ci_sw_hooks();\n    _dyld_register_func_for_add_image(k70_ci_dyld_image_added);'
    assert out.count(init_anchor) == 1, 'init_anchor missing'
    out = out.replace(
        init_anchor,
        '    k70_install_ci_sw_hooks();\n'
        '    k70_install_prewarm_base_hooks();\n'
        '    _dyld_register_func_for_add_image(k70_ci_dyld_image_added);',
        1,
    )

    # 2. Disable cinematicAudioCaptureSupported / cinematicAudioEnabled / cinematicAudioCapture
    remix_anchor = '            n += fuxi_hook_bool_property(classes[i], "redEyeReductionEnabled", "setRedEyeReductionEnabled:");'
    assert out.count(remix_anchor) == 1, 'remix_anchor missing'
    out = out.replace(
        remix_anchor,
        remix_anchor + '\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCaptureSupported", "setCinematicAudioCaptureSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioEnabled", "setCinematicAudioEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCapture", "setCinematicAudioCapture:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCaptureEnabled", "setCinematicAudioCaptureEnabled:");',
        1,
    )

    for bad in ('FuxiCameraFill', 'fuxi_camera_fill_', 'Front-WHITE', 'Back-BLUE', 'Front=WHITE', 'Back=BLUE'):
        assert bad not in out, f'forbidden mock identifier remained: {bad}'
    return out


def verify_ngpuadd2_member(addon_path: Path, want_name: str, want_substr: bytes) -> None:
    data = addon_path.read_bytes()
    assert data[:8] == b'NGPUADD2'
    count = struct.unpack_from('<I', data, 8)[0]
    at = 24
    for _ in range(count):
        plen, mode, size, packed = struct.unpack_from('<IIQQ', data, at)
        at += 24
        name = data[at:at + plen - 1].decode()
        at += (plen + 7) & ~7
        body = zlib.decompress(data[at:at + packed])
        assert len(body) == size
        at += (packed + 7) & ~7
        if name == want_name:
            assert want_substr in body, f'{want_name} missing expected content'
            return
    raise AssertionError(f'{want_name} missing from {addon_path}')


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    ani_bin = d2_cache / 'redwood-anisette/fuxi-anisetted'
    assert ani_bin.is_file(), f'missing {ani_bin}'

    # 1. Build real-frame-only ISP.mediacapture v4 on /Volumes/data2
    cam_dir = d2_cache / 'camhal-0120'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v4(src_in.read_text())
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV4.m'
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
    for need in (b'K70CameraLive-REAL-ONLY', b'CIContext Metal->SW guard installed',
                 b'Prewarm OOM guard installed', b'AudioRemixSessionManager BNNS crash guard'):
        assert need in blob, f'missing expected marker {need}'
    for bad in (b'FuxiCameraFill', b'Front-WHITE', b'Back-BLUE', b'fuxi_camera_fill_'):
        assert bad not in blob, f'forbidden string in binary: {bad}'
    subprocess.run(['codesign', '--force', '--sign', '-', '--pagesize', '4096',
                    '--identifier', BUNDLE_ID, str(dylib)], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(dylib)], check=True)
    info = subprocess.run(['codesign', '-dvvv', str(dylib)], capture_output=True, text=True, check=True)
    cam_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', info.stderr, re.M).group(1)
    (cam_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID, 'target': 'ios27', 'real_frame_only': True,
        'ci_sw_guard': True, 'prewarm_oom_guard': True, 'audio_remix_bnns_guard': True,
        'cdhash': cam_cdhash,
        'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v4 ({len(blob)} B, cdhash={cam_cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    # 2. Reuse verified appleid-0040 (same libFuxiAppleID.dylib + fuxi-anisetted + <HOST_LAN_IP>:16969)
    aid_dir = d2_cache / 'appleid-0040'
    aid_rep = json.loads((aid_dir / 'report.json').read_text())
    lib_cdhash = aid_rep['cdhashes']['libFuxiAppleID.dylib']
    ani_cdhash = aid_rep['cdhashes']['fuxi-anisetted']
    relay_txt = (aid_dir / 'etc/absinthe-relay.txt').read_text().strip()
    assert relay_txt == ABSINTHE_RELAY, relay_txt

    # 3. Stage addon work dir on /Volumes/data2 symlinked from gpu-addon-work/<TAG>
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

    # 4. Pack unified gpuaddon + signed launchd.plist + owner.trustcache + etc/absinthe-relay.txt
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

    rep = json.loads((A / f'k70-{TAG}-addon.json').read_text())
    hashes = set(rep['cdhashes'])
    for label, h in (('ISP.mediacapture v4', cam_cdhash), ('libFuxiAppleID.dylib', lib_cdhash), ('fuxi-anisetted', ani_cdhash)):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'Prewarm OOM guard installed')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
