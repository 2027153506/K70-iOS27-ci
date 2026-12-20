"""Build unified production addon r2-20261216-1149-camlive0900 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v9 (based on verified v8-scheme5 that fixed BWGraph -666):
  * Keeps native V57AP scheme=5 preview graph (zero Path B1 hooks) + real-frame-only K70CameraClientV2.
  * Adds K70_CAM_SEL_GET_STATUS telemetry on START and rate-limited (1/s) while waiting for frame #1
    so exact kernel camera state/seq/err/iris flags are always visible in os_log.
- Apple ID / iCloud / App Store runtime v5:
  * Reuses verified arm64e fuxi-anisetted v4 (instant relay clock sync, 127.0.0.1:6969 Absinthe proxy,
    delayed NTP fallback).
  * Patched arm64e libFuxiAppleID.dylib v4 (compiled from temporary copy; src/ untouched):
    - Loopback 127.0.0.1:6969 Absinthe proxy fallback.
    - Adds cdpd, findmydeviced, findmylocated alongside appleaccountd, familycircled, cloudd, ind.
    - Fixes fuxi_patch_anisette_hdr_dict() to use fuxi_host_is_gsa() (matching gsas.apple.com and
      idmsa.apple.com) and broadens isSetup to all *.icloud.com / /setup/ / setup.* URLs.
    - Broadens fuxi_aa_url_request() & fuxi_apply_wire_headers() to align *.icloud.com, /setup/,
      setup.*, appleid.apple.com, and amp-account.itunes.apple.com headers cleanly.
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
import build_live120cam7_addon as cam7
import build_live120cam8_addon as cam8

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive0900'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')


def patch_source_v9(src_text: str) -> str:
    out = cam8.patch_source_v8(src_text)

    # 1. Add K70_CAM_SEL_GET_STATUS helper right after K70CameraClientV2.h include
    inc_anchor = '#include "K70CameraClientV2.h"\n'
    status_helper = inc_anchor + '''
static bool k70_cam_query_status(uint64_t out[5]) {
    os_unfair_lock_lock(&gK70CamLock);
    if (gK70CamConn == IO_OBJECT_NULL) {
        os_unfair_lock_unlock(&gK70CamLock);
        return false;
    }
    uint32_t cnt = 5;
    kern_return_t kr = IOConnectCallScalarMethod(gK70CamConn, K70_CAM_SEL_GET_STATUS, NULL, 0, out, &cnt);
    os_unfair_lock_unlock(&gK70CamLock);
    return (kr == KERN_SUCCESS && cnt >= 5);
}
static volatile uint32_t gK70EmptyTicks = 0;
'''
    assert out.count(inc_anchor) == 1, 'K70CameraClientV2.h anchor missing'
    out = out.replace(inc_anchor, status_helper, 1)

    # 2. Log kernel status right after START and reset empty tick counter
    old_start = '''    fuxi_cam_log("stream(%s) START slot=%u hw=%d open=0x%x map=0x%x fps=%.1f",
                 st->isFront ? "Front-OV16A1Q" : "Back-IMX355", hwSlot, (int)hwOk,
                 (unsigned)gK70CamLastOpenErr, (unsigned)gK70CamLastMapErr, fps);'''
    new_start = '''    __atomic_store_n(&gK70EmptyTicks, 0u, __ATOMIC_RELAXED);
    uint64_t kst[5] = { 0 };
    bool stOk = k70_cam_query_status(kst);
    fuxi_cam_log("stream(%s) START slot=%u hw=%d open=0x%x map=0x%x fps=%.1f kst=%d(st=%llu seq=%llu err=%lld flg=0x%llx)",
                 st->isFront ? "Front-OV16A1Q" : "Back-IMX355", hwSlot, (int)hwOk,
                 (unsigned)gK70CamLastOpenErr, (unsigned)gK70CamLastMapErr, fps,
                 (int)stOk, (unsigned long long)kst[0], (unsigned long long)kst[2],
                 (long long)kst[3], (unsigned long long)kst[4]);'''
    assert out.count(old_start) == 1, 'START log anchor missing'
    out = out.replace(old_start, new_start, 1)

    # 3. Rate-limited status log when real frame not yet ready (every 30th tick, max 10 logs per start)
    old_empty = '''    if (!k70_cam_with_real_frame(st->isFront, false, &realSeq, &realCrc, &realSof, k70_render_into_pb, &rctx) || !rctx.pb) {
        return NULL; /* Not ready: zero solid-color fallback. */
    }'''
    new_empty = '''    if (!k70_cam_with_real_frame(st->isFront, false, &realSeq, &realCrc, &realSof, k70_render_into_pb, &rctx) || !rctx.pb) {
        uint32_t et = __atomic_add_fetch(&gK70EmptyTicks, 1u, __ATOMIC_RELAXED);
        if (et == 15u || (et <= 300u && (et % 30u) == 0u)) {
            uint64_t kst[5] = { 0 };
            bool stOk = k70_cam_query_status(kst);
            fuxi_cam_log("stream(%s) waiting real frame tick=%u kst=%d(st=%llu seq=%llu err=%lld flg=0x%llx)",
                         st->isFront ? "Front-OV16A1Q" : "Back-IMX355", et, (int)stOk,
                         (unsigned long long)kst[0], (unsigned long long)kst[2],
                         (long long)kst[3], (unsigned long long)kst[4]);
        }
        return NULL; /* Not ready: zero solid-color fallback. */
    }'''
    assert out.count(old_empty) == 1, 'empty frame anchor missing'
    out = out.replace(old_empty, new_empty, 1)

    # 4. Update v8 banner to v9-scheme5
    out = out.replace('BWGraph commitConfig v8-scheme5 ACTIVE', 'BWGraph commitConfig v9-scheme5 ACTIVE', 1)
    out = out.replace('OK#%u (v8-scheme5, fmt=%u com=%u)', 'OK#%u (v9-scheme5, fmt=%u com=%u)', 1)
    return out


def build_appleid_v4(aid_dir: Path, ani_bin: Path, sdk: str) -> dict:
    if aid_dir.exists():
        shutil.rmtree(aid_dir)
    aid_dir.mkdir(parents=True)

    src_text = (ROOT / 'src/UniXNU-fuxi/package/FuxiAppleID.mm').read_text()

    # 1. Loopback 127.0.0.1:6969 Absinthe proxy fallback (fixes accountsd EPERM)
    start_marker = 'static BOOL fuxi_absinthe_relay_reachable(void) {'
    end_marker = '\nstatic void fuxi_aa_signer_sig_for_data('
    i0 = src_text.find(start_marker)
    i1 = src_text.find(end_marker)
    assert i0 >= 0 and i1 > i0
    patched = src_text[:i0] + cam7.FUXI_APPLEID_PROXY_FUNCS + '\n' + src_text[i1:]

    # 2. Add cdpd, findmydeviced, findmylocated to iCloud alignment + constructor roles
    old_procs = '''    return !strcmp(p, "akd") || !strcmp(p, "accountsd") ||
           !strcmp(p, "appleaccountd") || !strcmp(p, "Preferences") ||
           !strcmp(p, "ind") || !strcmp(p, "familycircled") || !strcmp(p, "cloudd");'''
    new_procs = '''    return !strcmp(p, "akd") || !strcmp(p, "accountsd") ||
           !strcmp(p, "appleaccountd") || !strcmp(p, "Preferences") ||
           !strcmp(p, "ind") || !strcmp(p, "familycircled") || !strcmp(p, "cloudd") ||
           !strcmp(p, "cdpd") || !strcmp(p, "findmydeviced") || !strcmp(p, "findmylocated");'''
    assert patched.count(old_procs) == 1
    patched = patched.replace(old_procs, new_procs, 1)

    old_roles = '    } else if (!strcmp(prog, "ind") || !strcmp(prog, "familycircled") || !strcmp(prog, "cloudd")) {'
    new_roles = '    } else if (!strcmp(prog, "ind") || !strcmp(prog, "familycircled") || !strcmp(prog, "cloudd") || !strcmp(prog, "cdpd") || !strcmp(prog, "findmydeviced") || !strcmp(prog, "findmylocated")) {'
    assert patched.count(old_roles) == 1
    patched = patched.replace(old_roles, new_roles, 1)

    # 3. Broaden X-Apple-MD / X-Apple-MD-M in fuxi_align_icloud_mreq to ALL /setup/ & setup.* URLs
    old_setup_cond = '    if ([urlStr containsString:@"/setup/signin/v2/login"] || [urlStr containsString:@"/setup/iosbuddy/"]) {'
    new_setup_cond = '    if ([urlStr containsString:@"/setup/"] || [(mreq.URL.host ?: @"").lowercaseString hasPrefix:@"setup."]) {'
    assert patched.count(old_setup_cond) == 1
    patched = patched.replace(old_setup_cond, new_setup_cond, 1)

    # 4. Fix fuxi_patch_anisette_hdr_dict(): match gsas.apple.com / idmsa.apple.com + all *.icloud.com & /setup/
    old_hdr_dict = '''static void fuxi_patch_anisette_hdr_dict(NSMutableDictionary *m, NSDictionary *ani, NSURL *url) {
    NSString *host = url.host ?: @"";
    NSString *urlStr = url.absoluteString ?: @"";
    BOOL isGsa = [host hasSuffix:@"gsa.apple.com"] || [urlStr containsString:@"/grandslam/GsService2"];
    BOOL isSetup = [urlStr containsString:@"/setup/signin/v2/login"] ||
                   [urlStr containsString:@"/setup/prefpane/"] ||
                   [urlStr containsString:@"/setup/iosbuddy/"] ||
                   [urlStr containsString:@"/setup/authenticate"];
    fuxi_patch_gsa_header_dict(m, ani, isGsa, isSetup);
}'''
    new_hdr_dict = '''static void fuxi_patch_anisette_hdr_dict(NSMutableDictionary *m, NSDictionary *ani, NSURL *url) {
    NSString *host = url.host ?: @"";
    NSString *urlStr = url.absoluteString ?: @"";
    BOOL isGsa = fuxi_host_is_gsa(host, urlStr);
    BOOL isSetup = (fuxi_proc_wants_icloud_align() && fuxi_host_is_icloud(host)) ||
                   [urlStr containsString:@"/setup/"] ||
                   [host.lowercaseString hasPrefix:@"setup."];
    fuxi_patch_gsa_header_dict(m, ani, isGsa, isSetup);
}'''
    assert patched.count(old_hdr_dict) == 1
    patched = patched.replace(old_hdr_dict, new_hdr_dict, 1)

    # 5. Broaden fuxi_apply_wire_headers() to also align appleid.apple.com & all /setup/ URLs
    old_wire_setup = '''    BOOL isSetup = (fuxi_proc_wants_icloud_align() && fuxi_host_is_icloud(host)) ||
                   [urlStr containsString:@"/setup/signin/v2/login"] ||
                   [urlStr containsString:@"/setup/prefpane/"] ||
                   [urlStr containsString:@"/setup/iosbuddy/"] ||
                   [urlStr containsString:@"/setup/authenticate"] ||
                   [urlStr containsString:@"absinthe"];'''
    new_wire_setup = '''    NSString *lhWire = host.lowercaseString;
    BOOL isAppleIdApi = [lhWire isEqualToString:@"appleid.apple.com"] || [lhWire hasSuffix:@".appleid.apple.com"];
    BOOL isSetup = (fuxi_proc_wants_icloud_align() && (fuxi_host_is_icloud(host) || isAppleIdApi)) ||
                   [urlStr containsString:@"/setup/"] ||
                   [lhWire hasPrefix:@"setup."] ||
                   [urlStr containsString:@"absinthe"];'''
    assert patched.count(old_wire_setup) == 1
    patched = patched.replace(old_wire_setup, new_wire_setup, 1)

    tbd = aid_dir / 'libMobileGestalt.tbd'
    tbd.write_text(cam7.MOBILE_GESTALT_TBD)
    lib_dir = aid_dir / 'lib'
    lib_dir.mkdir(parents=True)
    dylib = lib_dir / 'libFuxiAppleID.dylib'

    with tempfile.TemporaryDirectory() as td:
        mm = Path(td) / 'FuxiAppleID_v4.mm'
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
    for need in (b'/absinthe-healthz', b'127.0.0.1', b'AAAbsintheSigner loopback 127.0.0.1:6969',
                 b'findmydeviced', b'findmylocated', b'appleid.apple.com'):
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
    print(f'BUILT libFuxiAppleID.dylib v4 ({len(blob)} B, cdhash={lib_cdhash}) + fuxi-anisetted v4 (cdhash={ani_cdhash})', flush=True)
    return {'lib_cdhash': lib_cdhash, 'ani_cdhash': ani_cdhash}


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 1. Build ISP.mediacapture v9
    cam_dir = d2_cache / 'camhal-0900'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v9(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV9.m'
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
    for need in (b'K70CameraLive-REAL-ONLY', b'BWGraph commitConfig v9-scheme5 ACTIVE',
                 b'waiting real frame tick=', b'kst=%d(st=%llu seq=%llu err=%lld flg=0x%llx)'):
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
    (cam_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID, 'target': 'ios27', 'real_frame_only': True,
        'native_scheme5_preview': True, 'kst_diag_v9': True,
        'cdhash': cam_cdhash, 'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v9 ({len(blob)} B, cdhash={cam_cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    # 2. Reuse verified fuxi-anisetted v4 + build libFuxiAppleID.dylib v4
    ani_bin = d2_cache / 'redwood-anisette-v4/fuxi-anisetted'
    if not ani_bin.is_file():
        ani_bin = cam8.build_anisetted_v4(d2_cache, sdk)
    aid_dir = d2_cache / 'appleid-0900'
    aid_hashes = build_appleid_v4(aid_dir, ani_bin, sdk)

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
        ('ISP.mediacapture v9', cam_cdhash),
        ('libFuxiAppleID.dylib v4', aid_hashes['lib_cdhash']),
        ('fuxi-anisetted v4', aid_hashes['ani_cdhash']),
    ):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    cam4.verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v9-scheme5 ACTIVE')
    cam4.verify_ngpuadd2_member(addon_path, 'wifi-bin/fuxi-anisetted', b'proxy POST /absinthe-sign')
    cam4.verify_ngpuadd2_member(addon_path, 'bluetooth-lib/libFuxiAppleID.dylib', b'findmydeviced')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
