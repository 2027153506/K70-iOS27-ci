"""Build unified production addon r2-20261216-1149-camlive0040 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v3:
  * K70CameraDemosaicV2.h (2.80 ms/frame LUT demosaic, EMA AWB, zero mock fallback)
  * K70CameraClientV2.h (strict AppleCameraUserClient IPC, zero fallback)
  * Complete CIContext Metal->SW guard (+isMetalAvailable=NO, +contextWithMTLDevice/Queue -> SW,
    +internalContextWithMTLDevice/Queue -> +internalSWContextWithOptions, -initWithMTLDevice/Queue -> SW,
    +loadArchive* / -loadArchive* -> NO) installed immediately + via _dyld_register_func_for_add_image
    to 100% eliminate CoreImage+0x1a82c (FAR 0x28) SIGSEGV in redeye_repair / PortraitFilters!
- Apple ID / iCloud / App Store runtime:
  * libFuxiAppleID.dylib + Redwood arm64e fuxi-anisetted (127.0.0.1:6969) + --akd-mobile-tmp
  * etc/absinthe-relay.txt -> <HOST_LAN_IP>:16969 (this Mac's native macOS AAAbsintheSigner relay,
    fixing setup.icloud.com/setup/signin/v2/login HTTP 400 reason=3005!)
- Stages 100% on /Volumes/data2 (0 MB on /Volumes/data)."""
from pathlib import Path
import hashlib, json, os, re, shutil, subprocess, sys, tempfile

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'ports/vermeer-v57ap-full/scripts'))
import build_k70_camera_hal as hal
sys.path.insert(0, str(D))
import build_live120cam1_addon as cam1

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive0040'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

