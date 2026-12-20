"""Build unified production addon r2-20261216-1149-camlive0118 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v8 (ROOT-CAUSE FIX FOR BWGraph.m:1397 / -666!):
  * Reverts the untested UniXNU-fuxi 650af10 Path B1 stillImageNoiseReductionAndFusionScheme=1
    (BWGNRNode) clamp & 17 Path B1 bool disables. V57AP 24A446 CMCapture disassembly of
    -[BWGNRNode _initWithSISEnabled:...] (0x1b07314f0/0x1b0731588/0x1b0731510) proved BWGNRNode
    only accepts 8-bit ['420f', '420v'] with passthroughMode=0, causing -[BWGraph _resolveFormats:]
    to fail with -666 on V57AP's 10-bit 'xf20' StillImage stream on 62/62 Back & Front builds.
  * Restores the V57AP hardware-verified 9208655 native scheme=5 (BWPhotonicEngineNode) live
    preview graph while preserving ALL verified Front-switch Matting Funnel fixes, SmartFraming/
    Iris/Depth/SmartStyle disables, BWInferenceScheduler nil-framebuffer guard, K70CameraDemosaicV2,
    K70CameraClientV2 (100% REAL-FRAME-ONLY), CIContext Metal->SW guard, Prewarm OOM guard, and
    AudioRemixSessionManager BNNS crash guard.
  * Keeps lightweight BWGraph v8 success/failure telemetry (logs first successful commitConfig
    and unconditional edge dump on any failure).
- Apple ID / iCloud / App Store runtime v4:
  * Patched arm64e fuxi-anisetted v4:
    - Loopback Absinthe proxy routes on 127.0.0.1:6969 (/absinthe-healthz, POST /absinthe-sign).
    - Non-blocking handle_client() clock check; delays blocking NTP getaddrinfo() in background
      thread until attempt >= 15 (eliminating 60s boot mDNSResponder timeout).
  * Patched arm64e libFuxiAppleID.dylib v3 (compiled from temporary copy; src/ untouched):
    - Automatic loopback 127.0.0.1:6969 Absinthe proxy fallback (fixes accountsd EPERM).
    - Extends X-Apple-MD / X-Apple-MD-M injection to ALL setup.icloud.com / /setup/ URLs
      (covering getAccountSettings, logout/signout, devices, quota, loginDelegates, signin/v2/login).
  * --akd-mobile-tmp + etc/absinthe-relay.txt -> <HOST_LAN_IP>:16969.
- Stages 100% on /Volumes/data2 (0 MB on /Volumes/data)."""
from pathlib import Path
import hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'ports/vermeer-v57ap-full/scripts'))
import build_k70_camera_hal as hal
sys.path.insert(0, str(D))
import build_live120cam4_addon as cam4
import build_live120cam5_addon as cam5
import build_live120cam7_addon as cam7

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive0118'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')


