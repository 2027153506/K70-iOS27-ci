"""Build unified production addon r2-20261216-1149-camlive0040 on /Volumes/data2:
- Real-frame-only ISP.mediacapture v7:
  * Preserves ALL verified live120cam5/v6 stability fixes (K70CameraDemosaicV2, K70CameraClientV2,
    CIContext Metal->SW guard, Prewarm OOM guard, AudioRemixSessionManager BNNS crash guard,
    speculative global bool hooks removed).
  * Adds UNCONDITIONAL BWGraph commitConfigurationWithID:error:, _resolveFormats:, and
    BWNodeConnection resolveCommonBufferFormat failure diagnostics (with call/fail counters
    and full unresolved-edge + attachedMediaKeys + formatRequirements dump) so -666 can
    never occur silently.
- Apple ID / iCloud / App Store runtime v3 (fixes accountsd EPERM sandbox stall on "正在登录"):
  * Patched arm64e fuxi-anisetted v3:
    - Non-blocking handle_client() clock check (fast LAN relay only; background thread handles NTP).
    - Loopback Absinthe proxy routes on 127.0.0.1:6969:
        GET  /absinthe-healthz -> forwards GET /healthz to LAN relay (<HOST_LAN_IP>:16969)
        POST /absinthe-sign    -> forwards POST /absinthe-sign to LAN relay and returns raw sig bytes
  * Patched arm64e libFuxiAppleID.dylib v2 (compiled from temporary copy; src/ untouched):
    - Automatically falls back to 127.0.0.1:6969 (/absinthe-healthz, /absinthe-sign) whenever
      direct LAN connect fails (e.g. errno=1 EPERM inside sandboxed accountsd/appleaccountd/akd).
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

BUNDLE_ID = hal.BUNDLE_ID
TAG = 'r2-20261216-1149-camlive0040'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')

MOBILE_GESTALT_TBD = """--- !tapi-tbd
tbd-version:     4
targets:         [ arm64-ios, arm64e-ios ]
install-name:    '/usr/lib/libMobileGestalt.dylib'
exports:
  - targets:         [ arm64-ios, arm64e-ios ]
    symbols:         [ _MGCopyAnswer ]