CI_SW_GUARD_CODE = r'''
#include <mach-o/dyld.h>

static IMP gK70OrigCiCtxWithOpts = NULL;
static IMP gK70OrigCiInitWithOpts = NULL;
static IMP gK70OrigCiIntSwWithOpts = NULL;
static volatile int gK70CiHooked = 0;

static NSString *k70_ci_sw_key(void) {
    static NSString *k = nil;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        NSString * __unsafe_unretained *sym = (NSString * __unsafe_unretained *)dlsym(RTLD_DEFAULT, "kCIContextUseSoftwareRenderer");
        if (sym && *sym) k = [*sym copy];
        else k = @"software_renderer";
    });
    return k;
}

static NSDictionary *k70_ci_force_sw_opts(NSDictionary *opts) {
    NSMutableDictionary *m = [opts isKindOfClass:NSDictionary.class]
        ? [opts mutableCopy] : [NSMutableDictionary dictionary];
    m[k70_ci_sw_key()] = @YES;
    /* Strip any explicit GPU/Metal keys that could conflict with SW renderer. */
    [m removeObjectForKey:@"kCIContextMetalDevice"];
    [m removeObjectForKey:@"metal_device"];
    [m removeObjectForKey:@"kCIContextMetalCommandQueue"];
    return m;
}

static BOOL k70_ci_return_no(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return NO;
}

static BOOL k70_ci_archive_no1(id self, SEL _cmd, id a1) {
    (void)self; (void)_cmd; (void)a1;
    return NO;
}

static BOOL k70_ci_archive_no2(id self, SEL _cmd, id a1, id a2) {
    (void)self; (void)_cmd; (void)a1; (void)a2;
    return NO;
}

static id k70_ci_ctx_noargs(id self, SEL _cmd) {
    (void)_cmd;
    if (gK70OrigCiCtxWithOpts) {
        return ((id (*)(id, SEL, id))gK70OrigCiCtxWithOpts)(
            self, sel_registerName("contextWithOptions:"), k70_ci_force_sw_opts(nil));
    }
    return nil;
}

static id k70_ci_ctx_with_opts(id self, SEL _cmd, NSDictionary *opts) {
    if (gK70OrigCiCtxWithOpts) {
        return ((id (*)(id, SEL, id))gK70OrigCiCtxWithOpts)(self, _cmd, k70_ci_force_sw_opts(opts));
    }
    return nil;
}

static id k70_ci_ctx_with_mtl1(id self, SEL _cmd, id mtlObj) {
    (void)_cmd; (void)mtlObj;
    if (gK70OrigCiCtxWithOpts) {
        return ((id (*)(id, SEL, id))gK70OrigCiCtxWithOpts)(
            self, sel_registerName("contextWithOptions:"), k70_ci_force_sw_opts(nil));
    }
    return nil;
}

static id k70_ci_ctx_with_mtl2(id self, SEL _cmd, id mtlObj, NSDictionary *opts) {
    (void)_cmd; (void)mtlObj;
    if (gK70OrigCiCtxWithOpts) {
        return ((id (*)(id, SEL, id))gK70OrigCiCtxWithOpts)(
            self, sel_registerName("contextWithOptions:"), k70_ci_force_sw_opts(opts));
    }
    return nil;
}

static void *k70_ci_int_mtl2(id self, SEL _cmd, id mtlObj, NSDictionary *opts) {
    (void)_cmd; (void)mtlObj;
    if (gK70OrigCiIntSwWithOpts) {
        return ((void *(*)(id, SEL, id))gK70OrigCiIntSwWithOpts)(
            self, sel_registerName("internalSWContextWithOptions:"), k70_ci_force_sw_opts(opts));
    }
    return NULL;
}

static id k70_ci_init_with_opts(id self, SEL _cmd, NSDictionary *opts) {
    if (gK70OrigCiInitWithOpts) {
        return ((id (*)(id, SEL, id))gK70OrigCiInitWithOpts)(self, _cmd, k70_ci_force_sw_opts(opts));
    }
    return self;
}

static id k70_ci_init_with_mtl2(id self, SEL _cmd, id mtlObj, NSDictionary *opts) {
    (void)_cmd; (void)mtlObj;
    if (gK70OrigCiInitWithOpts) {
        return ((id (*)(id, SEL, id))gK70OrigCiInitWithOpts)(
            self, sel_registerName("initWithOptions:"), k70_ci_force_sw_opts(opts));
    }
    return self;
}

static void k70_install_ci_sw_hooks(void) {
    if (__atomic_load_n(&gK70CiHooked, __ATOMIC_ACQUIRE)) return;
    Class ci = objc_getClass("CIContext");
    if (!ci) return;
    int expected = 0;
    if (!__atomic_compare_exchange_n(&gK70CiHooked, &expected, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return;
    }
    Class mc = object_getClass(ci);
    unsigned hooked = 0;

    Method mCtxOpts = class_getClassMethod(ci, sel_registerName("contextWithOptions:"));
    if (mCtxOpts) {
        gK70OrigCiCtxWithOpts = method_getImplementation(mCtxOpts);
        method_setImplementation(mCtxOpts, (IMP)k70_ci_ctx_with_opts);
        hooked++;
    }
    Method mInitOpts = class_getInstanceMethod(ci, sel_registerName("initWithOptions:"));
    if (mInitOpts) {
        gK70OrigCiInitWithOpts = method_getImplementation(mInitOpts);
        method_setImplementation(mInitOpts, (IMP)k70_ci_init_with_opts);
        hooked++;
    }
    Method mIntSw = class_getClassMethod(ci, sel_registerName("internalSWContextWithOptions:"));
    if (mIntSw) {
        gK70OrigCiIntSwWithOpts = method_getImplementation(mIntSw);
    }

    const struct { const char *sel; IMP imp; bool isClass; } kHooks[] = {
        { "isMetalAvailable", (IMP)k70_ci_return_no, true },
        { "context", (IMP)k70_ci_ctx_noargs, true },
        { "contextWithMTLDevice:", (IMP)k70_ci_ctx_with_mtl1, true },
        { "contextWithMTLDevice:options:", (IMP)k70_ci_ctx_with_mtl2, true },
        { "contextWithMTLCommandQueue:", (IMP)k70_ci_ctx_with_mtl1, true },
        { "contextWithMTLCommandQueue:options:", (IMP)k70_ci_ctx_with_mtl2, true },
        { "internalContextWithMTLDevice:options:", (IMP)k70_ci_int_mtl2, true },
        { "internalContextWithMTLCommandQueue:options:", (IMP)k70_ci_int_mtl2, true },
        { "loadArchive:", (IMP)k70_ci_archive_no1, true },
        { "loadArchiveWithURL:", (IMP)k70_ci_archive_no1, true },
        { "loadArchiveWithName:fromURL:", (IMP)k70_ci_archive_no2, true },
        { "initWithMTLDevice:options:", (IMP)k70_ci_init_with_mtl2, false },
        { "initWithMTLCommandQueue:options:", (IMP)k70_ci_init_with_mtl2, false },
        { "loadArchive:", (IMP)k70_ci_archive_no1, false },
        { "loadArchiveWithURL:", (IMP)k70_ci_archive_no1, false },
        { "loadArchiveWithName:fromURL:", (IMP)k70_ci_archive_no2, false },
    };
    for (size_t i = 0; i < sizeof(kHooks) / sizeof(kHooks[0]); ++i) {
        Method m = kHooks[i].isClass
            ? class_getClassMethod(ci, sel_registerName(kHooks[i].sel))
            : class_getInstanceMethod(ci, sel_registerName(kHooks[i].sel));
        if (m) {
            method_setImplementation(m, kHooks[i].imp);
            hooked++;
        }
    }
    (void)mc;
    fuxi_cam_log("CIContext Metal->SW guard installed (%u methods, swKey=%s)",
                 hooked, k70_ci_sw_key().UTF8String ?: "?");
}

static void k70_ci_dyld_image_added(const struct mach_header *mh, intptr_t slide) {
    (void)mh; (void)slide;
    if (!__atomic_load_n(&gK70CiHooked, __ATOMIC_RELAXED)) {
        k70_install_ci_sw_hooks();
    }
}
'''

