"""Build production real-frame-only ISP.mediacapture + gpuaddon r2-20261216-1149-camlive2255.
- Uses K70CameraDemosaicV2.h (precomputed LUTs, zero per-pixel 64-bit div, EMA AWB, full/video YUV)
  and K70CameraClientV2.h (strict error handling, zero mock fallback, clean stop on stop+invalidate).
- Removes one-shot sandbox probe: sensor remains idle until Camera.app / cameracaptured starts a stream.
- Stages ALL work & output directories on /Volumes/data2 (0 MB consumed on /Volumes/data).
- Never mutates src/ or ports/."""
from pathlib import Path
import hashlib, json, os, re, shutil, subprocess, sys, tempfile

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'ports/vermeer-v57ap-full/scripts'))
import build_k70_camera_hal as hal

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive2255'

def patch_source_v2(src_text: str) -> str:
    assert '#include "FuxiCameraFill.h"' in src_text
    out = src_text.replace(
        '#include "FuxiCameraFill.h"',
        '#include "K70CameraFormats.h"\n#include "K70CameraClientV2.h"\n'
        'static const char kK70CameraHalTag[] __attribute__((used)) = "K70CameraLive-REAL-ONLY";\n'
        'typedef struct K70PbRenderCtx {\n'
        '    CVPixelBufferPoolRef pool;\n'
        '    uint32_t wantW, wantH, wantFmt;\n'
        '    CVPixelBufferRef pb;\n'
        '} K70PbRenderCtx;\n'
        'static bool k70_render_into_pb(const K70RawFrameDesc *desc, void *vctx) {\n'
        '    K70PbRenderCtx *c = (K70PbRenderCtx *)vctx;\n'
        '    CVPixelBufferRef pb = NULL;\n'
        '    CVReturn cr = kCVReturnError;\n'
        '    if (c->pool) cr = CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, c->pool, &pb);\n'
        '    if (cr != kCVReturnSuccess || !pb) {\n'
        '        NSDictionary *attrs = @{\n'
        '            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey: @{},\n'
        '            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey: @YES,\n'
        '        };\n'
        '        cr = CVPixelBufferCreate(kCFAllocatorDefault, c->wantW, c->wantH, c->wantFmt, (__bridge CFDictionaryRef)attrs, &pb);\n'
        '        if (cr != kCVReturnSuccess || !pb) {\n'
        '            cr = CVPixelBufferCreate(kCFAllocatorDefault, c->wantW, c->wantH, FUXI_PIXFMT_420F, (__bridge CFDictionaryRef)attrs, &pb);\n'
        '        }\n'
        '    }\n'
        '    if (cr != kCVReturnSuccess || !pb) return false;\n'
        '    const OSType actualFmt = CVPixelBufferGetPixelFormatType(pb);\n'
        '    const uint32_t actualW = (uint32_t)CVPixelBufferGetWidth(pb);\n'
        '    const uint32_t actualH = (uint32_t)CVPixelBufferGetHeight(pb);\n'
        '    const bool fullRange = (actualFmt == FUXI_PIXFMT_420F || actualFmt == FUXI_PIXFMT_XF20);\n'
        '    bool ok = false;\n'
        '    if (CVPixelBufferLockBaseAddress(pb, 0) == kCVReturnSuccess) {\n'
        '        if (CVPixelBufferIsPlanar(pb) && CVPixelBufferGetPlaneCount(pb) >= 2) {\n'
        '            uint8_t *yP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);\n'
        '            size_t yS = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);\n'
        '            uint8_t *uvP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);\n'
        '            size_t uvS = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);\n'
        '            if (fuxi_camera_is_10bit_biplanar(actualFmt)) {\n'
        '                ok = k70_raw10_to_nv12_10bit_ex(desc, yP, yS, uvP, uvS, actualW, actualH,\n'
        '                                                actualFmt == FUXI_PIXFMT_X422, fullRange);\n'
        '            } else {\n'
        '                ok = k70_raw10_to_nv12_ex(desc, yP, yS, uvP, uvS, actualW, actualH, fullRange);\n'
        '            }\n'
        '        } else if (actualFmt == FUXI_PIXFMT_BGRA) {\n'
        '            uint8_t *base = (uint8_t *)CVPixelBufferGetBaseAddress(pb);\n'
        '            size_t stride = CVPixelBufferGetBytesPerRow(pb);\n'
        '            ok = k70_raw10_to_bgra(desc, base, stride, actualW, actualH);\n'
        '        }\n'
        '        CVPixelBufferUnlockBaseAddress(pb, 0);\n'
        '    }\n'
        '    if (!ok) { CFRelease(pb); return false; }\n'
        '    c->pb = pb;\n'
        '    return true;\n'
        '}\n'
    )
    old_body = '''    CVPixelBufferRef pb = NULL;
    CVReturn cr = kCVReturnError;
    if (pool) {
        cr = CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, pool, &pb);
    }
    if (cr != kCVReturnSuccess || !pb) {
        NSDictionary *attrs = @{
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey: @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey: @YES,
        };
        cr = CVPixelBufferCreate(kCFAllocatorDefault, width, height, pixfmt,
                                 (__bridge CFDictionaryRef)attrs, &pb);
        if (cr != kCVReturnSuccess || !pb) {
            pixfmt = FUXI_PIXFMT_420F;
            cr = CVPixelBufferCreate(kCFAllocatorDefault, width, height, pixfmt,
                                     (__bridge CFDictionaryRef)attrs, &pb);
        }
    }
    if (cr != kCVReturnSuccess || !pb) return NULL;

    const OSType actualFmt = CVPixelBufferGetPixelFormatType(pb);
    const uint32_t actualW = (uint32_t)CVPixelBufferGetWidth(pb);
    const uint32_t actualH = (uint32_t)CVPixelBufferGetHeight(pb);

    if (CVPixelBufferLockBaseAddress(pb, 0) == kCVReturnSuccess) {
        if (CVPixelBufferIsPlanar(pb) && CVPixelBufferGetPlaneCount(pb) >= 2) {
            uint8_t *yPlane = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);
            size_t yStride = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
            uint8_t *uvPlane = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);
            size_t uvStride = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
            if (fuxi_camera_is_10bit_biplanar(actualFmt)) {
                fuxi_camera_fill_nv12_10bit(yPlane, yStride, uvPlane, uvStride,
                                            actualW, actualH, actualFmt, st->isFront ? 1 : 0);
            } else {
                fuxi_camera_fill_nv12(yPlane, yStride, uvPlane, uvStride,
                                      actualW, actualH, actualFmt, st->isFront ? 1 : 0);
            }
        } else {
            uint8_t *base = (uint8_t *)CVPixelBufferGetBaseAddress(pb);
            size_t stride = CVPixelBufferGetBytesPerRow(pb);
            if (actualFmt == FUXI_PIXFMT_BGRA && stride >= (size_t)actualW * 4u) {
                fuxi_camera_fill_bgra(base, stride, actualW, actualH, st->isFront ? 1 : 0);
            } else if (base && stride > 0 && actualH > 0) {
                memset(base, st->isFront ? 0xFF : 0x00, stride * (size_t)actualH);
            }
        }
        CVPixelBufferUnlockBaseAddress(pb, 0);
    }'''
    new_body = '''    K70PbRenderCtx rctx = { pool, width, height, pixfmt, NULL };
    uint64_t realSeq = 0, realSof = 0;
    uint32_t realCrc = 0;
    if (!k70_cam_with_real_frame(st->isFront, false, &realSeq, &realCrc, &realSof, k70_render_into_pb, &rctx) || !rctx.pb) {
        return NULL; /* Not ready: zero solid-color fallback. */
    }
    CVPixelBufferRef pb = rctx.pb;
    const OSType actualFmt = CVPixelBufferGetPixelFormatType(pb);
    const uint32_t actualW = (uint32_t)CVPixelBufferGetWidth(pb);
    const uint32_t actualH = (uint32_t)CVPixelBufferGetHeight(pb);
    (void)actualW; (void)actualH;'''
    assert out.count(old_body) == 1, 'old_body mismatch'
    out = out.replace(old_body, new_body, 1)

    old_inv = '''static void fuxi_stream_invalidate(FuxiBaseObjectRef obj) {
    FuxiStreamStorage *st = (FuxiStreamStorage *)gCMBaseObjectGetDerivedStorage(obj);
    if (!st) return;
    os_unfair_lock_lock(&st->lock);
    st->invalidated = true;
    fuxi_stream_stop_timer_locked(st);
    os_unfair_lock_unlock(&st->lock);
}'''
    new_inv = '''static void fuxi_stream_invalidate(FuxiBaseObjectRef obj) {
    FuxiStreamStorage *st = (FuxiStreamStorage *)gCMBaseObjectGetDerivedStorage(obj);
    if (!st) return;
    os_unfair_lock_lock(&st->lock);
    bool wasRunning = st->running;
    st->invalidated = true;
    fuxi_stream_stop_timer_locked(st);
    os_unfair_lock_unlock(&st->lock);
    if (wasRunning) {
        k70_cam_stop(st->isFront);
    }
}'''
    assert out.count(old_inv) == 1, 'old_inv mismatch'
    out = out.replace(old_inv, new_inv, 1)

    old_start = '    fuxi_cam_log("stream(%s) START fps=%.1f", st->isFront ? "Front-WHITE" : "Back-BLUE", fps);'
    new_start = ('    uint32_t hwSlot = 0;\n'
                 '    bool hwOk = k70_cam_start(st->isFront, &hwSlot);\n'
                 '    fuxi_cam_log("stream(%s) START slot=%u hw=%d open=0x%x map=0x%x fps=%.1f",\n'
                 '                 st->isFront ? "Front-OV16A1Q" : "Back-IMX355", hwSlot, (int)hwOk,\n'
                 '                 (unsigned)gK70CamLastOpenErr, (unsigned)gK70CamLastMapErr, fps);')
    assert out.count(old_start) == 1, 'old_start mismatch'
    out = out.replace(old_start, new_start, 1)

    old_stop = '    if (wasRunning) {\n        fuxi_cam_log("stream(%s) STOP frames=%llu",\n                     st->isFront ? "Front-WHITE" : "Back-BLUE",'
    new_stop = '    if (wasRunning) {\n        k70_cam_stop(st->isFront);\n        fuxi_cam_log("stream(%s) STOP frames=%llu",\n                     st->isFront ? "Front-OV16A1Q" : "Back-IMX355",'
    assert out.count(old_stop) == 1, 'old_stop mismatch'
    out = out.replace(old_stop, new_stop, 1)

    out = out.replace('"Front-WHITE"', '"Front-OV16A1Q"').replace('"Back-BLUE"', '"Back-IMX355"')
    out = out.replace('(Front=WHITE, Back=BLUE)', '(Front=OV16A1Q, Back=IMX355, REAL-ONLY)')
    for bad in ('FuxiCameraFill', 'fuxi_camera_fill_', 'Front-WHITE', 'Back-BLUE', 'Front=WHITE', 'Back=BLUE'):
        assert bad not in out, f'forbidden mock identifier remained: {bad}'
    return out


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    d2_cache.mkdir(mode=0o700, exist_ok=True)

    # 1. Build real-frame-only ISP.mediacapture v2 on /Volumes/data2
    out_dir = d2_cache / 'camhal-2255'
    if out_dir.exists():
        shutil.rmtree(out_dir)
    mc_dir = out_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v2(src_in.read_text())
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV2.m'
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
    assert b'K70CameraLive-REAL-ONLY' in blob
    for bad in (b'FuxiCameraFill', b'Front-WHITE', b'Back-BLUE', b'fuxi_camera_fill_'):
        assert bad not in blob, f'forbidden string in binary: {bad}'
    subprocess.run(['codesign', '--force', '--sign', '-', '--pagesize', '4096',
                    '--identifier', BUNDLE_ID, str(dylib)], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(dylib)], check=True)
    info = subprocess.run(['codesign', '-dvvv', str(dylib)], capture_output=True, text=True, check=True)
    cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', info.stderr, re.M).group(1)
    (out_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID, 'target': 'ios27', 'real_frame_only': True,
        'cdhash': cdhash, 'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v2 ({len(blob)} B, cdhash={cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    # 2. Stage gpu-addon-work/<TAG> symlinked to /Volumes/data2 (0 MB on /Volumes/data)
    F = ROOT / 'build/vermeer-v57ap/full-bringup'
    addon_phys = d2_cache / ('addon-' + TAG)
    if addon_phys.exists():
        shutil.rmtree(addon_phys)
    addon_phys.mkdir(mode=0o700)
    A = F / 'gpu-addon-work' / TAG
    if A.is_symlink() or A.exists():
        if A.is_symlink():
            A.unlink()
        else:
            raise SystemExit(f'Refusing to overwrite existing directory {A}')
    A.symlink_to(addon_phys, target_is_directory=True)
    W = A / 'wifi'
    shutil.copytree(F / 'gpu-addon-work/r2-20261216-1149-camlive1524/wifi', W)
    subprocess.run([
        sys.executable, '-B', str(ROOT / 'ports/vermeer-v57ap-full/scripts/build_k70_gpu_addon.py'),
        '--tag', TAG,
        '--wifi-dir', str(W),
        '--bt-dir', str(F / 'm4-userspace/bt'),
        '--audio-dir', str(F / 'm5-userspace/audio'),
        '--bt-audio-plugin', str(F / 'os-assets/BTAudioHALPlugin.driver'),
        '--launchd-plist', str(F / 'os-assets/launchd.plist'),
        '--camera-dir', str(out_dir),
    ], check=True)
    rep = json.loads((A / f'k70-{TAG}-addon.json').read_text())
    print('DONE addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
