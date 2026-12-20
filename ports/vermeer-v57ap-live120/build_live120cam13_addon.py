"""Build unified production addon r2-20261216-1149-camlive1300 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v11 (FULL-RES SHARP + 4-CORE FAST + ZERO WC READ-BACK!):
  1. Upgrades demosaic to K70CameraDemosaicV4.h via K70CameraClientV4.h:
     - True full-resolution 3280x2464 3-line bilinear Bayer demosaic (4x real pixel detail vs V3).
     - Horizontal Q8 linear resampling into L1 stack row buffers -> pure sequential write-only
       memcpy() to IOSurface yPlane/uvPlane (eliminates ARM64 Write-Combining read-back stalls
       that caused 176ms..2.3s frame times on K70!).
     - 4-core parallel band execution via GCD dispatch_apply().
  2. Fixes signed int64_t tv_nsec diff in render telemetry & adds deliverUs timing on #1/#5/#30/#300.
  3. Preserves ValidBufferRect/TotalSensorCropRect pixel-coords fix, native scheme=5 preview graph,
     KST telemetry, and strict zero-fallback R4 rule.
- Reuses verified Apple ID / iCloud / App Store runtime v5 (appleid-1000).
- Reuses verified V57AP UniXNUAppSync 24A446 adapter (appsync-1200).
- Stages 100% on /Volumes/data2 (0 MB on /Volumes/data)."""
from pathlib import Path
import hashlib, importlib.util, json, os, re, shutil, subprocess, sys, tempfile

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'ports/vermeer-v57ap-full/scripts'))
import build_k70_camera_hal as hal
sys.path.insert(0, str(D))
import build_live120cam4_addon as cam4
import build_live120cam11_addon as cam11
from vermeer_payload import trust_bundle

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive1300'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def patch_source_v11(src_text: str) -> str:
    out = cam11.patch_source_v10(src_text)

    # 1. Switch K70CameraClientV3.h -> K70CameraClientV4.h (full-res 4-core DemosaicV4, zero WC read-back)
    old_inc = '#include "K70CameraClientV3.h"\n'
    new_inc = '#include "K70CameraClientV4.h"\n'
    assert out.count(old_inc) == 1, 'K70CameraClientV3.h anchor missing'
    out = out.replace(old_inc, new_inc, 1)

    # 2. Fix signed tv_nsec subtraction bug & log frames #1, #5, #30, and every 300th
    old_dt = '''        if (rc == 1u || (rc % 300u) == 0u) {
            uint64_t dtUs = (uint64_t)(ts1.tv_sec - ts0.tv_sec) * 1000000ULL +
                            (uint64_t)(ts1.tv_nsec - ts0.tv_nsec) / 1000ULL;
            uint32_t f = (uint32_t)actualFmt;
            fuxi_cam_log("render#%u fmt=%c%c%c%c %ux%u pl=%zu yS=%zu uvS=%zu raw=%ux%u@%u bayer=%u us=%llu",
                         rc,
                         (char)((f >> 24) & 0xffu), (char)((f >> 16) & 0xffu),
                         (char)((f >> 8) & 0xffu), (char)(f & 0xffu),
                         actualW, actualH, logPlanes, logYS, logUvS,
                         desc->width, desc->height, desc->stride, desc->bayerOrder,
                         (unsigned long long)dtUs);
        }'''
    new_dt = '''        if (rc == 1u || rc == 5u || rc == 30u || (rc % 300u) == 0u) {
            int64_t dtUs = (int64_t)(ts1.tv_sec - ts0.tv_sec) * 1000000LL +
                           (int64_t)(ts1.tv_nsec - ts0.tv_nsec) / 1000LL;
            if (dtUs < 0) dtUs = 0;
            uint32_t f = (uint32_t)actualFmt;
            fuxi_cam_log("render#%u fmt=%c%c%c%c %ux%u pl=%zu yS=%zu uvS=%zu raw=%ux%u@%u bayer=%u us=%lld",
                         rc,
                         (char)((f >> 24) & 0xffu), (char)((f >> 16) & 0xffu),
                         (char)((f >> 8) & 0xffu), (char)(f & 0xffu),
                         actualW, actualH, logPlanes, logYS, logUvS,
                         desc->width, desc->height, desc->stride, desc->bayerOrder,
                         (long long)dtUs);
        }'''
    assert out.count(old_dt) == 1, 'render dtUs anchor missing'
    out = out.replace(old_dt, new_dt, 1)

    # 3. Add deliverUs timing around PixelBufferHandler invocation on frames #1, #5, #30, %300
    old_deliv = '''            if (pbBlockObj) {
                FuxiPixelBufferHandler h = (FuxiPixelBufferHandler)pbBlockObj;
                h(pb, pts);
                sentThisOut = true;
            }'''
    new_deliv = '''            int64_t deliverUs = -1;
            if (pbBlockObj) {
                struct timespec ds0 = {0, 0}, ds1 = {0, 0};
                clock_gettime(CLOCK_MONOTONIC, &ds0);
                FuxiPixelBufferHandler h = (FuxiPixelBufferHandler)pbBlockObj;
                h(pb, pts);
                clock_gettime(CLOCK_MONOTONIC, &ds1);
                deliverUs = (int64_t)(ds1.tv_sec - ds0.tv_sec) * 1000000LL +
                            (int64_t)(ds1.tv_nsec - ds0.tv_nsec) / 1000LL;
                if (deliverUs < 0) deliverUs = 0;
                sentThisOut = true;
            }'''
    assert out.count(old_deliv) == 1, 'pbBlockObj anchor missing'
    out = out.replace(old_deliv, new_deliv, 1)

    old_dlog = '''                if (stillOnly || n == 1 || (n % 300ULL) == 0) {
                    fuxi_cam_log("stream(%s) delivered frame #%llu out=%s still=%d",
                                 st->isFront ? "Front-OV16A1Q" : "Back-IMX355",
                                 (unsigned long long)n, outID.UTF8String ?: "?", stillOnly ? 1 : 0);
                }'''
    new_dlog = '''                if (stillOnly || n == 1 || n == 5 || n == 30 || (n % 300ULL) == 0) {
                    fuxi_cam_log("stream(%s) delivered frame #%llu out=%s still=%d deliverUs=%lld",
                                 st->isFront ? "Front-OV16A1Q" : "Back-IMX355",
                                 (unsigned long long)n, outID.UTF8String ?: "?", stillOnly ? 1 : 0,
                                 (long long)deliverUs);
                }'''
    assert out.count(old_dlog) == 1, 'delivered frame log anchor missing'
    out = out.replace(old_dlog, new_dlog, 1)

    # 4. Update version banner to v11-demosaicv4
    out = out.replace('BWGraph commitConfig v10-scheme5 ACTIVE', 'BWGraph commitConfig v11-demosaicv4 ACTIVE', 1)
    out = out.replace('OK#%u (v10-scheme5, fmt=%u com=%u)', 'OK#%u (v11-demosaicv4, fmt=%u com=%u)', 1)
    return out


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 1. Build real-frame-only ISP.mediacapture v11 on /Volumes/data2
    cam_dir = d2_cache / 'camhal-1300'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v11(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV11.m'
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
    for need in (b'K70CameraLive-REAL-ONLY', b'BWGraph commitConfig v11-demosaicv4 ACTIVE',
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
        'version': 'v11-demosaicv4-fullres-4core',
        'real_frame_only': True,
        'native_scheme5_preview': True,
        'valid_buffer_rect_pixels': True,
        'demosaic_v4_fullres_4core': True,
        'cdhash': cam_cdhash,
        'sha256': cam_sha,
        'size': dylib.stat().st_size,
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v11 ({dylib.stat().st_size} B, cdhash={cam_cdhash}, sha256={cam_sha[:12]})', flush=True)

    # 2. Reuse verified Apple ID runtime (appleid-1000) & UniXNUAppSync 24A446 (appsync-1200)
    aid_dir = d2_cache / 'appleid-1000'
    appsync_dir = d2_cache / 'appsync-1200'
    as_rep = json.loads((appsync_dir / 'report.json').read_text())
    assert as_rep['target'] == 'ios27' and as_rep['build'] == '24A446'

    # 3. Build base GPU+WiFi+BT+Audio+Camera(v11)+AppleID(v5) via untouched build_k70_gpu_addon.py,
    #    then append verified UniXNUAppSync 24A446 and recompute owner trustcache (20 CDHashes).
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

    with tempfile.TemporaryDirectory(prefix='k70-addon13-', dir=addon_phys) as td:
        tmp = Path(td)
        (tmp / 'trust-scratch').mkdir(parents=True, exist_ok=True)
        trust_bytes, _ = trust_bundle(tmp / 'trust-scratch')
        apple_trust = tmp / 'apple-static.trustcache'
        apple_trust.write_bytes(trust_bytes)

        extra_pairs = []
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

    hash_set = set(hashes)
    assert cam_cdhash in hash_set
    for h in base_rep['cdhashes']:
        assert h in hash_set, f'base CDHash {h} missing'
    for rel, meta in as_rep['files'].items():
        assert meta['cdhash'] in hash_set, f'AppSync {rel} CDHash missing'

    cam4.verify_ngpuadd2_member(out_addon, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v11-demosaicv4 ACTIVE')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'deliverUs=%lld')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/lib/UniXNUAppSync.dylib', b'UniXNUAppSync')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/lib/libunixnu-ldid.dylib', b'unixnu_ldid_sign_bundle')

    rep = dict(
        tag=TAG,
        plugin_dir=base_rep['plugin_dir'],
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
