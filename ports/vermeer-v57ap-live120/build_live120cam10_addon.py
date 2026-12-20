"""Build unified production addon r2-20261216-1149-camlive1000 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v9 (reuses verified camhal-0900: native scheme=5 preview graph,
  real-frame-only K70CameraClientV2, KST status telemetry, zero solid-color fallback).
- Apple ID / iCloud / App Store runtime v6:
  * Patched arm64e fuxi-anisetted v5 (compiled from temporary copy; src/ untouched):
    - Keeps v4 instant relay clock sync, delayed NTP fallback (attempt >= 15), and loopback
      Absinthe proxy on 127.0.0.1:6969 (/absinthe-healthz, POST /absinthe-sign).
    - Adds dedicated loopback SAP/Mescal proxy listener on 127.0.0.1:8099 (the exact port
      libFuxiAppleID.dylib connects to in fuxi_sapd_sign() / fuxi_sapd_log()):
      * POST /sign -> forwards payload (up to 256 KB) to Mac relay POST /mescal-sign
        (native AppleMediaServices AMSMescalSession defaultSession -> 501-byte FairPlay SAP sig).
      * POST /log -> fast 200 OK + concise os_log breadcrumb.
      * GET /health | /healthz -> 200 OK JSON.
      * Detached worker thread per connection so concurrent App Store / AMS requests never block.
  * Patched arm64e libFuxiAppleID.dylib v5 (compiled from temporary copy; src/ untouched):
    - Keeps ALL v4 iCloud / Sign Out fixes intact (appleaccountd, familycircled, cloudd, ind, cdpd,
      findmydeviced, findmylocated, gsas/idmsa/icloud/appleid header alignment, loopback Absinthe).
    - Adds amsengagementd, storekitd, and appstorecomponentsd to the App Store Mescal + Anisette
      role group (kRoleKeychain | kRoleBagShim | kRoleFairPlayUA | kRoleAnisette | kRoleMescal).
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
import build_live120cam9_addon as cam9

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive1000'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

SAPD_PROXY_V5_CODE = r'''
static bool k70_sapd_recv_req(int cfd, std::string &method_out, std::string &path_out,
                              std::vector<uint8_t> &body_out) {
    method_out.clear();
    path_out.clear();
    body_out.clear();
    std::vector<uint8_t> raw;
    raw.reserve(1024u);
    size_t hdr_end = 0u;
    char chunk[2048];
    while (!fuxi_ani_find_hdr_end((const char *)raw.data(), raw.size(), &hdr_end)) {
        if (raw.size() >= 8192u) return false;
        ssize_t n = recv(cfd, chunk, sizeof(chunk), 0);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        raw.insert(raw.end(), (const uint8_t *)chunk, (const uint8_t *)chunk + n);
    }
    size_t rl_end = 0u;
    while (rl_end + 1u < hdr_end && !(raw[rl_end] == '\r' && raw[rl_end + 1u] == '\n')) rl_end++;
    const char *rl = (const char *)raw.data();
    size_t sp1 = 0u;
    while (sp1 < rl_end && rl[sp1] != ' ') sp1++;
    if (sp1 == 0u || sp1 > 15u || sp1 + 1u >= rl_end) return false;
    size_t pstart = sp1 + 1u;
    size_t sp2 = pstart;
    while (sp2 < rl_end && rl[sp2] != ' ') sp2++;
    if (sp2 <= pstart || rl[pstart] != '/') return false;
    method_out.assign(rl, sp1);
    path_out.assign(rl + pstart, sp2 - pstart);

    size_t cl = 0u;
    std::string hdrs((const char *)raw.data(), hdr_end);
    size_t pos = 0u;
    while (pos < hdrs.size()) {
        size_t eol = hdrs.find("\r\n", pos);
        if (eol == std::string::npos) break;
        if (eol - pos >= 15u && strncasecmp(hdrs.c_str() + pos, "Content-Length:", 15u) == 0) {
            const char *vp = hdrs.c_str() + pos + 15u;
            while (*vp == ' ' || *vp == '\t') vp++;
            unsigned long v = strtoul(vp, NULL, 10);
            if (v > 262144u) return false;
            cl = (size_t)v;
            break;
        }
        pos = eol + 2u;
    }
    size_t need = hdr_end + cl;
    while (raw.size() < need) {
        size_t rem = need - raw.size();
        ssize_t n = recv(cfd, chunk, rem < sizeof(chunk) ? rem : sizeof(chunk), 0);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        raw.insert(raw.end(), (const uint8_t *)chunk, (const uint8_t *)chunk + n);
    }
    if (cl > 0u) body_out.assign(raw.begin() + (ptrdiff_t)hdr_end, raw.begin() + (ptrdiff_t)need);
    return true;
}

static void k70_handle_mescal_sign(int cfd, const std::vector<uint8_t> &req_body) {
    struct in_addr ina;
    uint16_t port = 16969;
    char host[64] = {0};
    if (!k70_read_relay_endpoint(&ina, &port, host, sizeof(host))) {
        os_log_error(g_log, "fuxi-anisetted: sapd /sign no relay config");
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"no_relay_config\"}");
        return;
    }
    struct timeval ctv = {15, 0};
    (void)setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &ctv, sizeof(ctv));

    int fd = connect_nonblock_ms(ina, port, 3000);
    if (fd < 0) fd = connect_nonblock_ms(ina, port, 3000);
    if (fd < 0) {
        os_log_error(g_log, "fuxi-anisetted: sapd /sign %{public}s:%u connect failed", host, (unsigned)port);
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"relay_unreachable\"}");
        return;
    }
    struct timeval rtv = {15, 0};
    struct timeval stv = {5, 0};
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &rtv, sizeof(rtv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &stv, sizeof(stv));

    char hdr[256];
    int hl = snprintf(hdr, sizeof(hdr),
                      "POST /mescal-sign HTTP/1.1\r\nHost: %s:%u\r\nContent-Type: application/octet-stream\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n",
                      host, (unsigned)port, req_body.size());
    if (hl > 0) send_all(fd, hdr, (size_t)hl);
    if (!req_body.empty()) send_all(fd, req_body.data(), req_body.size());

    std::vector<uint8_t> resp;
    resp.reserve(2048u);
    uint8_t buf[2048];
    ssize_t n;
    while ((n = recv(fd, buf, sizeof(buf), 0)) > 0) {
        resp.insert(resp.end(), buf, buf + n);
        if (resp.size() >= 65536u) break;
    }
    close(fd);

    size_t hdr_end = 0u;
    if (!fuxi_ani_find_hdr_end((const char *)resp.data(), resp.size(), &hdr_end) ||
        hdr_end < 12u ||
        (memcmp(resp.data(), "HTTP/1.1 200", 12u) != 0 && memcmp(resp.data(), "HTTP/1.0 200", 12u) != 0)) {
        os_log_error(g_log, "fuxi-anisetted: sapd POST /sign (%zu B) -> %{public}s:%u bad resp len=%zu",
                     req_body.size(), host, (unsigned)port, resp.size());
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"mescal_sign_failed\"}");
        return;
    }
    size_t sig_len = resp.size() - hdr_end;
    unsigned sig_head = (sig_len > 0u) ? (unsigned)resp[hdr_end] : 0u;
    os_log_error(g_log, "fuxi-anisetted: sapd POST /sign (%zu B) -> %{public}s:%u 200 OK sig=%zu B head=0x%02x",
                 req_body.size(), host, (unsigned)port, sig_len, sig_head);
    k70_send_http_bytes(cfd, 200, "OK", "application/octet-stream",
                        sig_len ? (resp.data() + hdr_end) : NULL, sig_len);
}

static void *k70_sapd_client_worker(void *arg) {
    int cfd = (int)(intptr_t)arg;
    @autoreleasepool {
        struct timeval tv = {5, 0};
        (void)setsockopt(cfd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        (void)setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        std::string method, path;
        std::vector<uint8_t> body;
        if (k70_sapd_recv_req(cfd, method, path, body)) {
            if (fuxi_ani_path_is_endpoint(path.c_str(), "/sign")) {
                k70_handle_mescal_sign(cfd, body);
            } else if (fuxi_ani_path_is_endpoint(path.c_str(), "/log")) {
                if (!body.empty()) {
                    size_t take = body.size() > 240u ? 240u : body.size();
                    std::string msg((const char *)body.data(), take);
                    os_log_error(g_log, "fuxi-sapd-log: %{public}s", msg.c_str());
                }
                k70_send_http_bytes(cfd, 200, "OK", "text/plain", "ok", 2u);
            } else if (fuxi_ani_path_is_endpoint(path.c_str(), "/health") ||
                       fuxi_ani_path_is_endpoint(path.c_str(), "/healthz")) {
                send_http_json(cfd, 200, "OK", "{\"ok\":true,\"proxy\":\"mescal-8099\"}");
            } else {
                send_http_json(cfd, 404, "Not Found", "{\"error\":\"not_found\"}");
            }
        }
        close(cfd);
    }
    return NULL;
}

static void *k70_sapd_server_thread(void *arg) {
    (void)arg;
    int sfd = socket(AF_INET, SOCK_STREAM, 0);
    if (sfd < 0) {
        os_log_error(g_log, "fuxi-anisetted: sapd 8099 socket() failed errno=%d", errno);
        return NULL;
    }
    fuxi_set_socket_flags(sfd);
    int one = 1;
    (void)setsockopt(sfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in sa;
    memset(&sa, 0, sizeof(sa));
    sa.sin_family = AF_INET;
    sa.sin_port = htons(8099);
    sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(sfd, (struct sockaddr *)&sa, sizeof(sa)) != 0 || listen(sfd, 32) != 0) {
        os_log_error(g_log, "fuxi-anisetted: sapd bind/listen 127.0.0.1:8099 failed errno=%d", errno);
        close(sfd);
        return NULL;
    }
    os_log_error(g_log, "fuxi-anisetted: sapd Mescal proxy listening on 127.0.0.1:8099");
    while (!g_stop) {
        struct pollfd pfd = { sfd, POLLIN, 0 };
        int pr = poll(&pfd, 1, 1000);
        if (pr <= 0) continue;
        if ((pfd.revents & (POLLERR | POLLNVAL)) != 0 && (pfd.revents & POLLIN) == 0) break;
        int cfd = accept(sfd, NULL, NULL);
        if (cfd < 0) continue;
        fuxi_set_socket_flags(cfd);
        pthread_t tid;
        if (pthread_create(&tid, NULL, k70_sapd_client_worker, (void *)(intptr_t)cfd) == 0) {
            pthread_detach(tid);
        } else {
            k70_sapd_client_worker((void *)(intptr_t)cfd);
        }
    }
    close(sfd);
    return NULL;
}
'''


def build_anisetted_v5(d2_cache: Path, sdk: str) -> Path:
    deps = d2_cache / 'redwood-anisette/deps'
    aa_lib = deps / 'libapple_auth_adi.a'
    mbed_lib = deps / 'libmbedcrypto.a'
    aa_inc = deps / 'aa-include'
    mbed_inc = deps / 'mbed-include'
    for p in (aa_lib, mbed_lib, aa_inc, mbed_inc):
        assert p.exists(), f'missing cached dep {p}'

    ani_src = ROOT / 'src/UniXNU-fuxi/package/fuxi-anisetted.mm'
    text = ani_src.read_text()

    v4_code = cam7.ANISETTED_V3_CODE.replace(
        '        if (k70_sync_clock_from_ntp()) break;',
        '        if (attempt >= 15 && k70_sync_clock_from_ntp()) break;',
        1,
    )
    assert 'attempt >= 15' in v4_code

    h_anchor = 'static void\nhandle_client(int cfd)\n{'
    assert text.count(h_anchor) == 1
    text = text.replace(h_anchor, v4_code + '\n' + SAPD_PROXY_V5_CODE + '\n' + h_anchor + '\n    k70_fast_clock_sync_nonblocking();', 1)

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
        '        pthread_t sap_tid;\n'
        '        if (pthread_create(&sap_tid, NULL, k70_sapd_server_thread, NULL) == 0) {\n'
        '            pthread_detach(sap_tid);\n'
        '        }\n'
        '    }',
        1,
    )

    out_dir = d2_cache / 'redwood-anisette-v5'
    out_dir.mkdir(parents=True, exist_ok=True)
    out_bin = out_dir / 'fuxi-anisetted'
    with tempfile.TemporaryDirectory() as td:
        mm = Path(td) / 'fuxi-anisetted-v5.mm'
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
    for need in (b'clock synced via', b'/absinthe-healthz', b'/absinthe-sign',
                 b'proxy POST /absinthe-sign', b'sapd Mescal proxy listening on 127.0.0.1:8099',
                 b'POST /mescal-sign HTTP/1.1'):
        assert need in blob, f'missing marker {need}'
    print(f'BUILT fuxi-anisetted v5 ({len(blob)} B, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)
    return out_bin


def build_appleid_v5(aid_dir: Path, ani_bin: Path, sdk: str) -> dict:
    if aid_dir.exists():
        shutil.rmtree(aid_dir)
    aid_dir.mkdir(parents=True)

    src_text = (ROOT / 'src/UniXNU-fuxi/package/FuxiAppleID.mm').read_text()

    # 1. Loopback 127.0.0.1:6969 Absinthe proxy fallback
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

    # 2b. Add amsengagementd, storekitd, appstorecomponentsd to App Store Mescal + Anisette role group
    old_store_roles = '''    } else if (!strcmp(prog, "appstored") || !strcmp(prog, "itunesstored") ||
               !strcmp(prog, "amsaccountsd") || !strcmp(prog, "AppStore")) {'''
    new_store_roles = '''    } else if (!strcmp(prog, "appstored") || !strcmp(prog, "itunesstored") ||
               !strcmp(prog, "amsaccountsd") || !strcmp(prog, "AppStore") ||
               !strcmp(prog, "amsengagementd") || !strcmp(prog, "storekitd") ||
               !strcmp(prog, "appstorecomponentsd")) {'''
    assert patched.count(old_store_roles) == 1
    patched = patched.replace(old_store_roles, new_store_roles, 1)

    # 3. Broaden X-Apple-MD / X-Apple-MD-M in fuxi_align_icloud_mreq to ALL /setup/ & setup.* URLs
    old_setup_cond = '    if ([urlStr containsString:@"/setup/signin/v2/login"] || [urlStr containsString:@"/setup/iosbuddy/"]) {'
    new_setup_cond = '    if ([urlStr containsString:@"/setup/"] || [(mreq.URL.host ?: @"").lowercaseString hasPrefix:@"setup."]) {'
    assert patched.count(old_setup_cond) == 1
    patched = patched.replace(old_setup_cond, new_setup_cond, 1)

    # 4. Fix fuxi_patch_anisette_hdr_dict(): match gsas/idmsa + all *.icloud.com & /setup/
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
        mm = Path(td) / 'FuxiAppleID_v5.mm'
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
                 b'findmydeviced', b'findmylocated', b'appleid.apple.com',
                 b'amsengagementd', b'storekitd', b'appstorecomponentsd'):
        assert need in blob, f'missing marker {need}'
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
    print(f'BUILT libFuxiAppleID.dylib v5 ({len(blob)} B, cdhash={lib_cdhash}) + fuxi-anisetted v5 (cdhash={ani_cdhash})', flush=True)
    return {'lib_cdhash': lib_cdhash, 'ani_cdhash': ani_cdhash}


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 1. Reuse verified real-frame-only ISP.mediacapture v9
    cam_dir = d2_cache / 'camhal-0900'
    cam_rep = json.loads((cam_dir / 'report.json').read_text())
    cam_cdhash = cam_rep['cdhash']
    assert (cam_dir / 'MediaCapture/ISP.mediacapture').is_file()
    print(f'REUSING ISP.mediacapture v9 (cdhash={cam_cdhash}, sha256={cam_rep["sha256"][:12]})', flush=True)

    # 2. Build fuxi-anisetted v5 (with 127.0.0.1:8099 SAP proxy) + libFuxiAppleID.dylib v5
    ani_bin = build_anisetted_v5(d2_cache, sdk)
    aid_dir = d2_cache / 'appleid-1000'
    aid_hashes = build_appleid_v5(aid_dir, ani_bin, sdk)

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
        ('libFuxiAppleID.dylib v5', aid_hashes['lib_cdhash']),
        ('fuxi-anisetted v5', aid_hashes['ani_cdhash']),
    ):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    cam4.verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v9-scheme5 ACTIVE')
    cam4.verify_ngpuadd2_member(addon_path, 'wifi-bin/fuxi-anisetted', b'sapd Mescal proxy listening on 127.0.0.1:8099')
    cam4.verify_ngpuadd2_member(addon_path, 'bluetooth-lib/libFuxiAppleID.dylib', b'amsengagementd')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
