"""Build unified production addon r2-20261216-1149-camlive0800 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v6:
  * Preserves ALL verified live120cam5 stability fixes (K70CameraDemosaicV2, K70CameraClientV2,
    CIContext Metal->SW guard, Prewarm OOM guard on com.apple.coremedia.precompilation +
    class/instance prewarm* guards, AudioRemixSessionManager direct BNNS crash guard).
  * Removes the 6 speculative global class-wide bool hooks (redEyeReduction*, cinematicAudio*)
    that were added in live120cam3/4 and could distort BWGraph format resolution.
  * Adds zero-overhead failure-only diagnostics on -[BWNodeConnection resolveCommonBufferFormat]
    and -[BWGraph _resolveFormats:] so any remaining -666 logs the exact failing connection,
    node classes, attachedMediaKeys, passthrough modes, and formatRequirements.
- Apple ID / iCloud / App Store runtime + automatic root clock sync:
  * Patched arm64e fuxi-anisetted (compiled against cached Redwood apple-auth + mbedtls static libs)
    with automatic root clock sync via LAN relay /healthz unix_time + RFC 5905 UDP NTP
    (eliminating the 1970-01-01 clock -> gsa.apple.com TLS pinning -999 & stale OTP failure!).
  * libFuxiAppleID.dylib + --akd-mobile-tmp + etc/absinthe-relay.txt -> <HOST_LAN_IP>:16969.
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
import build_live120cam5_addon as cam5

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive0800'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

CLOCK_SYNC_CODE = r'''
static bool k70_apply_unix_time(int64_t sec, const char *src) {
    if (sec < 1700000000LL || sec > 2147483647LL) return false;
    struct timeval tv;
    tv.tv_sec = (time_t)sec;
    tv.tv_usec = 0;
    int rc = settimeofday(&tv, NULL);
    int err = (rc == 0) ? 0 : errno;
    os_log_error(g_log, "fuxi-anisetted: clock synced via %{public}s -> %lld (rc=%d errno=%d now=%lld)",
                 src, (long long)sec, rc, err, (long long)time(NULL));
    return (rc == 0 && time(NULL) >= 1700000000LL);
}

static bool k70_sync_clock_from_relay(void) {
    static const char *kPaths[] = {
        "/private/var/db/fuxi-absinthe-relay.txt",
        "/private/var/ngpu/etc/absinthe-relay.txt",
    };
    char spec[128] = {0};
    for (size_t i = 0; i < 2; ++i) {
        FILE *f = fopen(kPaths[i], "r");
        if (!f) continue;
        if (fgets(spec, sizeof(spec), f)) {
            fclose(f);
            break;
        }
        fclose(f);
    }
    if (!spec[0]) return false;
    char *nl = strpbrk(spec, "\r\n \t");
    if (nl) *nl = '\0';
    char *colon = strchr(spec, ':');
    uint16_t port = 16969;
    if (colon) {
        *colon = '\0';
        unsigned long p = strtoul(colon + 1, NULL, 10);
        if (p > 0 && p <= 65535) port = (uint16_t)p;
    }
    struct in_addr ina;
    if (inet_pton(AF_INET, spec, &ina) != 1) return false;
    int fd = connect_nonblock_ms(ina, port, 1500);
    if (fd < 0) return false;
    struct timeval tv = {2, 0};
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    char req[256];
    int rl = snprintf(req, sizeof(req),
                      "GET /healthz HTTP/1.1\r\nHost: %s:%u\r\nConnection: close\r\n\r\n",
                      spec, (unsigned)port);
    bool ok = false;
    if (rl > 0 && send(fd, req, (size_t)rl, 0) == rl) {
        char resp[1024];
        size_t tot = 0;
        while (tot + 1 < sizeof(resp)) {
            ssize_t n = recv(fd, resp + tot, sizeof(resp) - 1 - tot, 0);
            if (n <= 0) break;
            tot += (size_t)n;
        }
        resp[tot] = '\0';
        const char *u = strstr(resp, "\"unix_time\":");
        if (u) {
            long long sec = strtoll(u + 12, NULL, 10);
            char tag[96];
            snprintf(tag, sizeof(tag), "relay-%s:%u", spec, (unsigned)port);
            ok = k70_apply_unix_time(sec, tag);
        }
    }
    close(fd);
    return ok;
}

static bool k70_sync_clock_from_ntp(void) {
    static const char *kHosts[] = {
        "time.apple.com",
        "ntp.aliyun.com",
        "time.cloudflare.com",
        "pool.ntp.org",
    };
    for (size_t i = 0; i < sizeof(kHosts) / sizeof(kHosts[0]); ++i) {
        struct addrinfo hints;
        memset(&hints, 0, sizeof(hints));
        hints.ai_family = AF_INET;
        hints.ai_socktype = SOCK_DGRAM;
        struct addrinfo *res = NULL;
        if (getaddrinfo(kHosts[i], "123", &hints, &res) != 0 || !res) continue;
        int fd = socket(AF_INET, SOCK_DGRAM, 0);
        bool ok = false;
        if (fd >= 0) {
            uint8_t pkt[48];
            memset(pkt, 0, sizeof(pkt));
            pkt[0] = 0x1b; /* LI=0, VN=3, Mode=3 (client) */
            if (sendto(fd, pkt, sizeof(pkt), 0, res->ai_addr, res->ai_addrlen) == (ssize_t)sizeof(pkt)) {
                struct pollfd pfd = { fd, POLLIN, 0 };
                if (poll(&pfd, 1, 1500) > 0 && (pfd.revents & POLLIN)) {
                    uint8_t rep[48];
                    ssize_t got = recv(fd, rep, sizeof(rep), 0);
                    if (got >= 48) {
                        uint32_t ntp_sec = ((uint32_t)rep[40] << 24) |
                                           ((uint32_t)rep[41] << 16) |
                                           ((uint32_t)rep[42] << 8)  |
                                           ((uint32_t)rep[43]);
                        if (ntp_sec > 2208988800u) {
                            int64_t unix_sec = (int64_t)ntp_sec - 2208988800LL;
                            char tag[96];
                            snprintf(tag, sizeof(tag), "ntp-%s", kHosts[i]);
                            ok = k70_apply_unix_time(unix_sec, tag);
                        }
                    }
                }
            }
            close(fd);
        }
        freeaddrinfo(res);
        if (ok) return true;
    }
    return false;
}

static void k70_ensure_clock_synced(void) {
    if (time(NULL) >= 1700000000LL) return;
    if (k70_sync_clock_from_relay()) return;
    (void)k70_sync_clock_from_ntp();
}

static void *k70_clock_sync_thread(void *arg) {
    (void)arg;
    for (int attempt = 0; !g_stop && time(NULL) < 1700000000LL && attempt < 180; ++attempt) {
        k70_ensure_clock_synced();
        if (time(NULL) >= 1700000000LL) break;
        struct timespec ts = { 2, 0 };
        (void)nanosleep(&ts, NULL);
    }
    return NULL;
}
'''

BWGRAPH_DIAG_CODE = r'''
static IMP gK70OrigResolveCommon = NULL;
static IMP gK70OrigResolveFormats = NULL;
static volatile unsigned gK70FormatDiagCount = 0;

static NSString *k70_safe_desc(id obj) {
    if (!obj) return @"nil";
    @try {
        NSString *s = [obj description];
        if (!s) return @"(null)";
        s = [s stringByReplacingOccurrencesOfString:@"\n" withString:@" "];
        if (s.length > 220) s = [[s substringToIndex:220] stringByAppendingString:@"..."];
        return s;
    } @catch (NSException *ex) {
        (void)ex;
        return @"(exc)";
    }
}

static NSString *k70_node_tag(id node) {
    if (!node) return @"nil";
    @try {
        const char *cn = class_getName(object_getClass(node));
        NSString *nm = [node respondsToSelector:@selector(name)]
            ? ((id (*)(id, SEL))objc_msgSend)(node, @selector(name)) : nil;
        return [NSString stringWithFormat:@"%s(%@)", cn ?: "?", nm ?: @"-"];
    } @catch (NSException *ex) {
        (void)ex;
        return @"(exc)";
    }
}

static BOOL k70_bw_resolve_common_buffer_format(id self, SEL _cmd) {
    BOOL ok = ((BOOL (*)(id, SEL))gK70OrigResolveCommon)(self, _cmd);
    if (!ok && __atomic_fetch_add(&gK70FormatDiagCount, 1u, __ATOMIC_RELAXED) < 32u) {
        @try {
            id outObj = [self respondsToSelector:sel_registerName("output")]
                ? ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("output")) : nil;
            id inObj = [self respondsToSelector:sel_registerName("input")]
                ? ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("input")) : nil;
            id srcNode = (outObj && [outObj respondsToSelector:sel_registerName("node")])
                ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("node")) : nil;
            id dstNode = (inObj && [inObj respondsToSelector:sel_registerName("node")])
                ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("node")) : nil;
            uint32_t mt = (outObj && [outObj respondsToSelector:sel_registerName("mediaType")])
                ? ((uint32_t (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("mediaType")) : 0u;
            char fcc[5] = {
                (char)((mt >> 24) & 0xff), (char)((mt >> 16) & 0xff),
                (char)((mt >> 8) & 0xff), (char)(mt & 0xff), 0
            };
            id outKeys = (outObj && [outObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")])
                ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
            id inKeys = (inObj && [inObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")])
                ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
            id outReq = (outObj && [outObj respondsToSelector:sel_registerName("formatRequirements")])
                ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("formatRequirements")) : nil;
            id inReq = (inObj && [inObj respondsToSelector:sel_registerName("formatRequirements")])
                ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("formatRequirements")) : nil;
            id outFmt = (outObj && [outObj respondsToSelector:sel_registerName("format")])
                ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("format")) : nil;
            fuxi_cam_log("BWNodeConnection resolveCommonBufferFormat FAIL: %s -> %s mt=%.4s outKeys=%s inKeys=%s",
                         k70_node_tag(srcNode).UTF8String, k70_node_tag(dstNode).UTF8String, fcc,
                         k70_safe_desc(outKeys).UTF8String, k70_safe_desc(inKeys).UTF8String);
            fuxi_cam_log("  outFmt=%s | outReq=%s | inReq=%s",
                         k70_safe_desc(outFmt).UTF8String,
                         k70_safe_desc(outReq).UTF8String,
                         k70_safe_desc(inReq).UTF8String);
        } @catch (NSException *ex) {
            fuxi_cam_log("BWNodeConnection diag exc: %s", ex.reason.UTF8String ?: "?");
        }
    }
    return ok;
}

static BOOL k70_bw_graph_resolve_formats(id self, SEL _cmd, NSError * __autoreleasing *errOut) {
    unsigned before = __atomic_load_n(&gK70FormatDiagCount, __ATOMIC_RELAXED);
    BOOL ok = ((BOOL (*)(id, SEL, NSError * __autoreleasing *))gK70OrigResolveFormats)(self, _cmd, errOut);
    if (!ok) {
        unsigned after = __atomic_load_n(&gK70FormatDiagCount, __ATOMIC_RELAXED);
        if (after == before && __atomic_fetch_add(&gK70FormatDiagCount, 1u, __ATOMIC_RELAXED) < 32u) {
            /* Failed BEFORE resolveCommonBufferFormat -> attachedMediaKeys mismatch! Dump offending edge. */
            @try {
                SEL enumSel = sel_registerName("_reverseDepthFirstEnumeratorWithVertexOrdering:");
                id nodes = [self respondsToSelector:enumSel]
                    ? ((id (*)(id, SEL, int))objc_msgSend)(self, enumSel, 1) : nil;
                for (id node in nodes) {
                    NSArray *outs = [node respondsToSelector:sel_registerName("outputs")]
                        ? ((id (*)(id, SEL))objc_msgSend)(node, sel_registerName("outputs")) : nil;
                    for (id outObj in outs) {
                        id conn = [outObj respondsToSelector:sel_registerName("connection")]
                            ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("connection")) : nil;
                        id inObj = (conn && [conn respondsToSelector:sel_registerName("input")])
                            ? ((id (*)(id, SEL))objc_msgSend)(conn, sel_registerName("input")) : nil;
                        if (!inObj) continue;
                        NSArray *outKeys = [outObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")]
                            ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
                        NSArray *inKeys = [inObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")]
                            ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
                        if (outKeys.count == 0 && inKeys.count == 0) continue;
                        int outPt = [outObj respondsToSelector:sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")]
                            ? ((int (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")) : -1;
                        int inPt = [inObj respondsToSelector:sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")]
                            ? ((int (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")) : -1;
                        bool mismatch = false;
                        for (id k in outKeys) {
                            if (inPt == 0 && ![inKeys containsObject:k]) { mismatch = true; break; }
                        }
                        if (!mismatch) {
                            for (id k in inKeys) {
                                if (outPt == 0 && ![outKeys containsObject:k]) { mismatch = true; break; }
                            }
                        }
                        if (mismatch) {
                            id dstNode = [inObj respondsToSelector:sel_registerName("node")]
                                ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("node")) : nil;
                            fuxi_cam_log("BWGraph _resolveFormats ATTACHED-KEY MISMATCH: %s -> %s outPT=%d inPT=%d outKeys=%s inKeys=%s",
                                         k70_node_tag(node).UTF8String, k70_node_tag(dstNode).UTF8String,
                                         outPt, inPt,
                                         k70_safe_desc(outKeys).UTF8String, k70_safe_desc(inKeys).UTF8String);
                        }
                    }
                }
            } @catch (NSException *ex) {
                fuxi_cam_log("BWGraph attached-key diag exc: %s", ex.reason.UTF8String ?: "?");
            }
        }
    }
    return ok;
}

static void k70_install_bwgraph_format_diag(void) {
    Class connCls = objc_getClass("BWNodeConnection");
    if (connCls && !gK70OrigResolveCommon) {
        Method m = class_getInstanceMethod(connCls, sel_registerName("resolveCommonBufferFormat"));
        if (m) {
            gK70OrigResolveCommon = method_getImplementation(m);
            method_setImplementation(m, (IMP)k70_bw_resolve_common_buffer_format);
        }
    }
    Class gCls = objc_getClass("BWGraph");
    if (gCls && !gK70OrigResolveFormats) {
        Method m = class_getInstanceMethod(gCls, sel_registerName("_resolveFormats:"));
        if (m) {
            gK70OrigResolveFormats = method_getImplementation(m);
            method_setImplementation(m, (IMP)k70_bw_graph_resolve_formats);
        }
    }
    fuxi_cam_log("BWGraph format-diag hooks installed (conn=%d graph=%d)",
                 gK70OrigResolveCommon != NULL, gK70OrigResolveFormats != NULL);
}
'''


def patch_source_v6(src_text: str) -> str:
    out = cam5.patch_source_v5(src_text)
    # 1. Remove the 6 speculative global class-wide bool hooks (redEyeReduction*, cinematicAudio*)
    #    while keeping CIContext Metal->SW guard, Prewarm OOM guard, and AudioRemixSessionManager guard!
    speculative = (
        '            n += fuxi_hook_bool_property(classes[i], "redEyeReductionSupported", "setRedEyeReductionSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "redEyeReductionEnabled", "setRedEyeReductionEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCaptureSupported", "setCinematicAudioCaptureSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioEnabled", "setCinematicAudioEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCapture", "setCinematicAudioCapture:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCaptureEnabled", "setCinematicAudioCaptureEnabled:");'
    )
    assert out.count(speculative) == 1, 'speculative hooks block missing'
    out = out.replace(speculative, '            /* v6: speculative global redEyeReduction/cinematicAudio bool hooks removed */', 1)

    # 2. Install zero-overhead BWNodeConnection/BWGraph format-failure diagnostics
    anchor = '    Class bwGraph = objc_getClass("BWGraph");'
    assert out.count(anchor) == 1, 'BWGraph anchor missing'
    out = out.replace(
        'static void fuxi_hook_m2m_and_graph_diag(void) {',
        BWGRAPH_DIAG_CODE + '\nstatic void fuxi_hook_m2m_and_graph_diag(void) {',
        1,
    )
    out = out.replace(anchor, '    k70_install_bwgraph_format_diag();\n' + anchor, 1)
    return out


def build_clock_sync_anisetted(d2_cache: Path, sdk: str) -> Path:
    deps = d2_cache / 'redwood-anisette/deps'
    aa_lib = deps / 'libapple_auth_adi.a'
    mbed_lib = deps / 'libmbedcrypto.a'
    aa_inc = deps / 'aa-include'
    mbed_inc = deps / 'mbed-include'
    for p in (aa_lib, mbed_lib, aa_inc, mbed_inc):
        assert p.exists(), f'missing cached dep {p}'

    ani_src = ROOT / 'src/UniXNU-fuxi/package/fuxi-anisetted.mm'
    text = ani_src.read_text()
    h_anchor = 'static void\nhandle_client(int cfd)\n{'
    assert text.count(h_anchor) == 1, 'handle_client anchor missing'
    text = text.replace(
        h_anchor,
        CLOCK_SYNC_CODE + '\n' + h_anchor + '\n    k70_ensure_clock_synced();',
        1,
    )
    m_anchor = '    os_log_error(g_log, "fuxi-anisetted: listening on 127.0.0.1:%u state_dir=%{public}s (apple-auth %{public}s)",\n                 (unsigned)port, g_state.state_dir.c_str(), apple_auth::version() ?: "unknown");'
    assert text.count(m_anchor) == 1, 'main listen anchor missing'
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

    out_dir = d2_cache / 'redwood-anisette-v2'
    out_dir.mkdir(parents=True, exist_ok=True)
    out_bin = out_dir / 'fuxi-anisetted'
    with tempfile.TemporaryDirectory() as td:
        mm = Path(td) / 'fuxi-anisetted-clock.mm'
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
    assert b'clock synced via' in blob and b'time.apple.com' in blob
    print(f'BUILT fuxi-anisetted v2 with root clock sync ({len(blob)} B, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)
    return out_bin


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 1. Build ISP.mediacapture v6 on /Volumes/data2
    cam_dir = d2_cache / 'camhal-0800'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v6(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV6.m'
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
                 b'BWGraph format-diag hooks installed', b'resolveCommonBufferFormat FAIL'):
        assert need in blob, f'missing expected marker {need}'
    for bad in (b'FuxiCameraFill', b'Front-WHITE', b'Back-BLUE', b'fuxi_camera_fill_',
                b'setCinematicAudioCaptureSupported:', b'setRedEyeReductionSupported:'):
        assert bad not in blob, f'forbidden string in binary: {bad}'
    subprocess.run(['codesign', '--force', '--sign', '-', '--pagesize', '4096',
                    '--identifier', BUNDLE_ID, str(dylib)], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(dylib)], check=True)
    info = subprocess.run(['codesign', '-dvvv', str(dylib)], capture_output=True, text=True, check=True)
    cam_cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', info.stderr, re.M).group(1)
    (cam_dir / 'report.json').write_text(json.dumps({
        'bundle_id': BUNDLE_ID, 'target': 'ios27', 'real_frame_only': True,
        'ci_sw_guard': True, 'prewarm_oom_guard': True, 'inference_prewarm_guard': True,
        'audio_remix_bnns_guard': True, 'bwgraph_format_diag': True,
        'cdhash': cam_cdhash, 'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v6 ({len(blob)} B, cdhash={cam_cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    # 2. Build clock-sync-enhanced fuxi-anisetted + libFuxiAppleID.dylib + absinthe-relay.txt
    ani_bin = build_clock_sync_anisetted(d2_cache, sdk)
    aid_dir = d2_cache / 'appleid-0800'
    subprocess.run([
        sys.executable, '-B', str(ROOT / 'src/UniXNU-fuxi/scripts/build-appleid-userspace.py'),
        str(aid_dir), 'ios27',
        '--anisetted-bin', str(ani_bin),
        '--absinthe-relay', ABSINTHE_RELAY,
    ], check=True)
    aid_rep = json.loads((aid_dir / 'report.json').read_text())
    lib_cdhash = aid_rep['cdhashes']['libFuxiAppleID.dylib']
    ani_cdhash = aid_rep['cdhashes']['fuxi-anisetted']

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
    for label, h in (('ISP.mediacapture v6', cam_cdhash), ('libFuxiAppleID.dylib', lib_cdhash), ('fuxi-anisetted v2', ani_cdhash)):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    cam4.verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph format-diag hooks installed')
    cam4.verify_ngpuadd2_member(addon_path, 'wifi-bin/fuxi-anisetted', b'clock synced via')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
