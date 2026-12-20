"""Build unified production addon r2-20261216-1149-camlive0135 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v5:
  * All v4 fixes (K70CameraDemosaicV2, K70CameraClientV2, CIContext Metal->SW guard,
    NSBundle VideoProcessors prewarm guard, class prewarm guards, AudioRemixSessionManager BNNS guard)
  * PLUS instance-method prewarm guard on BWInferenceEngine & BWInferenceScheduler
    (blocks 0x1b075c774 -[BWInferenceEngine prewarm...] which launched Espresso + MPSNeuralNetwork
    right after BWLoadProcessorBundle and spiked cameracaptured from 21 MB -> 558 MB -> Jetsam kill!)
- Apple ID / iCloud / App Store runtime:
  * libFuxiAppleID.dylib + Redwood arm64e fuxi-anisetted (127.0.0.1:6969) + --akd-mobile-tmp
  * etc/absinthe-relay.txt -> <HOST_LAN_IP>:16969
- Stages 100% on /Volumes/data2 (0 MB on /Volumes/data)."""
from pathlib import Path
import hashlib, json, os, re, shutil, subprocess, sys, tempfile

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'ports/vermeer-v57ap-full/scripts'))
import build_k70_camera_hal as hal
sys.path.insert(0, str(D))
import build_live120cam4_addon as cam4

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive0135'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

INSTANCE_PREWARM_HOOK_CODE = r'''
static unsigned k70_hook_instance_prewarm_methods(const char *clsName) {
    Class cls = objc_getClass(clsName);
    if (!cls) return 0;
    unsigned int cnt = 0;
    Method *ml = class_copyMethodList(cls, &cnt);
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
'''


def patch_source_v5(src_text: str) -> str:
    out = cam4.patch_source_v4(src_text)
    anchor = 'static void k70_install_dynamic_prewarm_and_remix_hooks(void) {'
    assert out.count(anchor) == 1, 'anchor missing'
    out = out.replace(anchor, INSTANCE_PREWARM_HOOK_CODE + '\n' + anchor, 1)

    call_anchor = '    if (total > 0) {\n        fuxi_cam_log("prewarm-guard hooked %u class methods", total);\n    }'
    assert out.count(call_anchor) == 1, 'call_anchor missing'
    out = out.replace(
        call_anchor,
        '    static const char *kInstancePrewarmClasses[] = {\n'
        '        "BWInferenceEngine",\n'
        '        "BWInferenceScheduler",\n'
        '        "BWRedEyeReductionController",\n'
        '        "CMImagingShadersPrecompilation",\n'
        '    };\n'
        '    unsigned itotal = 0;\n'
        '    for (size_t i = 0; i < sizeof(kInstancePrewarmClasses) / sizeof(kInstancePrewarmClasses[0]); ++i) {\n'
        '        itotal += k70_hook_instance_prewarm_methods(kInstancePrewarmClasses[i]);\n'
        '    }\n'
        '    if (total > 0 || itotal > 0) {\n'
        '        fuxi_cam_log("prewarm-guard hooked %u class + %u instance methods", total, itotal);\n'
        '    }',
        1,
    )
    return out


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30

    cam_dir = d2_cache / 'camhal-0135'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v5(src_in.read_text())
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV5.m'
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
                 b'Prewarm OOM guard installed', b'AudioRemixSessionManager BNNS crash guard',
                 b'class + %u instance methods'):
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
        'ci_sw_guard': True, 'prewarm_oom_guard': True, 'inference_prewarm_guard': True,
        'audio_remix_bnns_guard': True, 'cdhash': cam_cdhash,
        'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v5 ({len(blob)} B, cdhash={cam_cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    aid_dir = d2_cache / 'appleid-0040'
    aid_rep = json.loads((aid_dir / 'report.json').read_text())
    lib_cdhash = aid_rep['cdhashes']['libFuxiAppleID.dylib']
    ani_cdhash = aid_rep['cdhashes']['fuxi-anisetted']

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

    rep = json.loads((A / f'k70-{TAG}-addon.json').read_text())
    hashes = set(rep['cdhashes'])
    for label, h in (('ISP.mediacapture v5', cam_cdhash), ('libFuxiAppleID.dylib', lib_cdhash), ('fuxi-anisetted', ani_cdhash)):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    cam4.verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'class + %u instance methods')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