...
"""

ANISETTED_V3_CODE = r'''
static bool k70_read_relay_endpoint(struct in_addr *ina_out, uint16_t *port_out,
                                    char *host_out, size_t host_cap) {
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
    if (ina_out) *ina_out = ina;
    if (port_out) *port_out = port;
    if (host_out && host_cap > 0) snprintf(host_out, host_cap, "%s", spec);
    return true;
}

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

static bool k70_sync_clock_from_relay_ms(int connect_ms) {
    struct in_addr ina;
    uint16_t port = 16969;
    char spec[64] = {0};
    if (!k70_read_relay_endpoint(&ina, &port, spec, sizeof(spec))) return false;
    int fd = connect_nonblock_ms(ina, port, connect_ms);
    if (fd < 0) return false;
    struct timeval tv = {1, 500000};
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
            pkt[0] = 0x1b;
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

static void k70_fast_clock_sync_nonblocking(void) {
    /* Never call blocking getaddrinfo() NTP inside handle_client()! */
    if (time(NULL) >= 1700000000LL) return;
    (void)k70_sync_clock_from_relay_ms(400);
}

static void *k70_clock_sync_thread(void *arg) {
    (void)arg;
    for (int attempt = 0; !g_stop && time(NULL) < 1700000000LL && attempt < 180; ++attempt) {
        if (k70_sync_clock_from_relay_ms(1200)) break;
        if (k70_sync_clock_from_ntp()) break;
        struct timespec ts = { 2, 0 };
        (void)nanosleep(&ts, NULL);
    }
    return NULL;
}

static void k70_send_http_bytes(int cfd, int status, const char *reason,
                                const char *ctype, const void *data, size_t len) {
    char hdr[256];
    int n = snprintf(hdr, sizeof(hdr),
                     "HTTP/1.1 %d %s\r\n"
                     "Content-Type: %s\r\n"
                     "Content-Length: %zu\r\n"
                     "Cache-Control: no-store\r\n"
                     "Connection: close\r\n\r\n",
                     status, reason, ctype, len);
    if (n > 0) send_all(cfd, hdr, (size_t)n);
    if (len > 0 && data) send_all(cfd, data, len);
}

static void k70_handle_absinthe_healthz(int cfd) {
    struct in_addr ina;
    uint16_t port = 16969;
    char host[64] = {0};
    if (!k70_read_relay_endpoint(&ina, &port, host, sizeof(host))) {
        os_log_error(g_log, "fuxi-anisetted: proxy /absinthe-healthz no relay config");
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"no_relay_config\"}");
        return;
    }
    int fd = connect_nonblock_ms(ina, port, 2500);
    if (fd < 0) fd = connect_nonblock_ms(ina, port, 2500);
    if (fd < 0) {
        os_log_error(g_log, "fuxi-anisetted: proxy /absinthe-healthz %{public}s:%u connect failed", host, (unsigned)port);
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"relay_unreachable\"}");
        return;
    }
    struct timeval tv = {3, 0};
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    char req[256];
    int rl = snprintf(req, sizeof(req),
                      "GET /healthz HTTP/1.1\r\nHost: %s:%u\r\nConnection: close\r\n\r\n",
                      host, (unsigned)port);
    std::string resp;
    if (rl > 0) {
        send_all(fd, req, (size_t)rl);
        char buf[1024];
        ssize_t n;
        while ((n = recv(fd, buf, sizeof(buf), 0)) > 0) {
            resp.append(buf, (size_t)n);
            if (resp.size() >= 8192u) break;
        }
    }
    close(fd);
    size_t sep = resp.find("\r\n\r\n");
    if (sep == std::string::npos ||
        (resp.rfind("HTTP/1.1 200", 0) != 0 && resp.rfind("HTTP/1.0 200", 0) != 0)) {
        os_log_error(g_log, "fuxi-anisetted: proxy /absinthe-healthz %{public}s:%u bad resp len=%zu",
                     host, (unsigned)port, resp.size());
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"relay_bad_response\"}");
        return;
    }
    std::string body = resp.substr(sep + 4u);
    if (time(NULL) < 1700000000LL) {
        size_t upos = body.find("\"unix_time\":");
        if (upos != std::string::npos) {
            long long sec = strtoll(body.c_str() + upos + 12, NULL, 10);
            char tag[96];
            snprintf(tag, sizeof(tag), "proxy-healthz-%s:%u", host, (unsigned)port);
            (void)k70_apply_unix_time(sec, tag);
        }
    }
    os_log_error(g_log, "fuxi-anisetted: proxy GET /absinthe-healthz -> %{public}s:%u 200 OK (%zu B)",
                 host, (unsigned)port, body.size());
    send_http_json(cfd, 200, "OK", body);
}

static void k70_handle_absinthe_sign(int cfd, const std::vector<uint8_t> &req_body) {
    struct in_addr ina;
    uint16_t port = 16969;
    char host[64] = {0};
    if (!k70_read_relay_endpoint(&ina, &port, host, sizeof(host))) {
        os_log_error(g_log, "fuxi-anisetted: proxy /absinthe-sign no relay config");
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"no_relay_config\"}");
        return;
    }
    struct timeval ctv = {15, 0};
    (void)setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &ctv, sizeof(ctv));

    int fd = connect_nonblock_ms(ina, port, 3000);
    if (fd < 0) fd = connect_nonblock_ms(ina, port, 3000);
    if (fd < 0) {
        os_log_error(g_log, "fuxi-anisetted: proxy /absinthe-sign %{public}s:%u connect failed", host, (unsigned)port);
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"relay_unreachable\"}");
        return;
    }
    struct timeval rtv = {15, 0};
    struct timeval stv = {5, 0};
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &rtv, sizeof(rtv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &stv, sizeof(stv));

    char hdr[256];
    int hl = snprintf(hdr, sizeof(hdr),
                      "POST /absinthe-sign HTTP/1.1\r\nHost: %s:%u\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n",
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
        os_log_error(g_log, "fuxi-anisetted: proxy POST /absinthe-sign (%zu B) -> %{public}s:%u bad resp len=%zu",
                     req_body.size(), host, (unsigned)port, resp.size());
        send_http_json(cfd, 502, "Bad Gateway", "{\"error\":\"relay_sign_failed\"}");
        return;
    }
    size_t sig_len = resp.size() - hdr_end;
    unsigned sig_type = (sig_len > 0u) ? (unsigned)resp[hdr_end] : 0u;
    os_log_error(g_log, "fuxi-anisetted: proxy POST /absinthe-sign (%zu B) -> %{public}s:%u 200 OK sig=%zu B type=0x%02x",
                 req_body.size(), host, (unsigned)port, sig_len, sig_type);
    k70_send_http_bytes(cfd, 200, "OK", "application/octet-stream",
                        sig_len ? (resp.data() + hdr_end) : NULL, sig_len);
}
'''

FUXI_APPLEID_PROXY_FUNCS = r'''static BOOL sK70UseAniAbsintheProxy = NO;

static BOOL fuxi_probe_healthz_endpoint(const char *host, uint16_t port, const char *path, int timeout_ms, int *errOut) {
    int err = 0;
    int fd = fuxi_connect_timeout(host, port, timeout_ms, &err);
    BOOL ok = NO;
    if (fd >= 0) {
        struct timeval tv = {3, 0};
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        char req[200];
        int rl = snprintf(req, sizeof(req),
                          "GET %s HTTP/1.1\r\nHost: %s:%u\r\nConnection: close\r\n\r\n",
                          path, host, (unsigned)port);
        if (send(fd, req, (size_t)rl, 0) > 0) {
            char buf[512] = {0};
            ssize_t n = recv(fd, buf, sizeof(buf) - 1, 0);
            if (n > 0 && (strstr(buf, "200 OK") != NULL || strstr(buf, "\"ok\"") != NULL)) {
                ok = YES;
            } else {
                err = (n < 0) ? errno : EPROTO;
            }
        } else {
            err = errno;
        }
        close(fd);
    }
    if (errOut) *errOut = err;
    return ok;
}

static BOOL fuxi_absinthe_relay_reachable(void) {
    static int64_t sLastCheckMs = 0;
    static BOOL sLastOk = NO;
    struct timespec ts;
    int64_t nowMs = (clock_gettime(CLOCK_MONOTONIC, &ts) == 0)
        ? ((int64_t)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL) : 0LL;
    int64_t ttlMs = sLastOk ? 30000LL : 2000LL;
    if (nowMs > 0 && sLastCheckMs > 0 && (nowMs - sLastCheckMs) < ttlMs) {
        return sLastOk;
    }
    char host[64] = {0};
    uint16_t port = 16969;
    fuxi_load_absinthe_relay(host, sizeof(host), &port);
    int err = 0;
    BOOL ok = NO;
    if (!sK70UseAniAbsintheProxy) {
        ok = fuxi_probe_healthz_endpoint(host, port, "/healthz", 2500, &err);
        if (ok) {
            os_log_error(gLog, "FuxiAppleID: absinthe relay /healthz %{public}s:%u OK", host, (unsigned)port);
        }
    }
    if (!ok) {
        int perr = 0;
        if (fuxi_probe_healthz_endpoint("127.0.0.1", 6969, "/absinthe-healthz", 3500, &perr)) {
            sK70UseAniAbsintheProxy = YES;
            ok = YES;
            os_log_error(gLog, "FuxiAppleID: absinthe relay via loopback 127.0.0.1:6969 /absinthe-healthz OK (direct %{public}s:%u errno=%d)",
                         host, (unsigned)port, err);
        } else {
            os_log_error(gLog, "FuxiAppleID: absinthe relay /healthz %{public}s:%u unreachable (direct errno=%d, loopback errno=%d)",
                         host, (unsigned)port, err, perr);
        }
    }
    sLastCheckMs = nowMs;
    sLastOk = ok;
    return ok;
}

static NSData *fuxi_relay_absinthe_sign_endpoint(const char *host, uint16_t port, NSData *payload, int *errOut) {
    int err = 0;
    int fd = fuxi_connect_timeout(host, port, 3000, &err);
    if (fd < 0 && err == ETIMEDOUT) {
        os_log_error(gLog, "FuxiAppleID: AAAbsintheSigner relay connect %{public}s:%u timed out, retrying once",
                     host, (unsigned)port);
        fd = fuxi_connect_timeout(host, port, 3000, &err);
    }
    if (fd < 0) {
        if (errOut) *errOut = err;
        return nil;
    }
    struct timeval tv = {15, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    char hdr[256];
    int hl = snprintf(hdr, sizeof(hdr),
                      "POST /absinthe-sign HTTP/1.1\r\nHost: %s:%u\r\nContent-Length: %lu\r\nConnection: close\r\n\r\n",
                      host, (unsigned)port, (unsigned long)payload.length);
    send(fd, hdr, (size_t)hl, 0);
    if (payload.length > 0) send(fd, payload.bytes, payload.length, 0);
    NSMutableData *resp = [NSMutableData data];
    char buf[2048];
    ssize_t n;
    while ((n = recv(fd, buf, sizeof(buf), 0)) > 0) {
        [resp appendBytes:buf length:(NSUInteger)n];
    }
    close(fd);
    NSData *sep = [@"\r\n\r\n" dataUsingEncoding:NSUTF8StringEncoding];
    NSRange r = [resp rangeOfData:sep options:0 range:NSMakeRange(0, resp.length)];
    if (r.location == NSNotFound) {
        os_log_error(gLog, "FuxiAppleID: AAAbsintheSigner relay %{public}s:%u malformed resp len=%lu",
                     host, (unsigned)port, (unsigned long)resp.length);
        if (errOut) *errOut = EPROTO;
        return nil;
    }
    NSString *hdrStr = [[NSString alloc] initWithBytes:resp.bytes length:r.location encoding:NSUTF8StringEncoding] ?: @"";
    if (![hdrStr hasPrefix:@"HTTP/1.1 200"] && ![hdrStr hasPrefix:@"HTTP/1.0 200"]) {
        NSRange eol = [hdrStr rangeOfString:@"\r\n"];
        NSString *statusLine = (eol.location != NSNotFound) ? [hdrStr substringToIndex:eol.location] : hdrStr;
        os_log_error(gLog, "FuxiAppleID: AAAbsintheSigner relay %{public}s:%u non-200 status=%{public}@", host, (unsigned)port, statusLine);
        if (errOut) *errOut = EIO;
        return nil;
    }
    NSData *sig = [resp subdataWithRange:NSMakeRange(NSMaxRange(r), resp.length - NSMaxRange(r))];
    if (errOut) *errOut = 0;
    return sig.length > 0 ? sig : nil;
}

static NSData *fuxi_relay_absinthe_sign(NSData *payload) {
    if (!payload) return nil;
    char host[64] = {0};
    uint16_t port = 16969;
    fuxi_load_absinthe_relay(host, sizeof(host), &port);
    int err = 0;
    if (!sK70UseAniAbsintheProxy) {
        NSData *sig = fuxi_relay_absinthe_sign_endpoint(host, port, payload, &err);
        if (sig) return sig;
        os_log_error(gLog, "FuxiAppleID: AAAbsintheSigner direct %{public}s:%u failed (errno=%d), falling back to 127.0.0.1:6969",
                     host, (unsigned)port, err);
    }
    int perr = 0;
    NSData *sig = fuxi_relay_absinthe_sign_endpoint("127.0.0.1", 6969, payload, &perr);
    if (sig) {
        sK70UseAniAbsintheProxy = YES;
        os_log_error(gLog, "FuxiAppleID: AAAbsintheSigner loopback 127.0.0.1:6969 signed %lu B -> sig=%lu B",
                     (unsigned long)payload.length, (unsigned long)sig.length);
        return sig;
    }
    os_log_error(gLog, "FuxiAppleID: AAAbsintheSigner loopback 127.0.0.1:6969 failed (errno=%d)", perr);
    return nil;
}'''

BWGRAPH_DIAG_V7_CODE = r'''
static IMP gK70OrigResolveCommon = NULL;
static IMP gK70OrigResolveFormats = NULL;
static volatile unsigned gK70ResolveComCalls = 0;
static volatile unsigned gK70ResolveComFails = 0;
static volatile unsigned gK70ResolveFmtCalls = 0;
static volatile unsigned gK70ResolveFmtFails = 0;
static volatile unsigned gK70CommitCalls = 0;
static volatile unsigned gK70CommitFails = 0;

static NSString *k70_safe_desc(id obj) {
    if (!obj) return @"nil";
    @try {
        NSString *s = [obj description];
        if (!s) return @"(null)";
        s = [s stringByReplacingOccurrencesOfString:@"\n" withString:@" "];
        if (s.length > 200) s = [[s substringToIndex:200] stringByAppendingString:@"..."];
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

static void k70_dump_bw_connection(const char *tag, unsigned idx, id conn) {
    @try {
        id outObj = [conn respondsToSelector:sel_registerName("output")]
            ? ((id (*)(id, SEL))objc_msgSend)(conn, sel_registerName("output")) : nil;
        id inObj = [conn respondsToSelector:sel_registerName("input")]
            ? ((id (*)(id, SEL))objc_msgSend)(conn, sel_registerName("input")) : nil;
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
        int outPt = (outObj && [outObj respondsToSelector:sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")])
            ? ((int (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")) : -1;
        int inPt = (inObj && [inObj respondsToSelector:sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")])
            ? ((int (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")) : -1;
        id outKeys = (outObj && [outObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")])
            ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
        id inKeys = (inObj && [inObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")])
            ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
        id outFmt = (outObj && [outObj respondsToSelector:sel_registerName("format")])
            ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("format")) : nil;
        id inFmt = (inObj && [inObj respondsToSelector:sel_registerName("format")])
            ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("format")) : nil;
        id outReq = (outObj && [outObj respondsToSelector:sel_registerName("formatRequirements")])
            ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("formatRequirements")) : nil;
        id inReq = (inObj && [inObj respondsToSelector:sel_registerName("formatRequirements")])
            ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("formatRequirements")) : nil;
        fuxi_cam_log("%s[%u] %s -> %s mt=%.4s outPT=%d inPT=%d outKeys=%s inKeys=%s",
                     tag, idx, k70_node_tag(srcNode).UTF8String, k70_node_tag(dstNode).UTF8String,
                     fcc, outPt, inPt,
                     k70_safe_desc(outKeys).UTF8String, k70_safe_desc(inKeys).UTF8String);
        fuxi_cam_log("  outFmt=%s | inFmt=%s",
                     k70_safe_desc(outFmt).UTF8String, k70_safe_desc(inFmt).UTF8String);
        fuxi_cam_log("  outReq=%s | inReq=%s",
                     k70_safe_desc(outReq).UTF8String, k70_safe_desc(inReq).UTF8String);
    } @catch (NSException *ex) {
        fuxi_cam_log("%s[%u] dump exc: %s", tag, idx, ex.reason.UTF8String ?: "?");
    }
}

static void k70_dump_bw_graph_edges(id graphObj, const char *why) {
    @try {
        NSMutableArray *conns = [NSMutableArray array];
        SEL enumSel = sel_registerName("_reverseDepthFirstEnumeratorWithVertexOrdering:");
        if ([graphObj respondsToSelector:enumSel]) {
            id nodes = ((id (*)(id, SEL, int))objc_msgSend)(graphObj, enumSel, 1);
            for (id node in nodes) {
                NSArray *outs = [node respondsToSelector:sel_registerName("outputs")]
                    ? ((id (*)(id, SEL))objc_msgSend)(node, sel_registerName("outputs")) : nil;
                for (id outObj in outs) {
                    id conn = [outObj respondsToSelector:sel_registerName("connection")]
                        ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("connection")) : nil;
                    if (conn) [conns addObject:conn];
                }
            }
        }
        if (conns.count == 0 && [graphObj respondsToSelector:sel_registerName("_connections")]) {
            NSArray *c2 = ((id (*)(id, SEL))objc_msgSend)(graphObj, sel_registerName("_connections"));
            if (c2) [conns addObjectsFromArray:c2];
        }
        unsigned total = (unsigned)conns.count;
        unsigned resolved = 0, dumped = 0;
        for (unsigned i = 0; i < total; ++i) {
            id conn = conns[i];
            id outObj = [conn respondsToSelector:sel_registerName("output")]
                ? ((id (*)(id, SEL))objc_msgSend)(conn, sel_registerName("output")) : nil;
            id inObj = [conn respondsToSelector:sel_registerName("input")]
                ? ((id (*)(id, SEL))objc_msgSend)(conn, sel_registerName("input")) : nil;
            id inFmt = (inObj && [inObj respondsToSelector:sel_registerName("format")])
                ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("format")) : nil;
            id outFmt = (outObj && [outObj respondsToSelector:sel_registerName("format")])
                ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("format")) : nil;
            if (inFmt) resolved++;
            NSArray *outKeys = (outObj && [outObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")])
                ? ((id (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
            NSArray *inKeys = (inObj && [inObj respondsToSelector:sel_registerName("specifiedAttachedMediaKeys")])
                ? ((id (*)(id, SEL))objc_msgSend)(inObj, sel_registerName("specifiedAttachedMediaKeys")) : nil;
            int outPt = (outObj && [outObj respondsToSelector:sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")])
                ? ((int (*)(id, SEL))objc_msgSend)(outObj, sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")) : -1;
            int inPt = (inObj && [inObj respondsToSelector:sel_registerName("_passthroughModeForUnspecifiedAttachedMedia")])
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
            if ((mismatch || !inFmt || !outFmt) && dumped < 10u) {
                k70_dump_bw_connection(mismatch ? "BWGraph-MISMATCH" : "BWGraph-UNRESOLVED", i, conn);
                dumped++;
            }
        }
        fuxi_cam_log("BWGraph dump(%s): totalEdges=%u resolvedInFmt=%u dumped=%u", why, total, resolved, dumped);
    } @catch (NSException *ex) {
        fuxi_cam_log("BWGraph dump(%s) exc: %s", why, ex.reason.UTF8String ?: "?");
    }
}

static BOOL k70_bw_resolve_common_buffer_format(id self, SEL _cmd) {
    __atomic_fetch_add(&gK70ResolveComCalls, 1u, __ATOMIC_RELAXED);
    BOOL ok = ((BOOL (*)(id, SEL))gK70OrigResolveCommon)(self, _cmd);
    if (!ok) {
        unsigned n = __atomic_fetch_add(&gK70ResolveComFails, 1u, __ATOMIC_RELAXED);
        if (n < 16u) {
            k70_dump_bw_connection("BWNodeConn-FAIL", n, self);
        }
    }
    return ok;
}

static BOOL k70_bw_graph_resolve_formats(id self, SEL _cmd, NSError * __autoreleasing *errOut) {
    __atomic_fetch_add(&gK70ResolveFmtCalls, 1u, __ATOMIC_RELAXED);
    unsigned comBefore = __atomic_load_n(&gK70ResolveComFails, __ATOMIC_RELAXED);
    BOOL ok = ((BOOL (*)(id, SEL, NSError * __autoreleasing *))gK70OrigResolveFormats)(self, _cmd, errOut);
    NSError *errVal = errOut ? *errOut : nil;
    if (!ok || errVal != nil) {
        unsigned n = __atomic_fetch_add(&gK70ResolveFmtFails, 1u, __ATOMIC_RELAXED);
        unsigned comAfter = __atomic_load_n(&gK70ResolveComFails, __ATOMIC_RELAXED);
        if (n < 10u) {
            fuxi_cam_log("BWGraph _resolveFormats FAIL#%u ok=%d err=%s comFails=%u->%u comCalls=%u",
                         n, (int)ok, k70_safe_desc(errVal).UTF8String, comBefore, comAfter,
                         __atomic_load_n(&gK70ResolveComCalls, __ATOMIC_RELAXED));
            k70_dump_bw_graph_edges(self, "_resolveFormats");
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
    fuxi_cam_log("BWGraph format-diag v7 hooks installed (conn=%d graph=%d)",
                 gK70OrigResolveCommon != NULL, gK70OrigResolveFormats != NULL);
}
'''


def patch_source_v7(src_text: str) -> str:
    out = cam5.patch_source_v5(src_text)
    speculative = (
        '            n += fuxi_hook_bool_property(classes[i], "redEyeReductionSupported", "setRedEyeReductionSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "redEyeReductionEnabled", "setRedEyeReductionEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCaptureSupported", "setCinematicAudioCaptureSupported:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioEnabled", "setCinematicAudioEnabled:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCapture", "setCinematicAudioCapture:");\n'
        '            n += fuxi_hook_bool_property(classes[i], "cinematicAudioCaptureEnabled", "setCinematicAudioCaptureEnabled:");'
    )
    assert out.count(speculative) == 1, 'speculative hooks block missing'
    out = out.replace(speculative, '            /* v7: speculative global redEyeReduction/cinematicAudio bool hooks removed */', 1)

    anchor = '    Class bwGraph = objc_getClass("BWGraph");'
    assert out.count(anchor) == 1, 'BWGraph anchor missing'
    out = out.replace(
        'static void fuxi_hook_m2m_and_graph_diag(void) {',
        BWGRAPH_DIAG_V7_CODE + '\nstatic void fuxi_hook_m2m_and_graph_diag(void) {',
        1,
    )
    out = out.replace(anchor, '    k70_install_bwgraph_format_diag();\n' + anchor, 1)

    # Also upgrade commitConfigurationWithID:error: wrapper to log hook status + unconditional failure dump!
    old_commit = '''                @try {
                    return origCommit(graphObj, commitSel, cfgID, errOut);
                } @catch (NSException *ex) {'''
    new_commit = '''                unsigned cc = __atomic_fetch_add(&gK70CommitCalls, 1u, __ATOMIC_RELAXED);
                if (cc == 0u || (cc % 50u) == 0u) {
                    fuxi_cam_log("BWGraph commitConfig v7 ACTIVE call#%u cfgID=%lld (connHook=%d fmtHook=%d)",
                                 cc, (long long)cfgID, gK70OrigResolveCommon != NULL, gK70OrigResolveFormats != NULL);
                }
                @try {
                    BOOL ok = origCommit(graphObj, commitSel, cfgID, errOut);
                    NSError *ev = errOut ? *errOut : nil;
                    if (!ok || ev != nil) {
                        unsigned fn = __atomic_fetch_add(&gK70CommitFails, 1u, __ATOMIC_RELAXED);
                        if (fn < 6u) {
                            fuxi_cam_log("BWGraph commitConfig:%lld FAIL#%u ok=%d err=%s (fmt=%u/%u com=%u/%u)",
                                         (long long)cfgID, fn, (int)ok, k70_safe_desc(ev).UTF8String,
                                         __atomic_load_n(&gK70ResolveFmtCalls, __ATOMIC_RELAXED),
                                         __atomic_load_n(&gK70ResolveFmtFails, __ATOMIC_RELAXED),
                                         __atomic_load_n(&gK70ResolveComCalls, __ATOMIC_RELAXED),
                                         __atomic_load_n(&gK70ResolveComFails, __ATOMIC_RELAXED));
                            if (__atomic_load_n(&gK70ResolveFmtFails, __ATOMIC_RELAXED) == 0u) {
                                k70_dump_bw_graph_edges(graphObj, "commitConfig");
                            }
                        }
                    }
                    return ok;
                } @catch (NSException *ex) {'''
    assert out.count(old_commit) == 1, 'commitConfigurationWithID wrapper anchor missing'
    out = out.replace(old_commit, new_commit, 1)
    return out


def build_anisetted_v3(d2_cache: Path, sdk: str) -> Path:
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
        ANISETTED_V3_CODE + '\n' + h_anchor + '\n    k70_fast_clock_sync_nonblocking();',
        1,
    )

    route_anchor = '        if (strcmp(path, "/health") == 0) {\n            send_http_json(cfd, 200, "OK", g_state.build_health_json());\n            close(cfd);\n            return;\n        }'
    assert text.count(route_anchor) == 1, 'health route anchor missing'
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

    out_dir = d2_cache / 'redwood-anisette-v3'
    out_dir.mkdir(parents=True, exist_ok=True)
    out_bin = out_dir / 'fuxi-anisetted'
    with tempfile.TemporaryDirectory() as td:
        mm = Path(td) / 'fuxi-anisetted-v3.mm'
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
        assert need in blob, f'missing marker in fuxi-anisetted v3: {need}'
    print(f'BUILT fuxi-anisetted v3 ({len(blob)} B, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)
    return out_bin


def build_appleid_v2(aid_dir: Path, ani_bin: Path, sdk: str) -> dict:
    if aid_dir.exists():
        shutil.rmtree(aid_dir)
    aid_dir.mkdir(parents=True)

    src_text = (ROOT / 'src/UniXNU-fuxi/package/FuxiAppleID.mm').read_text()
    start_marker = 'static BOOL fuxi_absinthe_relay_reachable(void) {'
    end_marker = '\nstatic void fuxi_aa_signer_sig_for_data('
    i0 = src_text.find(start_marker)
    i1 = src_text.find(end_marker)
    assert i0 >= 0 and i1 > i0, 'FuxiAppleID.mm Absinthe relay block markers missing'
    patched = src_text[:i0] + FUXI_APPLEID_PROXY_FUNCS + '\n' + src_text[i1:]

    tbd = aid_dir / 'libMobileGestalt.tbd'
    tbd.write_text(MOBILE_GESTALT_TBD)
    lib_dir = aid_dir / 'lib'
    lib_dir.mkdir(parents=True)
    dylib = lib_dir / 'libFuxiAppleID.dylib'

    with tempfile.TemporaryDirectory() as td:
        mm = Path(td) / 'FuxiAppleID_v2.mm'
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
    for need in (b'/absinthe-healthz', b'127.0.0.1', b'AAAbsintheSigner loopback 127.0.0.1:6969'):
        assert need in blob, f'missing marker in libFuxiAppleID.dylib v2: {need}'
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
    print(f'BUILT libFuxiAppleID.dylib v2 ({len(blob)} B, cdhash={lib_cdhash}) + fuxi-anisetted v3 (cdhash={ani_cdhash})', flush=True)
    return {'lib_cdhash': lib_cdhash, 'ani_cdhash': ani_cdhash}


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()

    # 1. Build ISP.mediacapture v7 on /Volumes/data2
    cam_dir = d2_cache / 'camhal-0040'
    if cam_dir.exists():
        shutil.rmtree(cam_dir)
    mc_dir = cam_dir / 'MediaCapture'
    mc_dir.mkdir(parents=True)
    src_in = ROOT / 'src/UniXNU-fuxi/camera/FuxiIspCapture.m'
    patched = patch_source_v7(src_in.read_text())
    dylib = mc_dir / 'ISP.mediacapture'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'K70IspCaptureV7.m'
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
                 b'BWGraph format-diag v7 hooks installed', b'BWGraph commitConfig v7 ACTIVE',
                 b'BWGraph-MISMATCH', b'BWGraph-UNRESOLVED', b'BWNodeConn-FAIL'):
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
        'audio_remix_bnns_guard': True, 'bwgraph_format_diag_v7': True,
        'cdhash': cam_cdhash, 'sha256': hashlib.sha256(blob).hexdigest(), 'size': len(blob),
        'directories': {'camera/MediaCapture': 'MediaCapture'},
    }, indent=2) + '\n')
    print(f'BUILT ISP.mediacapture v7 ({len(blob)} B, cdhash={cam_cdhash}, sha256={hashlib.sha256(blob).hexdigest()[:12]})', flush=True)

    # 2. Build fuxi-anisetted v3 + libFuxiAppleID.dylib v2 + absinthe-relay.txt
    ani_bin = build_anisetted_v3(d2_cache, sdk)
    aid_dir = d2_cache / 'appleid-0040'
    aid_hashes = build_appleid_v2(aid_dir, ani_bin, sdk)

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
        ('ISP.mediacapture v7', cam_cdhash),
        ('libFuxiAppleID.dylib v2', aid_hashes['lib_cdhash']),
        ('fuxi-anisetted v3', aid_hashes['ani_cdhash']),
    ):
        assert h in hashes, f'{label} CDHash {h} missing from trustcache!'
    addon_path = A / f'k70-{TAG}.gpuaddon'
    cam4.verify_ngpuadd2_member(addon_path, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(addon_path, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v7 ACTIVE')
    cam4.verify_ngpuadd2_member(addon_path, 'wifi-bin/fuxi-anisetted', b'proxy POST /absinthe-sign')
    cam4.verify_ngpuadd2_member(addon_path, 'bluetooth-lib/libFuxiAppleID.dylib', b'AAAbsintheSigner loopback 127.0.0.1:6969')
    print('DONE unified addon', TAG, 'bytes=', rep['gpu_addon_bytes'],
          'addon_sha=', rep['gpu_addon_sha256'],
          'trust_sha=', rep['owner_trust_sha256'],
          'cdhashes=', len(rep['cdhashes']), flush=True)


if __name__ == '__main__':
    main()