def patch_source_v8(src_text: str) -> str:
    out = cam7.patch_source_v7(src_text)

    # 1. Revert untested 650af10 Path B1 scheme=1 (BWGNRNode) hooks that caused BWGraph.m:1397 (-666)
    replacements = [
        (
            '''    Class fmtCls = objc_getClass("FigCaptureSourceVideoFormat");
    if (fmtCls) {
        Method mSoft = class_getInstanceMethod(fmtCls, sel_registerName("configureForSoftISPSupport"));
        if (mSoft) {
            method_setImplementation(mSoft, (IMP)fuxi_noop_void);
            fuxi_cam_log("disabled -[FigCaptureSourceVideoFormat configureForSoftISPSupport]");
        }
    }''',
            '    /* v8: keep native FigCaptureSourceVideoFormat configureForSoftISPSupport (9208655 preview graph) */',
            'configureForSoftISPSupport',
        ),
        (
            '''    const char *passthroughNodes[] = { "BWGNRNode", "BWHDRNode", "BWSISNode" };
    SEL prepSel = sel_registerName("prepareForCurrentConfigurationToBecomeLive");
    SEL renderSel = sel_registerName("renderSampleBuffer:forInput:");
    unsigned b1Hooked = 0;
    for (size_t i = 0; i < sizeof(passthroughNodes) / sizeof(passthroughNodes[0]); ++i) {
        Class nc = objc_getClass(passthroughNodes[i]);
        if (!nc) continue;
        Method mp = class_getInstanceMethod(nc, prepSel);
        if (mp) { method_setImplementation(mp, (IMP)fuxi_sbp_node_prepare); b1Hooked++; }
        Method mr = class_getInstanceMethod(nc, renderSel);
        if (mr) { method_setImplementation(mr, (IMP)fuxi_sbp_node_render); b1Hooked++; }
    }''',
            '''    SEL prepSel = sel_registerName("prepareForCurrentConfigurationToBecomeLive");
    SEL renderSel = sel_registerName("renderSampleBuffer:forInput:");
    unsigned b1Hooked = 0;
    /* v8: BWGNRNode/BWHDRNode/BWSISNode Path B1 passthrough removed (restoring V57AP scheme=5 preview graph) */''',
            'BWGNRNode passthrough loop',
        ),
        (
            '''    Class camParams = objc_getClass("FigCaptureCameraParameters");
    if (camParams) {
        SEL schemeSel = sel_registerName("stillImageNoiseReductionAndFusionSchemeForPortType:sensorIDString:");
        Method ms = class_getInstanceMethod(camParams, schemeSel);
        if (ms) {
            typedef int (*FuxiSchemeFn)(id, SEL, id, id);
            FuxiSchemeFn origScheme = (FuxiSchemeFn)method_getImplementation(ms);
            IMP wrappedScheme = imp_implementationWithBlock(^int(id obj, id portType, id sensorID) {
                int v = origScheme(obj, schemeSel, portType, sensorID);
                return (v > 1) ? 1 : v;
            });
            method_setImplementation(ms, wrappedScheme);
            b1Hooked++;
        }
    }''',
            '    /* v8: keep native V57AP stillImageNoiseReductionAndFusionScheme=5 (fixes BWGraph -666!) */',
            'FigCaptureCameraParameters scheme clamp',
        ),
        (
            '            fuxi_clear_bool_ivar(objRes, "_zeroShutterLagEnabled");\n',
            '            /* v8: keep native _zeroShutterLagEnabled under scheme=5 */\n',
            'xpc _zeroShutterLagEnabled',
        ),
        (
            '''            n += fuxi_hook_bool_property(classes[i], "stillImageStabilizationSupported",
                                         "setStillImageStabilizationSupported:");
            n += fuxi_hook_bool_property(classes[i], "sisSupported",
                                         "setSisSupported:");
            n += fuxi_hook_bool_property(classes[i], "hdrSupported",
                                         "setHdrSupported:");
            n += fuxi_hook_bool_property(classes[i], "gnrHDRSupported",
                                         "setGnrHDRSupported:");
            n += fuxi_hook_bool_property(classes[i], "stillImageGNRHDREnabled",
                                         "setStillImageGNRHDREnabled:");
            n += fuxi_hook_bool_property(classes[i], "zeroShutterLagSupported",
                                         "setZeroShutterLagSupported:");
            n += fuxi_hook_bool_property(classes[i], "zeroShutterLagEnabled",
                                         "setZeroShutterLagEnabled:");
            n += fuxi_hook_bool_property(classes[i], "responsiveShutterSupported",
                                         "setResponsiveShutterSupported:");''',
            '            /* v8: Path B1 SIS/HDR/ZSL/ResponsiveShutter disables removed (restoring 9208655 scheme=5 graph) */',
            'Path B1 SIS/HDR/ZSL disables',
        ),
        (
            '''            n += fuxi_hook_clamp_int_property(classes[i], "stillImageNoiseReductionAndFusionScheme",
                                              "setStillImageNoiseReductionAndFusionScheme:", 1);
            n += fuxi_hook_clamp_int_property(classes[i], "noiseReductionAndFusionScheme",
                                              "setNoiseReductionAndFusionScheme:", 1);
            if (strcmp(name, "FigCaptureStillImageSettings") == 0) {
                n += fuxi_hook_clamp_int_property(classes[i], "qualityPrioritization",
                                                  "setQualityPrioritization:", 1);
            }
            n += fuxi_hook_bool_property(classes[i], "softISPSupported",
                                         "setSoftISPSupported:");
            n += fuxi_hook_bool_property(classes[i], "deepFusionSupported",
                                         "setDeepFusionSupported:");
            n += fuxi_hook_bool_property(classes[i], "deepFusionEnabled",
                                         "setDeepFusionEnabled:");
            n += fuxi_hook_bool_property(classes[i], "learnedFusionSupported",
                                         "setLearnedFusionSupported:");
            n += fuxi_hook_bool_property(classes[i], "learnedFusionEnabled",
                                         "setLearnedFusionEnabled:");
            n += fuxi_hook_bool_property(classes[i], "learnedNRSupported",
                                         "setLearnedNRSupported:");
            n += fuxi_hook_bool_property(classes[i], "learnedNREnabled",
                                         "setLearnedNREnabled:");
            n += fuxi_hook_bool_property(classes[i], "digitalFlashSupported",
                                         "setDigitalFlashSupported:");
            n += fuxi_hook_bool_property(classes[i], "softwareFlashRenderingSupported",
                                         "setSoftwareFlashRenderingSupported:");
            n += fuxi_hook_bool_property(classes[i], "deferredProcessingSupported",
                                         "setDeferredProcessingSupported:");''',
            '            /* v8: Path B1 scheme=1/SoftISP/DeepFusion/LearnedFusion disables removed (restoring 9208655 scheme=5 graph) */',
            'Path B1 scheme/DeepFusion disables',
        ),
        (
            'fuxi_cam_log("BWGraph commitConfig v7 ACTIVE call#%u cfgID=%lld (connHook=%d fmtHook=%d)",',
            'fuxi_cam_log("BWGraph commitConfig v8-scheme5 ACTIVE call#%u cfgID=%lld (connHook=%d fmtHook=%d)",',
            'v8 banner',
        ),
        (
            '''                    return ok;
                } @catch (NSException *ex) {''',
            '''                    if (ok && ev == nil) {
                        static volatile unsigned sK70CommitOk = 0;
                        unsigned okN = __atomic_fetch_add(&sK70CommitOk, 1u, __ATOMIC_RELAXED);
                        if (okN < 5u) {
                            fuxi_cam_log("BWGraph commitConfig:%lld OK#%u (v8-scheme5, fmt=%u com=%u)",
                                         (long long)cfgID, okN,
                                         __atomic_load_n(&gK70ResolveFmtCalls, __ATOMIC_RELAXED),
                                         __atomic_load_n(&gK70ResolveComCalls, __ATOMIC_RELAXED));
                        }
                    }
                    return ok;
                } @catch (NSException *ex) {''',
            'v8 commitConfig OK log',
        ),
    ]
    for old, new, label in replacements:
        assert out.count(old) == 1, f'patch_source_v8 anchor missing: {label}'
        out = out.replace(old, new, 1)
    return out


