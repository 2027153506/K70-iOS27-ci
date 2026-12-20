"""Build unified production addon r2-20261216-1149-camlive1100 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v10 (ROOT-CAUSE FIX FOR CAMERA PREVIEW DISTORTION + LOW FPS!):
  1. Fixes FuxiIspCapture.m ValidBufferRect & TotalSensorCropRect:
     - Upstream solid-color mock HAL set ValidBufferRect and TotalSensorCropRect to unitRect
       {X:0, Y:0, Width:1.0, Height:1.0} (1x1 pixel!), causing CMCapture!BWPixelTransferNode
       ('Preview Scaler') to crop the 4032x3024 real frame down to a 1x1 corner and trigger a
       2-pass ~340ms intermediate 90x200 upscale (stretching 1 pixel into 1024x32 bands / solid color).
     - Keeps FinalCropRect normalized {0,0,1,1} (verified via FigCaptureMetadataUtilitiesGetFinalCropRect)
       while setting TotalSensorCropRect = {0, 0, sensorW, sensorH} (pixels) and
       ValidBufferRect = {0, 0, actualBufW, actualBufH} (actual CVPixelBuffer pixel dimensions).
  2. Upgrades demosaic to K70CameraDemosaicV3.h via K70CameraClientV3.h:
     - Sequential 2-quad/5-byte row decoder + vertical memcpy row reuse + cached coordinate LUTs
       (host ASan+UBSan bit-exact verified vs V2, 4.58x faster: 6.2 ms for 3280x2464 -> 4032x3024).
  3. Adds first-frame & periodic render telemetry (pixel format 4CC, dims, strides, pool hit, render us).
  4. Preserves all v9 native scheme=5 preview graph fixes, KST telemetry, and strict zero-fallback R4 rule.
- Reuses verified Apple ID / iCloud / App Store runtime v6 (fuxi-anisetted v5 + libFuxiAppleID.dylib v5).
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
import build_live120cam9_addon as cam9

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive1100'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')


def patch_source_v10(src_text: str) -> str:
    out = cam9.patch_source_v9(src_text)

    # 1. Switch K70CameraClientV2.h -> K70CameraClientV3.h (row-cached 4.6x faster DemosaicV3) + time.h
    old_inc = '#include "K70CameraClientV2.h"\n'
    new_inc = (
        '#include <time.h>\n'
        '#include "K70CameraClientV3.h"\n'
        'static void fuxi_cam_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));\n'
    )
    assert out.count(old_inc) == 1, 'K70CameraClientV2.h anchor missing'
    out = out.replace(old_inc, new_inc, 1)

    # 2. Add first-frame + periodic render telemetry in k70_render_into_pb()
    old_render = '''    bool ok = false;
    if (CVPixelBufferLockBaseAddress(pb, 0) == kCVReturnSuccess) {
        if (CVPixelBufferIsPlanar(pb) && CVPixelBufferGetPlaneCount(pb) >= 2) {
            uint8_t *yP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);
            size_t yS = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
            uint8_t *uvP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);
            size_t uvS = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
            if (fuxi_camera_is_10bit_biplanar(actualFmt)) {
                ok = k70_raw10_to_nv12_10bit_ex(desc, yP, yS, uvP, uvS, actualW, actualH,
                                                actualFmt == FUXI_PIXFMT_X422, fullRange);
            } else {
                ok = k70_raw10_to_nv12_ex(desc, yP, yS, uvP, uvS, actualW, actualH, fullRange);
            }
        } else if (actualFmt == FUXI_PIXFMT_BGRA) {
            uint8_t *base = (uint8_t *)CVPixelBufferGetBaseAddress(pb);
            size_t stride = CVPixelBufferGetBytesPerRow(pb);
            ok = k70_raw10_to_bgra(desc, base, stride, actualW, actualH);
        }
        CVPixelBufferUnlockBaseAddress(pb, 0);
    }'''
    new_render = '''    bool ok = false;
    size_t logYS = 0, logUvS = 0, logPlanes = 0;
    struct timespec ts0 = {0, 0}, ts1 = {0, 0};
    clock_gettime(CLOCK_MONOTONIC, &ts0);
    if (CVPixelBufferLockBaseAddress(pb, 0) == kCVReturnSuccess) {
        if (CVPixelBufferIsPlanar(pb) && CVPixelBufferGetPlaneCount(pb) >= 2) {
            logPlanes = CVPixelBufferGetPlaneCount(pb);
            uint8_t *yP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);
            size_t yS = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
            uint8_t *uvP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);
            size_t uvS = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
            logYS = yS; logUvS = uvS;
            if (fuxi_camera_is_10bit_biplanar(actualFmt)) {
                ok = k70_raw10_to_nv12_10bit_ex(desc, yP, yS, uvP, uvS, actualW, actualH,
                                                actualFmt == FUXI_PIXFMT_X422, fullRange);
            } else {
                ok = k70_raw10_to_nv12_ex(desc, yP, yS, uvP, uvS, actualW, actualH, fullRange);
            }
        } else if (actualFmt == FUXI_PIXFMT_BGRA) {
            uint8_t *base = (uint8_t *)CVPixelBufferGetBaseAddress(pb);
            size_t stride = CVPixelBufferGetBytesPerRow(pb);
            logYS = stride;
            ok = k70_raw10_to_bgra(desc, base, stride, actualW, actualH);
        }
        CVPixelBufferUnlockBaseAddress(pb, 0);
    }
    clock_gettime(CLOCK_MONOTONIC, &ts1);
    if (ok) {
        static volatile uint32_t sK70RenderCount = 0;
        uint32_t rc = __atomic_add_fetch(&sK70RenderCount, 1u, __ATOMIC_RELAXED);
        if (rc == 1u || (rc % 300u) == 0u) {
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
        }
    }'''
    assert out.count(old_render) == 1, 'k70_render_into_pb anchor missing'
    out = out.replace(old_render, new_render, 1)

    # 3. Fix ValidBufferRect & TotalSensorCropRect in fuxi_make_frame_metadata()!
    #    - FinalCropRect remains normalized {0,0,1,1} (verified via FigCaptureMetadataUtilitiesGetFinalCropRect).
    #    - TotalSensorCropRect is in sensor pixels {0, 0, sensorW, sensorH}.
    #    - ValidBufferRect is in pixel-buffer pixels {0, 0, bufW, bufH}.
    old_meta = '''static NSMutableDictionary *fuxi_make_frame_metadata(bool isFront, int32_t fmtIdx, double maxFps, CMTime pts, uint64_t frameNum) {
    const FuxiStreamFormatSpec *table = isFront ? kFuxiFrontFormats : kFuxiBackFormats;
    const size_t count = isFront ? (sizeof(kFuxiFrontFormats) / sizeof(kFuxiFrontFormats[0]))
                                 : (sizeof(kFuxiBackFormats) / sizeof(kFuxiBackFormats[0]));
    size_t idx = (fmtIdx >= 0 && (size_t)fmtIdx < count) ? (size_t)fmtIdx : 0u;
    const FuxiStreamFormatSpec *spec = &table[idx];
    int64_t tsNs = (pts.timescale > 0) ? (int64_t)(((__int128)pts.value * 1000000000LL) / pts.timescale) : 0;
    static const uint8_t kEmptyIspMotion[8] = { 0 }; /* version=0, sampleCount=0 (verified sub_1b054e454) */
    NSDictionary *unitRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @1.0, @"Height": @1.0 };
    return [NSMutableDictionary dictionaryWithDictionary:@{
        @"PortType": isFront ? @"PortTypeFrontSuperWide" : @"PortTypeBack",
        @"SensorID": isFront ? @0x0914 : @0x0904,
        @"RawSensorWidth": @(spec->sensorW),
        @"RawSensorHeight": @(spec->sensorH),
        @"QuadraBinningFactor": @1,
        @"FinalCropRect": [NSMutableDictionary dictionaryWithDictionary:unitRect],
        @"TotalSensorCropRect": [NSMutableDictionary dictionaryWithDictionary:unitRect],
        @"ValidBufferRect": [NSMutableDictionary dictionaryWithDictionary:unitRect],'''
    new_meta = '''static NSMutableDictionary *fuxi_make_frame_metadata_dims(bool isFront, int32_t fmtIdx, double maxFps, CMTime pts, uint64_t frameNum, uint32_t bufW, uint32_t bufH) {
    const FuxiStreamFormatSpec *table = isFront ? kFuxiFrontFormats : kFuxiBackFormats;
    const size_t count = isFront ? (sizeof(kFuxiFrontFormats) / sizeof(kFuxiFrontFormats[0]))
                                 : (sizeof(kFuxiBackFormats) / sizeof(kFuxiBackFormats[0]));
    size_t idx = (fmtIdx >= 0 && (size_t)fmtIdx < count) ? (size_t)fmtIdx : 0u;
    const FuxiStreamFormatSpec *spec = &table[idx];
    int64_t tsNs = (pts.timescale > 0) ? (int64_t)(((__int128)pts.value * 1000000000LL) / pts.timescale) : 0;
    static const uint8_t kEmptyIspMotion[8] = { 0 }; /* version=0, sampleCount=0 (verified sub_1b054e454) */
    const double defW = (double)(spec->fesW > 0 ? spec->fesW : spec->sensorW);
    const double defH = (double)(spec->fesH > 0 ? spec->fesH : spec->sensorH);
    const double vw = (bufW > 0u) ? (double)bufW : defW;
    const double vh = (bufH > 0u) ? (double)bufH : defH;
    NSDictionary *unitRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @1.0, @"Height": @1.0 };
    NSDictionary *sensorRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @((double)spec->sensorW), @"Height": @((double)spec->sensorH) };
    NSDictionary *validRect = @{ @"X": @0.0, @"Y": @0.0, @"Width": @(vw), @"Height": @(vh) };
    return [NSMutableDictionary dictionaryWithDictionary:@{
        @"PortType": isFront ? @"PortTypeFrontSuperWide" : @"PortTypeBack",
        @"SensorID": isFront ? @0x0914 : @0x0904,
        @"RawSensorWidth": @(spec->sensorW),
        @"RawSensorHeight": @(spec->sensorH),
        @"QuadraBinningFactor": @1,
        @"FinalCropRect": [NSMutableDictionary dictionaryWithDictionary:unitRect],
        @"TotalSensorCropRect": [NSMutableDictionary dictionaryWithDictionary:sensorRect],
        @"ValidBufferRect": [NSMutableDictionary dictionaryWithDictionary:validRect],'''
    assert out.count(old_meta) == 1, 'fuxi_make_frame_metadata anchor missing'
    out = out.replace(old_meta, new_meta, 1)

    # Update all 3 callers of fuxi_make_frame_metadata() to pass exact CVPixelBuffer pixel dimensions!
    old_call1 = '''            uint64_t seq = __atomic_load_n(&st->framesSent, __ATOMIC_RELAXED) + 1ULL;
            NSMutableDictionary *meta = fuxi_make_frame_metadata(st->isFront, fmtIdx, maxFps, pts, seq);'''
    new_call1 = '''            uint64_t seq = __atomic_load_n(&st->framesSent, __ATOMIC_RELAXED) + 1ULL;
            NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq,
                                                                      (uint32_t)CVPixelBufferGetWidth(pb),
                                                                      (uint32_t)CVPixelBufferGetHeight(pb));'''
    assert out.count(old_call1) == 1, 'call1 anchor missing'
    out = out.replace(old_call1, new_call1, 1)

    old_call2 = '''                uint64_t seq = __atomic_load_n(&st->framesSent, __ATOMIC_RELAXED) + 1ULL;
                NSMutableDictionary *meta = fuxi_make_frame_metadata(st->isFront, fmtIdx, maxFps, pts, seq);'''
    new_call2 = '''                uint64_t seq = __atomic_load_n(&st->framesSent, __ATOMIC_RELAXED) + 1ULL;
                NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq,
                                                                          (uint32_t)CVPixelBufferGetWidth(pb),
                                                                          (uint32_t)CVPixelBufferGetHeight(pb));'''
    assert out.count(old_call2) == 1, 'call2 anchor missing'
    out = out.replace(old_call2, new_call2, 1)

    old_call3 = '''        uint64_t seq = __atomic_load_n(&st->framesSent, __ATOMIC_RELAXED);
        NSMutableDictionary *meta = fuxi_make_frame_metadata(st->isFront, fmtIdx, maxFps, pts, seq);'''
    new_call3 = '''        uint64_t seq = __atomic_load_n(&st->framesSent, __ATOMIC_RELAXED);
        CVImageBufferRef img = CMSampleBufferGetImageBuffer(sampleBuffer);
        uint32_t imgW = img ? (uint32_t)CVPixelBufferGetWidth(img) : 0u;
        uint32_t imgH = img ? (uint32_t)CVPixelBufferGetHeight(img) : 0u;
        NSMutableDictionary *meta = fuxi_make_frame_metadata_dims(st->isFront, fmtIdx, maxFps, pts, seq, imgW, imgH);'''
    assert out.count(old_call3) == 1, 'call3 anchor missing'
    out = out.replace(old_call3, new_call3, 1)

    # 4. Update version banner to v10-scheme5
    out = out.replace('BWGraph commitConfig v9-scheme5 ACTIVE', 'BWGraph commitConfig v10-scheme5 ACTIVE', 1)
    out = out.replace('OK#%u (v9-scheme5, fmt=%u com=%u)', 'OK#%u (v10-scheme5, fmt=%u com=%u)', 1)
    return out


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 1. Build real-frame-only ISP.mediacapture v10 on /Volumes/data2
    cam_dir = d2_cache / 'camhal-1100'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v10(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV10.m'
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
    for need in (b'K70CameraLive-REAL-ONLY', b'BWGraph commitConfig v10-scheme5 ACTIVE',
                 b'render#%u fmt=%c%c%c%c', b'ValidBufferRect', b'TotalSensorCropRect'):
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
    cam_sha = hashlib.sha256(dylib.read_bytes()).hexdigest()
    (cam_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID,
        'target': 'ios27',
        'version': 'v10-demosaicv3-validrect',
        'real_frame_only': True,
        'native_scheme5_preview': True,
        'valid_buffer_rect_pixels': True,
        'demosaic_v3': True,
        'cdhash': cam_cdhash,
        'sha256': cam_sha,
        'size': dylib.stat().st_size,
        'directories': {
            'camera/MediaCapture': 'MediaCapture',
        },
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v10 ({dylib.stat().st_size} B, cdhash={cam_cdhash}, sha256={cam_sha[:12]})', flush=True)

    # 2. Reuse verified Apple ID / iCloud / App Store runtime v6 (appleid-1000)
    aid_dir = d2_cache / 'appleid-1000'
    for rel in ('bin/fuxi-anisetted', 'daemons/org.unixnu.fuxi.anisetted.plist',
                'lib/libFuxiAppleID.dylib', 'etc/absinthe-relay.txt'):
        assert (aid_dir / rel).is_file(), f'missing cached {aid_dir / rel}'
    lib_info = subprocess.run(['codesign', '-dvvv', str(aid_dir / 'lib/libFuxiAppleID.dylib')],
                              capture_output=True, text=True, check=True)
    lib_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', lib_info.stderr, re.M).group(1)
    ani_info = subprocess.run(['codesign', '-dvvv', str(aid_dir / 'bin/fuxi-anisetted')],
                              capture_output=True, text=True, check=True)
    ani_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', ani_info.stderr, re.M).group(1)
    print(f'REUSING libFuxiAppleID.dylib v5 (cdhash={lib_cdhash}) + fuxi-anisetted v5 (cdhash={ani_cdhash})', flush=True)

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
        ('ISP.mediacapture v10', cam_cdhash),
        ('libFuxiAppleID.dylib v5', lib_cdhash),
        ('fuxi-anisetted v5', ani_cdhash),
    ):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    cam4.verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v10-scheme5 ACTIVE')
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'render#%u fmt=%c%c%c%c')
    cam4.verify_ngpuadd2_member(addon_path, 'wifi-bin/fuxi-anisetted', b'sapd Mescal proxy listening on 127.0.0.1:8099')
    cam4.verify_ngpuadd2_member(addon_path, 'bluetooth-lib/libFuxiAppleID.dylib', b'amsengagementd')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
