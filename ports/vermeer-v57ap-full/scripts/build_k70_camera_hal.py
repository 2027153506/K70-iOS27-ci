#!/usr/bin/env python3
"""Build K70 real-frame-only /System/Library/MediaCapture/ISP.mediacapture.
Removes all solid-color mock helpers from FuxiIspCapture.m and binds directly
to kernel AppleCameraUserClient via K70CameraClient.h + K70CameraDemosaic.h.
Returns NULL (not ready) whenever no real sensor frame exists."""
import argparse, hashlib, json, re, shutil, subprocess, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BUNDLE_ID = 'org.unixnu.k70.isp.mediacapture'

def patch_source(src_text: str) -> str:
    assert '#include "FuxiCameraFill.h"' in src_text
    out = src_text.replace(
        '#include "FuxiCameraFill.h"',
        '#include "K70CameraFormats.h"\n#include "K70CameraClient.h"\n'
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
        '    bool ok = false;\n'
        '    if (CVPixelBufferLockBaseAddress(pb, 0) == kCVReturnSuccess) {\n'
        '        if (CVPixelBufferIsPlanar(pb) && CVPixelBufferGetPlaneCount(pb) >= 2) {\n'
        '            uint8_t *yP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);\n'
        '            size_t yS = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);\n'
        '            uint8_t *uvP = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);\n'
        '            size_t uvS = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);\n'
        '            if (fuxi_camera_is_10bit_biplanar(actualFmt)) {\n'
        '                ok = k70_raw10_to_nv12_10bit(desc, yP, yS, uvP, uvS, actualW, actualH, actualFmt == FUXI_PIXFMT_X422);\n'
        '            } else {\n'
        '                ok = k70_raw10_to_nv12(desc, yP, yS, uvP, uvS, actualW, actualH);\n'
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
    out = out.replace(old_body, new_body)

    old_start = '    fuxi_cam_log("stream(%s) START fps=%.1f", st->isFront ? "Front-WHITE" : "Back-BLUE", fps);'
    new_start = ('    uint32_t hwSlot = 0;\n'
                 '    bool hwOk = k70_cam_start(st->isFront, &hwSlot);\n'
                 '    fuxi_cam_log("stream(%s) START slot=%u hw=%d fps=%.1f", st->isFront ? "Front-OV16A1Q" : "Back-IMX355", hwSlot, (int)hwOk, fps);')
    assert out.count(old_start) == 1, 'old_start mismatch'
    out = out.replace(old_start, new_start)

    old_stop = '    if (wasRunning) {\n        fuxi_cam_log("stream(%s) STOP frames=%llu",\n                     st->isFront ? "Front-WHITE" : "Back-BLUE",'
    new_stop = '    if (wasRunning) {\n        k70_cam_stop(st->isFront);\n        fuxi_cam_log("stream(%s) STOP frames=%llu",\n                     st->isFront ? "Front-OV16A1Q" : "Back-IMX355",'
    assert out.count(old_stop) == 1, 'old_stop mismatch'
    out = out.replace(old_stop, new_stop)

    out = out.replace('"Front-WHITE"', '"Front-OV16A1Q"').replace('"Back-BLUE"', '"Back-IMX355"')
    out = out.replace('(Front=WHITE, Back=BLUE)', '(Front=OV16A1Q, Back=IMX355, REAL-ONLY)')
    for bad in ('FuxiCameraFill', 'fuxi_camera_fill_', 'Front-WHITE', 'Back-BLUE', 'Front=WHITE', 'Back=BLUE'):
        assert bad not in out, f'forbidden mock identifier remained: {bad}'
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('output_dir', type=Path)
    args = ap.parse_args()
    out_dir = args.output_dir.expanduser().resolve()
    mc_dir = out_dir / 'MediaCapture'
    if mc_dir.exists():
        shutil.rmtree(mc_dir)
    mc_dir.mkdir(parents=True, exist_ok=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    cam_inc = ROOT / 'ports/vermeer-v57ap-full/camera'
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        patched = Path(td) / 'K70IspCapture.m'
        patched.write_text(patch_source(src_in.read_text()))
        subprocess.run([
            'xcrun', 'clang', '-target', 'arm64e-apple-ios27.0', '-isysroot', sdk,
            '-I', str(cam_inc), '-O2', '-g0', '-fobjc-arc', '-fvisibility=hidden',
            '-Wall', '-Wextra', '-Wno-unused-function', '-Wno-unused-variable',
            '-dynamiclib', '-install_name', '/System/Library/MediaCapture/ISP.mediacapture',
            '-framework', 'Foundation', '-framework', 'CoreFoundation',
            '-framework', 'CoreMedia', '-framework', 'CoreVideo', '-framework', 'IOKit',
            str(patched), '-o', str(dylib),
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
    report = {
        'bundle_id': BUNDLE_ID,
        'target': 'ios27',
        'real_frame_only': True,
        'cdhash': cdhash,
        'sha256': hashlib.sha256(blob).hexdigest(),
        'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }
    (out_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(f'Built real-frame-only {dylib} ({len(blob)} B, cdhash={cdhash}, sha256={report["sha256"][:12]})')

if __name__ == '__main__':
    main()