def build_anisetted_v4(d2_cache: Path, sdk: str) -> Path:
    deps = d2_cache / 'redwood-anisette/deps'
    aa_lib = deps / 'libapple_auth_adi.a'
    mbed_lib = deps / 'libmbedcrypto.a'
    aa_inc = deps / 'aa-include'
    mbed_inc = deps / 'mbed-include'
    for p in (aa_lib, mbed_lib, aa_inc, mbed_inc):
        assert p.exists(), f'missing cached dep {p}'

    ani_src = ROOT / 'src/UniXNU-fuxi/package/fuxi-anisetted.mm'
    text = ani_src.read_text()

    # Delay blocking NTP getaddrinfo() until attempt >= 15 (30s) so boot relay sync has zero 60s DNS stall
    v4_code = cam7.ANISETTED_V3_CODE.replace(
        '        if (k70_sync_clock_from_ntp()) break;',
        '        if (attempt >= 15 && k70_sync_clock_from_ntp()) break;',
        1,
    )
    assert 'attempt >= 15' in v4_code

    h_anchor = 'static void\nhandle_client(int cfd)\n{'
    assert text.count(h_anchor) == 1
    text = text.replace(h_anchor, v4_code + '\n' + h_anchor + '\n    k70_fast_clock_sync_nonblocking();', 1)

    route_anchor = '        if (strcmp(path, "/health") == 0) {\n            send_http_json(cfd, 200, "OK", g_state.build_health_json());\n            close(cfd);\n            return;\n        }'
    assert text.count(route_anchor) == 1
    proxy_routes = route_anchor + '''
        if (fuxi_ani_path_is_endpoint(path, "/absinthe-healthz")) {
            k70_handle_absinthe_healthz(cfd);
            close(cfd);
            return;
        }
        if (fuxi_ani_path_is_endpoint(path, "/absinthe-sign")) {
            if (strcmp(method, "POST") != 0) {
                send_http_json(cfd, 405, "Method Not Allowed", "{\\"error\\":\\"method_not_allowed\\"}");
                close(cfd);
                return;
            }
            k70_handle_absinthe_sign(cfd, req_body);
            close(cfd);
            return;
        }'''
    text = text.replace(route_anchor, proxy_routes, 1)

    m_anchor = '    os_log_error(g_log, "fuxi-anisetted: listening on 127.0.0.1:%u state_dir=%{public}s (apple-auth %{public}s)",\n                 (unsigned)port, g_state.state_dir.c_str(), apple_auth::version() ?: "unknown");'
    assert text.count(m_anchor) == 1
    text = text.replace(
        m_anchor,
        m_anchor + '\n'
        '    {\n'
        '        pthread_t clk_tid;\n'
        '        if (pthread_create(&clk_tid, NULL, k70_clock_sync_thread, NULL) == 0) {\n'
        '            pthread_detach(clk_tid);\n'
        '        }\n'
        '    }',
        1,
    )

    out_dir = d2_cache / 'redwood-anisette-v4'
    out_dir.mkdir(parents=True, exist_ok=True)
    out_bin = out_dir / 'fuxi-anisetted'
    with tempfile.TemporaryDirectory() as td:
        mm = Path(td) / 'fuxi-anisetted-v4.mm'
        mm.write_text(text)
        subprocess.run([
            'xcrun', 'clang++',
            '-target', 'arm64e-apple-ios27.0',
            '-isysroot', sdk,
            '-std=c++20', '-O2', '-g0', '-fobjc-arc',
            '-Wall', '-Wextra', '-Wno-unused-function',
            '-DAPPLE_AUTH_STATIC_DEFINE',
            f'-I{ROOT / "src/UniXNU-fuxi/package"}',
            f'-I{aa_inc}',
            f'-I{mbed_inc}',
            str(mm), str(aa_lib), str(mbed_lib),
            '-framework', 'Foundation',
            '-framework', 'Security',
            '-o', str(out_bin),
        ], check=True)
    out_bin.chmod(0o755)
    blob = out_bin.read_bytes()
    for need in (b'clock synced via', b'/absinthe-healthz', b'/absinthe-sign', b'proxy POST /absinthe-sign'):
        assert need in blob
    print(f'BUILT fuxi-anisetted v4 ({len(blob)} B, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)
    return out_bin


def build_appleid_v3(aid_dir: Path, ani_bin: Path, sdk: str) -> dict:
    if aid_dir.exists():
        shutil.rmtree(aid_dir)
    aid_dir.mkdir(parents=True)

    src_text = (ROOT / 'src/UniXNU-fuxi/package/FuxiAppleID.mm').read_text()
    start_marker = 'static BOOL fuxi_absinthe_relay_reachable(void) {'
    end_marker = '\nstatic void fuxi_aa_signer_sig_for_data('
    i0 = src_text.find(start_marker)
    i1 = src_text.find(end_marker)
    assert i0 >= 0 and i1 > i0
    patched = src_text[:i0] + cam7.FUXI_APPLEID_PROXY_FUNCS + '\n' + src_text[i1:]

    # Broaden X-Apple-MD / X-Apple-MD-M header alignment to ALL setup.icloud.com / /setup/ URLs
    # (covers getAccountSettings, logout/signout, devices, quota, loginDelegates, signin/v2/login)
    old_setup_cond = '    if ([urlStr containsString:@"/setup/signin/v2/login"] || [urlStr containsString:@"/setup/iosbuddy/"]) {'
    new_setup_cond = '    if ([urlStr containsString:@"/setup/"] || [(mreq.URL.host ?: @"").lowercaseString hasPrefix:@"setup."]) {'
    assert patched.count(old_setup_cond) == 1, 'setup.icloud.com MD header anchor missing'
    patched = patched.replace(old_setup_cond, new_setup_cond, 1)

    tbd = aid_dir / 'libMobileGestalt.tbd'
    tbd.write_text(cam7.MOBILE_GESTALT_TBD)
    lib_dir = aid_dir / 'lib'
    lib_dir.mkdir(parents=True)
    dylib = lib_dir / 'libFuxiAppleID.dylib'

    with tempfile.TemporaryDirectory() as td:
        mm = Path(td) / 'FuxiAppleID_v3.mm'
        mm.write_text(patched)
        subprocess.run([
            'xcrun', 'clang++',
            '-target', 'arm64e-apple-ios27.0',
            '-isysroot', sdk,
            '-dynamiclib', '-O2', '-g0',
            '-Wall', '-Wextra', '-Wno-unused-function', '-Wno-unused-variable',
            '-fobjc-arc',
            '-Wl,-not_for_dyld_shared_cache',
            '-install_name', '/usr/lib/libFuxiAppleID.dylib',
            str(mm), str(tbd),
            '-framework', 'Foundation',
            '-framework', 'Security',
            '-o', str(dylib),
        ], check=True)
    dylib.chmod(0o755)
    blob = dylib.read_bytes()
    for need in (b'/absinthe-healthz', b'127.0.0.1', b'AAAbsintheSigner loopback 127.0.0.1:6969', b'/setup/'):
        assert need in blob
    subprocess.run([
        'codesign', '--force', '--sign', '-', '--pagesize', '4096',
        '--identifier', 'org.unixnu.fuxi.appleid',
        str(dylib),
    ], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(dylib)], check=True)
    info = subprocess.run(['codesign', '-dvvv', str(dylib)], capture_output=True, text=True, check=True)
    lib_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', info.stderr, re.M).group(1)

    etc_dir = aid_dir / 'etc'
    etc_dir.mkdir(parents=True)
    (etc_dir / 'absinthe-relay.txt').write_text(ABSINTHE_RELAY + '\n')

    bin_dir = aid_dir / 'bin'
    bin_dir.mkdir(parents=True)
    ani_dst = bin_dir / 'fuxi-anisetted'
    shutil.copy2(ani_bin, ani_dst)
    ani_dst.chmod(0o755)
    ani_ent = aid_dir / 'anisetted-entitlements.plist'
    ani_ent.write_bytes(plistlib.dumps({'com.apple.private.security.no-container': True}))
    subprocess.run([
        'codesign', '--force', '--sign', '-', '--pagesize', '4096',
        '--identifier', 'org.unixnu.fuxi.anisetted',
        '--entitlements', str(ani_ent),
        str(ani_dst),
    ], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(ani_dst)], check=True)
    ainfo = subprocess.run(['codesign', '-dvvv', str(ani_dst)], capture_output=True, text=True, check=True)
    ani_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', ainfo.stderr, re.M).group(1)

    daemons_dir = aid_dir / 'daemons'
    daemons_dir.mkdir(parents=True)
    job = {
        'Label': 'org.unixnu.fuxi.anisetted',
        'ProgramArguments': [
            '/usr/libexec/fuxi-anisetted',
            '--state-dir', '/private/var/db/fuxi-redwood-adi',
        ],
        'RunAtLoad': True,
        'KeepAlive': True,
        'EnablePressuredExit': False,
        'ProcessType': 'Adaptive',
        'JetsamProperties': {
            'ActiveSoftMemoryLimit': 48,
            'InactiveHardMemoryLimit': 32,
            'JetsamMemoryLimit': 48,
            'JetsamPriority': 100,
        },
        'ThrottleInterval': 3,
        'UserName': 'root',
    }
    (daemons_dir / 'org.unixnu.fuxi.anisetted.plist').write_bytes(plistlib.dumps(job))
    print(f'BUILT libFuxiAppleID.dylib v3 ({len(blob)} B, cdhash={lib_cdhash}) + fuxi-anisetted v4 (cdhash={ani_cdhash})', flush=True)
    return {'lib_cdhash': lib_cdhash, 'ani_cdhash': ani_cdhash}


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 1. Build ISP.mediacapture v8 (native scheme=5 preview graph, zero Path B1 -666!)
    cam_dir = d2_cache / 'camhal-0118'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v8(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV8.m'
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
                 b'BWGraph commitConfig v8-scheme5 ACTIVE', b'BWGraph commitConfig:%lld OK#%u'):
        assert need in blob, f'missing expected marker {need}'
    for bad in (b'FuxiCameraFill', b'Front-WHITE', b'Back-BLUE', b'fuxi_camera_fill_',
                b'setCinematicAudioCaptureSupported:', b'setRedEyeReductionSupported:',
                b'stillImageNoiseReductionAndFusionSchemeForPortType:sensorIDString:',
                b'setStillImageNoiseReductionAndFusionScheme:',
                b'setStillImageStabilizationSupported:', b'BWGNRNode'):
        assert bad not in blob, f'forbidden string in binary: {bad}'
    subprocess.run(['codesign', '--force', '--sign', '-', '--pagesize', '4096',
                    '--identifier', BUNDLE_ID, str(dylib)], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(dylib)], check=True)
    info = subprocess.run(['codesign', '-dvvv', str(dylib)], capture_output=True, text=True, check=True)
    cam_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', info.stderr, re.M).group(1)
    (cam_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID, 'target': 'ios27', 'real_frame_only': True,
        'native_scheme5_preview': True, 'path_b1_reverted': True,
        'ci_sw_guard': True, 'prewarm_oom_guard': True, 'inference_prewarm_guard': True,
        'audio_remix_bnns_guard': True, 'bwgraph_diag_v8': True,
        'cdhash': cam_cdhash, 'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v8 ({len(blob)} B, cdhash={cam_cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    # 2. Build fuxi-anisetted v4 + libFuxiAppleID.dylib v3 + absinthe-relay.txt
    ani_bin = build_anisetted_v4(d2_cache, sdk)
    aid_dir = d2_cache / 'appleid-0118'
    aid_hashes = build_appleid_v3(aid_dir, ani_bin, sdk)

    # 3. Stage unified addon on /Volumes/data2 symlinked from gpu-addon-work/<TAG>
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
    for label, h in (
        ('ISP.mediacapture v8', cam_cdhash),
        ('libFuxiAppleID.dylib v3', aid_hashes['lib_cdhash']),
        ('fuxi-anisetted v4', aid_hashes['ani_cdhash']),
    ):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    cam4.verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v8-scheme5 ACTIVE')
    cam4.verify_ngpuadd2_member(addon_path, 'wifi-bin/fuxi-anisetted', b'proxy POST /absinthe-sign')
    cam4.verify_ngpuadd2_member(addon_path, 'bluetooth-lib/libFuxiAppleID.dylib', b'AAAbsintheSigner loopback 127.0.0.1:6969')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