def patch_source_v3(src_text: str) -> str:
    out = cam1.patch_source_v2(src_text)
    anchor = 'static void fuxi_hook_m2m_and_graph_diag(void) {\n    NSSetUncaughtExceptionHandler(&fuxi_uncaught_exception_handler);'
    assert out.count(anchor) == 1, 'fuxi_hook_m2m_and_graph_diag anchor missing'
    out = out.replace(
        anchor,
        CI_SW_GUARD_CODE + '\n' + anchor + '\n'
        '    k70_install_ci_sw_hooks();\n'
        '    _dyld_register_func_for_add_image(k70_ci_dyld_image_added);',
        1,
    )
    red_eye_anchor = '            n += fuxi_hook_bool_property(classes[i], "deferredProcessingSupported",\n                                         "setDeferredProcessingSupported:");'
    assert out.count(red_eye_anchor) == 1, 'red_eye_anchor missing'
    out = out.replace(
        red_eye_anchor,
        red_eye_anchor + '\n'
        '            n += fuxi_hook_bool_property(classes[i], "redEyeReductionSupported", "setRedEyeReductionSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "redEyeReductionEnabled", "setRedEyeReductionEnabled:");',
        1,
    )
    for bad in ('FuxiCameraFill', 'fuxi_camera_fill_', 'Front-WHITE', 'Back-BLUE', 'Front=WHITE', 'Back=BLUE'):
        assert bad not in out, f'forbidden mock identifier remained: {bad}'
    return out


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    ani_bin = d2_cache / 'redwood-anisette/fuxi-anisetted'
    assert ani_bin.is_file(), f'missing {ani_bin}'

    # 1. Build real-frame-only ISP.mediacapture v3 (with CIContext Metal->SW guard) on /Volumes/data2
    cam_dir = d2_cache / 'camhal-0040'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v3(src_in.read_text())
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV3.m'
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
    assert b'K70CameraLive-REAL-ONLY' in blob and b'CIContext Metal->SW guard installed' in blob
    for bad in (b'FuxiCameraFill', b'Front-WHITE', b'Back-BLUE', b'fuxi_camera_fill_'):
        assert bad not in blob, f'forbidden string in binary: {bad}'
    subprocess.run(['codesign', '--force', '--sign', '-', '--pagesize', '4096',
                    '--identifier', BUNDLE_ID, str(dylib)], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(dylib)], check=True)
    info = subprocess.run(['codesign', '-dvvv', str(dylib)], capture_output=True, text=True, check=True)
    cam_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', info.stderr, re.M).group(1)
    (cam_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID, 'target': 'ios27', 'real_frame_only': True,
        'ci_sw_guard': True, 'cdhash': cam_cdhash,
        'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v3 ({len(blob)} B, cdhash={cam_cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    # 2. Build & sign Apple ID runtime with --absinthe-relay <HOST_LAN_IP>:16969
    aid_dir = d2_cache / 'appleid-0040'
    subprocess.run([
        sys.executable, '-B', str(ROOT / 'src/UniXNU-fuxi/scripts/build-appleid-userspace.py'),
        str(aid_dir), 'ios27',
        '--anisetted-bin', str(ani_bin),
        '--absinthe-relay', ABSINTHE_RELAY,
    ], check=True)
    aid_rep = json.loads((aid_dir / 'report.json').read_text())
    lib_cdhash = aid_rep['cdhashes']['libFuxiAppleID.dylib']
    ani_cdhash = aid_rep['cdhashes']['fuxi-anisetted']
    relay_txt = (aid_dir / 'etc/absinthe-relay.txt').read_text().strip()
    assert relay_txt == ABSINTHE_RELAY, relay_txt
    print(f'Apple ID runtime ready: lib={lib_cdhash}, ani={ani_cdhash}, relay={relay_txt}', flush=True)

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
    for label, h in (('ISP.mediacapture v3', cam_cdhash), ('libFuxiAppleID.dylib', lib_cdhash), ('fuxi-anisetted', ani_cdhash)):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_bytes = (A / f'k70-{TAG}.gpuaddon').read_bytes()
    assert b'etc/absinthe-relay.txt' in addon_bytes and ABSINTHE_RELAY.encode() in addon_bytes, 'missing absinthe-relay.txt in gpuaddon!'
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
