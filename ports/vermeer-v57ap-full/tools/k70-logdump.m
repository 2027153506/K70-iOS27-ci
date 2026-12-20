// SPDX-License-Identifier: MIT
// K70 iOS 27 targeted diagnostic log dump + read-only .ips crash-stack / connectivity / service inspector.
//
// Read-only audit by default. See K70Narrow.h for the two explicitly gated mode corrections.
// Only runs on usb_debug (vermeer_usb=1) diagnostic builds.
#import <Foundation/Foundation.h>
#include <arpa/inet.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <netdb.h>
#include <notify.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <time.h>
#include <unistd.h>

typedef struct fx_stream_entry {
    uint32_t type;
    int32_t pid;
    uint64_t proc_id;
    uint64_t word16;
    uint64_t word24;
    uint64_t word32;
    uint64_t word40;
    uint64_t word48;
    uint64_t word56;
    uint8_t rest[];
} fx_stream_entry;
typedef bool (^fx_stream_block)(fx_stream_entry *entry, int error);

static const char *const kDefaultProcesses[] = {
    "unixnu-wpa_supplicant", "wifid", "audiomxd", "VirtualAudio", "mediaserverd",
    "hapticd", "mediaplaybackd", "AudioConverterService", "voicememod",
    "cameracaptured", "Camera", "Files", "Weather", "backboardd",
    "Journal", "Podcasts", "MobileStore", "Freeform", "Translate",
    "Setup", "budd", "mobileactivationd", "purplebuddy",
    "akd", "Preferences", "accountsd", "appleaccountd",
    "amsaccountsd", "adid", "absd", "fuxi-anisetted", "fairplayd.H2",
    // P1 (Photos), P4 (IPA install), P5 (App Store), D1 (network/time) targeted processes
    "Photos", "MobileSlideShow", "photolibraryd", "assetsd", "PhotosFileProvider",
    "ReportCrash", "osanalyticshelper", "tccd", "SpringBoard",
    "AppStore", "appstored", "installd", "lockdownd", "mobile_installation_proxy",
    "captiveagent", "timed", "mscamerad-xpc",
};
static char gProcesses[64][48];
static unsigned gProcessCount;

static void loadProcesses(void)
{
    FILE *f = fopen("/private/var/ngpu/etc/logdump/processes.txt", "r");
    char line[64];
    while (f && fgets(line, sizeof line, f) && gProcessCount < 64) {
        line[strcspn(line, "\r\n#")] = 0;
        if (line[0]) strlcpy(gProcesses[gProcessCount++], line, sizeof gProcesses[0]);
    }
    if (f) fclose(f);
    if (gProcessCount) return;
    for (unsigned i = 0; i < sizeof kDefaultProcesses / sizeof kDefaultProcesses[0] && i < 64; ++i)
        strlcpy(gProcesses[gProcessCount++], kDefaultProcesses[i], sizeof gProcesses[0]);
}

static bool plausible(uint64_t p)
{
    return p >= 0x100000000ULL && p < 0x1000000000ULL;
}

static const char *imagePath(const fx_stream_entry *e, size_t *messageOffset)
{
    static const size_t at[] = {28, 20, 40, 32};
    for (unsigned k = 0; k < 4; ++k) {
        uint64_t p;
        memcpy(&p, (const uint8_t *)e + at[k], 8);
        if (plausible(p) && *(const char *)(uintptr_t)p == '/') {*messageOffset = at[k] + 24; return (const char *)(uintptr_t)p;}
    }
    return NULL;
}

static bool wanted(const char *path)
{
    const char *name = strrchr(path, '/');
    name = name ? name + 1 : path;
    for (unsigned i = 0; i < gProcessCount; ++i) {
        if (!strcmp(name, gProcesses[i])) return true;
        if (strchr(gProcesses[i], '/') && strstr(path, gProcesses[i])) return true;
    }
    return false;
}

static bool isHighPriorityProc(const char *name)
{
    return !strcmp(name, "Photos") || !strcmp(name, "MobileSlideShow") ||
           !strcmp(name, "photolibraryd") || !strcmp(name, "assetsd") ||
           !strcmp(name, "ReportCrash") || !strcmp(name, "osanalyticshelper") ||
           !strcmp(name, "tccd") || !strcmp(name, "installd") || !strcmp(name, "lockdownd") ||
           !strcmp(name, "AppStore") || !strcmp(name, "appstored");
}

static bool noisy(const char *text)
{
    static const char *const skip[] = {
        "MediaSafetyNet", "runningboardd", "Decoded RBSProcessHandle",
        "Received state update", "Update skipped", "Hit the server",
        "CFPrefsManagedSource", "Update delivered for", "Country code",
        "country code", "Ping timer fired", "IOPowerSources",
        "com.apple.iokit.powerdxpc", "Monitoring process with pid",
        "Updating configuration of monitor", "Successfully synced configuration",
        "VirtualAudio_PlugIn.mm:5943", "VirtualAudio_PlugIn.mm:6300", "VirtualAudio_PlugIn.mm:6303",
        "Checking whether the alternate", "Alternate device specification",
        "Creating alternate vad specification",
        "HALS_IOStreamDSP.cpp:756", "HALS_IOStreamDSP.cpp:642",
        "BindingEvaluator::CreateWithBundleInfo", "Truncating a list of bindings",
        "Successfully built alternate concrete route", "Alt VAD type", "Attempt ActivateFor",
        "Using cached colistening", "Applying PolicyMute",
        "nw_", "CFPrefs", "CloudKit", "APSConnection", "CKErrorDomain",
        "Transaction created", "Transaction released", "rtaid::Manager",
        "MXAccessor.mm", "AudioSessionServerImpCommon.mm", "CMSMDebugUtility",
        "Evaluating dispatch of UIEvent", "Sending UIEvent", "CADisplayLink",
        "Reloading input views", "FigPlayMonitor", "MX_SystemStatus",
        "MX_RunningBoardServices", "DetectorNode.cpp", "Detector.cpp",
        "SpatializationManager", "SessionCore_NotificationHandlers",
        "AVAudioSessionCallbackDispatcher", "SessionMap.mm",
        "AVAudioSessionCachingUtils", "Recording audio file exists",
        "AudioSessionClock", "audioSessionClock_GetAnchorTime",
        "Sampling value:", "Flush manager", "personaAttributesForPersonaType",
        "Current reporterIDs", "Destroying reporter", "Stopping reporter",
        "Sending message. { reporterID=",
    };
    for (unsigned i = 0; i < sizeof skip / sizeof skip[0]; ++i) if (strstr(text, skip[i])) return true;
    return false;
}

static bool urgent(const char *text)
{
    static const char *const words[] = {
        "rror", "ail", "fault", "ault", "denied", "Denied", "nvalid", "nable to", "annot",
        "imeout", "imed out", "rejected", "not allowed", "unsupported", "nsupported",
        "EXCEPTION", "Exception", "Terminating", "unrecognized", "ASSERTION", "PRECONDITION", "CAException", "ExceptionBarrier",
        "NSInternalInconsistency", "NSInvalidArgument", "SIGABRT", "Abort", "abort", "Fatal", "fatal", "Crash", "crash", "EXC_",
        "Could not", "Unknown product", "Initial route", "SubPort", "ssrc",
        "sheng:", "wpa", "control", "ShengAudio:", "19.2MHz", "AHSFirmwareReadyNotifier",
        "AQMEIO", "AudioQueue", "-66681", "StartIO", "StartInput",
        "DigitalMic", "PlayAndRecord", "ClientEntry.mm:921", "SynthOutput.mm:725",
        "fuxi-camera-hal", "ISPCapture", "ISP.mediacapture", "BWFigCapture", "FigCapture",
        "[fuxi-metal-refuse]", "native-metal:", "protection", "Metal", "MTL", "HDR", "ImageIO",
        "Photos", "PhotoLibrary", "PHPhoto", "PLPhoto", "SpringBoard", "backboardd", "assetsd", "photolibraryd", "tccd",
        "lockdown", "installd", "MobileInstallation", "AppStore", "appstored",
        "Activation", "activation", "Buddy", "buddy", "Setup", "Passcode", "passcode", "Biometric", "Pearl", "Keybag",
        "FuxiAppleID", "AARequest", "AAResponse", "AAAbsintheSigner", "AKURLSessHdrs", "AKSessionHeaders",
        "AKAnisette", "AIASSession", "WireReq", "fuxi-anisetted", "anisette", "AuthKit", "AppleAccount", "GrandSlam",
        "AKAuthentication", "authkit", "fairplay",
        "PencilKit", "InstalledApps", "SettingsHost", "AppSystemSettings",
        "AMSBag", "AMSError", "Journaling", "Moments", "Freeform", "Podcasts", "MobileStore", "Translate",
    };
    for (unsigned i = 0; i < sizeof words / sizeof words[0]; ++i) if (strstr(text, words[i])) return true;
    return false;
}

static double now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + t.tv_nsec / 1e9;
}

static void printCrashIpsFile(NSString *fullPath, NSString *baseName)
{
    @autoreleasepool {
        NSError *err = nil;
        NSData *raw = [NSData dataWithContentsOfFile:fullPath options:0 error:&err];
        if (!raw || raw.length < 20) {
            printf("FXCRASH_ERR file=%s len=%lu err=%s\n",
                   baseName.UTF8String, (unsigned long)raw.length, err.localizedDescription.UTF8String ?: "none");
            return;
        }
        const uint8_t *bytes = (const uint8_t *)raw.bytes;
        const uint8_t *nl = (const uint8_t *)memchr(bytes, '\n', raw.length);
        NSData *bodyData = nl ? [NSData dataWithBytesNoCopy:(void *)(nl + 1)
                                                     length:raw.length - (size_t)(nl + 1 - bytes)
                                               freeWhenDone:NO]
                              : raw;
        id obj = [NSJSONSerialization JSONObjectWithData:bodyData options:0 error:&err];
        if (![obj isKindOfClass:[NSDictionary class]]) {
            printf("FXCRASH_ERR invalid_json=1\n");
            return;
        }
        NSDictionary *d = (NSDictionary *)obj;
        NSString *proc = [d[@"procName"] isKindOfClass:[NSString class]] ? d[@"procName"] : @"?";
        NSNumber *pid = [d[@"pid"] isKindOfClass:[NSNumber class]] ? d[@"pid"] : @(-1);
        NSString *cap = [d[@"captureTime"] isKindOfClass:[NSString class]] ? d[@"captureTime"] : @"?";
        NSDictionary *exc = [d[@"exception"] isKindOfClass:[NSDictionary class]] ? d[@"exception"] : @{};
        NSDictionary *term = [d[@"termination"] isKindOfClass:[NSDictionary class]] ? d[@"termination"] : @{};
        NSNumber *fth = [d[@"faultingThread"] isKindOfClass:[NSNumber class]] ? d[@"faultingThread"] : @(-1);

        printf("FXCRASH_HDR file=%s proc=%s pid=%d cap=%s exc=%s/%s/%s fth=%d\n",
               baseName.UTF8String, proc.UTF8String, pid.intValue, cap.UTF8String,
               [[exc[@"type"] description] UTF8String] ?: "-",
               [[exc[@"signal"] description] UTF8String] ?: "-",
               [[exc[@"subtype"] description] UTF8String] ?: "-",
               fth.intValue);
        // Keep diagnostic fields only. No free-form reason or ASI payload,
        // which could contain paths, personal library names or account details.
        if(term.count)printf("FXCRASH_TERM ns=%.30s code=%d\n",
            [[term[@"namespace"] description] UTF8String] ?: "-",[term[@"code"] intValue]);
        NSDictionary *sc=[d[@"sharedCache"] isKindOfClass:NSDictionary.class]?d[@"sharedCache"]:@{};
        NSDictionary *os=[d[@"osVersion"] isKindOfClass:NSDictionary.class]?d[@"osVersion"]:@{};
        NSString *uuid=[sc[@"uuid"] isKindOfClass:NSString.class]?sc[@"uuid"]:@"";
        NSUUID *key=[[NSUUID alloc] initWithUUIDString:uuid];
        if([proc isEqualToString:@"Photos"] || [proc isEqualToString:@"backboardd"]) {
            printf("FXCRASH_CACHE proc=%s pid=%d build24A446=%d uuid=%s base=%llx length=%llu asi=%d exception_frames=%u\n",
                proc.UTF8String,pid.intValue,[os[@"build"] isEqual:@"24A446"],key.UUIDString.UTF8String ?: "-",
                [sc[@"base"] unsignedLongLongValue],[sc[@"size"] unsignedLongLongValue],d[@"asi"]!=nil,
                [d[@"lastExceptionBacktrace"] isKindOfClass:NSArray.class]?(unsigned)[d[@"lastExceptionBacktrace"] count]:0);
        }
        NSArray *images = [d[@"usedImages"] isKindOfClass:[NSArray class]] ? d[@"usedImages"] : @[];
        NSString *(^formatFrame)(NSDictionary *) = ^NSString *(NSDictionary *fr) {
            NSInteger idx = [fr[@"imageIndex"] isKindOfClass:[NSNumber class]] ? [fr[@"imageIndex"] integerValue] : -1;
            NSString *iname = @"?";
            if (idx >= 0 && (NSUInteger)idx < images.count && [images[(NSUInteger)idx] isKindOfClass:[NSDictionary class]]) {
                NSDictionary *im = images[(NSUInteger)idx];
                if ([im[@"name"] isKindOfClass:[NSString class]]) iname = im[@"name"];
                if ([im[@"uuid"] isKindOfClass:[NSString class]] && [im[@"uuid"] length]==36)
                    printf("FXCRASH_IMAGE idx=%ld uuid=%.36s base=%llx\n",(long)idx,[im[@"uuid"] UTF8String],[im[@"base"] unsignedLongLongValue]);
                if ([iname isEqualToString:@"?"] && [im[@"path"] isKindOfClass:[NSString class]]) iname = [im[@"path"] lastPathComponent];
            }
            unsigned long long off = [fr[@"imageOffset"] isKindOfClass:[NSNumber class]] ? [fr[@"imageOffset"] unsignedLongLongValue] : 0;
            NSString *sym = [fr[@"symbol"] isKindOfClass:[NSString class]] ? fr[@"symbol"] : nil;
            NSNumber *sloc = [fr[@"symbolLocation"] isKindOfClass:[NSNumber class]] ? fr[@"symbolLocation"] : nil;
            if (sym) {
                return [NSString stringWithFormat:@"%@+0x%llx(%@+%@)", iname, off, sym, sloc ?: @0];
            }
            return [NSString stringWithFormat:@"%@+0x%llx", iname, off];
        };

        if ([d[@"lastExceptionBacktrace"] isKindOfClass:[NSArray class]]) {
            NSArray *bt = d[@"lastExceptionBacktrace"];
            NSUInteger lim = MIN((NSUInteger)16, bt.count);
            for (NSUInteger i = 0; i < lim; ++i) {
                if ([bt[i] isKindOfClass:[NSDictionary class]]) {
                    printf("FXCRASH_EXC_BT[%lu] %s\n", (unsigned long)i, formatFrame(bt[i]).UTF8String);
                }
            }
        }
        NSArray *threads = [d[@"threads"] isKindOfClass:[NSArray class]] ? d[@"threads"] : @[];
        if (fth.integerValue >= 0 && (NSUInteger)fth.integerValue < threads.count) {
            NSDictionary *th = threads[(NSUInteger)fth.integerValue];
            NSArray *frames = [th[@"frames"] isKindOfClass:[NSArray class]] ? th[@"frames"] : @[];
            NSString *q = [th[@"queue"] isKindOfClass:[NSString class]] ? th[@"queue"] : @"-";
            printf("FXCRASH_TH file=%s th=%d queue=%s nframes=%lu\n",
                   baseName.UTF8String, fth.intValue, q.UTF8String, (unsigned long)frames.count);
            NSUInteger lim = MIN((NSUInteger)([proc isEqualToString:@"Photos"]?56:22), frames.count);
            for (NSUInteger i = 0; i < lim; ++i) {
                if ([frames[i] isKindOfClass:[NSDictionary class]]) {
                    printf("FXCRASH_FR[%lu] %s\n", (unsigned long)i, formatFrame(frames[i]).UTF8String);
                }
            }
        }
    }
}

static void scanCrashDirs(NSMutableSet<NSString *> *seenFiles, bool listAllSummary)
{
    @autoreleasepool {
        NSArray<NSString *> *dirs = @[
            @"/var/mobile/Library/Logs/CrashReporter",
            @"/Library/Logs/CrashReporter",
            @"/var/mobile/Library/Logs/CrashReporter/Retired",
        ];
        NSArray<NSString *> *prefixes = @[
            @"backboardd-", @"SpringBoard-", @"Photos", @"MobileSlideShow", @"assetsd", @"photolibraryd",
            @"AppStore", @"appstored", @"akd", @"installd", @"lockdownd", @"gamed",
        ];
        NSFileManager *fm = [NSFileManager defaultManager];
        for (NSString *dir in dirs) {
            NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:dir error:nil];
            if (!items) continue;
            NSMutableArray<NSDictionary *> *matched = [NSMutableArray array];
            NSUInteger ipsCount = 0;
    
            for (NSString *name in items) {
                if (![name hasSuffix:@".ips"] && ![name hasSuffix:@".ips.synced"]) continue;
                ++ipsCount;
                NSString *full = [dir stringByAppendingPathComponent:name];
                NSDictionary *attrs = [fm attributesOfItemAtPath:full error:nil];
                NSDate *mtime = attrs[NSFileModificationDate] ?: [NSDate distantPast];
                BOOL want = NO;
                for (NSString *p in prefixes) {
                    if ([name hasPrefix:p]) { want = YES; break; }
                }
                if (want && ![seenFiles containsObject:full]) {
                    [matched addObject:@{@"path": full, @"name": name, @"mtime": mtime}];
                }
            }
            if (listAllSummary) {
                printf("FXCRASH_DIR dir=%s ips_total=%lu\n",dir.UTF8String,(unsigned long)ipsCount);
            }
            [matched sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) {
                return [b[@"mtime"] compare:a[@"mtime"]];
            }];
            // Always prioritize Photos/assetsd/photolibraryd (up to 3) + up to 2 other matched crashes
            NSUInteger printedPhoto = 0, printedOther = 0, printedUi = 0;
            for (NSDictionary *m in matched) {
                NSString *full = m[@"path"];
                NSString *nm = m[@"name"];
                [seenFiles addObject:full];
                BOOL isPhoto = [nm hasPrefix:@"Photos"] || [nm hasPrefix:@"MobileSlideShow"] ||
                               [nm hasPrefix:@"assetsd"] || [nm hasPrefix:@"photolibraryd"];
                if (([nm hasPrefix:@"backboardd-"] || [nm hasPrefix:@"SpringBoard-"]) && printedUi < 4) {
                    printCrashIpsFile(full, nm);
                    ++printedUi;
                } else if (isPhoto && printedPhoto < 3) {
                    printCrashIpsFile(full, nm);
                    ++printedPhoto;
                } else if (!isPhoto && printedOther < 2) {
                    printCrashIpsFile(full, nm);
                    ++printedOther;
                }
            }
        }
    }
}

static bool en0HasIPv4(void)
{
    struct ifaddrs *ifa = NULL;
    if (getifaddrs(&ifa) != 0 || !ifa) return false;
    bool ok = false;
    for (struct ifaddrs *p = ifa; p; p = p->ifa_next) {
        if (!p->ifa_name || strcmp(p->ifa_name, "en0") != 0) continue;
        if (!p->ifa_addr || p->ifa_addr->sa_family != AF_INET) continue;
        uint32_t ip = ntohl(((struct sockaddr_in *)p->ifa_addr)->sin_addr.s_addr);
        uint8_t a = (ip >> 24) & 0xff, b = (ip >> 16) & 0xff;
        if (a != 0 && a != 127 && !(a == 169 && b == 254)) {
            ok = true;
            break;
        }
    }
    freeifaddrs(ifa);
    return ok;
}

static int lockHint(void) {
    int token=-1;
    uint64_t state=~0ULL;
    if(notify_register_check("com.apple.springboard.lockstate",&token)!=NOTIFY_STATUS_OK)return -1;
    int rc=notify_get_state(token,&state);
    notify_cancel(token);
    return rc==NOTIFY_STATUS_OK && state<=1 ? (int)state:-1;
}
// UDP connect only selects a route. Do not send a datagram or log network identifiers.
static int routeSelected(void) {
    int fd=socket(AF_INET,SOCK_DGRAM,0);
    if(fd<0)return -1;
    struct sockaddr_in a={0};
    a.sin_len=sizeof a;a.sin_family=AF_INET;a.sin_port=htons(443);
    a.sin_addr.s_addr=htonl(0xc0000201U);
    int rc=connect(fd,(struct sockaddr *)&a,sizeof a)==0?0:errno;
    close(fd);return rc;
}
static unsigned lastGoodLookup;
#ifdef K70_R2_SERVICES
#include "K70ResolverCheck.h"
#endif
static void probeNetworkOnce(unsigned attempt)
{
    // Start all three requests together. A slow resolver must not serialize them.
    @autoreleasepool {
        const double t0=now();
        printf("FXNET_PHASE attempt=%u en0_ipv4=%d mono_ms=%llu utc=%ld\n",
               attempt,en0HasIPv4(),(unsigned long long)(t0*1000),(long)time(NULL));
        int route=routeSelected();
        printf("FXPATH attempt=%u selected_rc=%d lock_hint=%d\n",attempt,route,lockHint());
#ifdef K70_R2_SERVICES
        if(attempt==1)k70ResolverCheck();
#endif
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{
            struct addrinfo hints={0},*addresses=NULL;
            hints.ai_socktype=SOCK_STREAM;
            int e=getaddrinfo("captive.apple.com","443",&hints,&addresses);
            printf("FXDNS attempt=%u rc=%d resolved=%u ms=%u\n",attempt,e,!e && addresses!=NULL,(unsigned)((now()-t0)*1000));
            if(addresses)freeaddrinfo(addresses);
        });
        NSURLSessionConfiguration *cfg=[NSURLSessionConfiguration ephemeralSessionConfiguration];
        cfg.timeoutIntervalForRequest=7;
        cfg.timeoutIntervalForResource=9;
        cfg.URLCache=nil;
        cfg.HTTPCookieStorage=nil;
        cfg.URLCredentialStorage=nil;
        NSURLSession *session=[NSURLSession sessionWithConfiguration:cfg];
        for (NSArray<NSString *> *item in @[
            @[@"FXNET_HTTP",@"http://captive.apple.com/hotspot-detect.html"],
            @[@"FXNET_HTTPS",@"https://captive.apple.com/hotspot-detect.html"],
            @[@"FXNET_STORE",@"https://itunes.apple.com/us/lookup?id=284910350"]
        ]) {
            NSURL *url=[NSURL URLWithString:item[1]];
            [[session dataTaskWithURL:url completionHandler:^(NSData *data,NSURLResponse *resp,NSError *err){
                NSInteger sc=[resp isKindOfClass:[NSHTTPURLResponse class]]?[(NSHTTPURLResponse *)resp statusCode]:0;
                bool same=[resp.URL.host isEqual:url.host] && [resp.URL.scheme isEqual:url.scheme];
                bool valid=false;
                if (same && !err && sc==200 && data.length) {
                    if ([item[0] isEqualToString:@"FXNET_STORE"]) {
                        id obj=[NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
                        valid=[obj isKindOfClass:[NSDictionary class]] && [obj[@"results"] isKindOfClass:[NSArray class]] && [obj[@"results"] count]>0;
                    } else {
                        NSString *body=[[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
                        valid=[body containsString:@"<BODY>Success</BODY>"] || [body containsString:@"<body>Success</body>"];
                    }
                }
                if(valid && [item[0] isEqualToString:@"FXNET_STORE"])
                    __atomic_store_n(&lastGoodLookup,attempt,__ATOMIC_RELEASE);
                printf("%s status=%ld bytes=%lu err=%s:%ld attempt=%u same=%d body_ok=%d ms=%u utc=%ld\n",
                       item[0].UTF8String,(long)sc,(unsigned long)data.length,err?err.domain.UTF8String:"none",
                       (long)err.code,attempt,same,valid,(unsigned)((now()-t0)*1000),(long)time(NULL));
            }] resume];
        }
        [session finishTasksAndInvalidate];
    }
}

static void probeSystemStateOnce(void)
{
    @autoreleasepool {
        printf("FXCLOCK monotonic_ms=%llu lock_hint=%d route_check=%d\n",
            (unsigned long long)(now()*1000),lockHint(),routeSelected());
        // 1. Clock & timezone
        printf("FXSYS_TIME utc=%ld tz=%s\n", (long)time(NULL), NSTimeZone.systemTimeZone.name.UTF8String ?: "-");

        // 2. Key daemon PIDs (read-only sysctl)
        int mib[4] = {CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0};
        size_t sz = 0;
        if (sysctl(mib, 4, NULL, &sz, NULL, 0) == 0 && sz > 0) {
            struct kinfo_proc *kp = (struct kinfo_proc *)malloc(sz);
            if (kp && sysctl(mib, 4, kp, &sz, NULL, 0) == 0) {
                size_t cnt = sz / sizeof(struct kinfo_proc);
                static const char *const watch[] = {
                    "SpringBoard", "backboardd", "assetsd", "photolibraryd", "Photos", "ReportCrash", "osanalyticshelper",
                    "lockdownd", "installd", "mobile_installation_proxy",
                    "appstored", "AppStore", "akd", "amsaccountsd", "accountsd",
                    "securityd", "mobileactivationd", "fairplayd.H2", "timed", "mDNSResponder",
                };
                NSMutableArray<NSString *> *found = [NSMutableArray array];
                for (unsigned w = 0; w < sizeof(watch) / sizeof(watch[0]); ++w) {
                    int pid = -1;
                    for (size_t i = 0; i < cnt; ++i) {
                        if (strncmp(kp[i].kp_proc.p_comm, watch[w], MAXCOMLEN) == 0) {
                            pid = kp[i].kp_proc.p_pid;
                            break;
                        }
                    }
                    [found addObject:[NSString stringWithFormat:@"%s=%d", watch[w], pid]];
                }
                printf("FXSYS_PROCS %s\n", [[found componentsJoinedByString:@" "] UTF8String]);
            }
            free(kp);
        }

        // 3. Read-only stat checks (no directory content listing of user data)
        static const char *const paths[] = {
            "/var/mobile",
            "/var/mobile/tmp",
            "/var/mobile/Library",
            "/var/mobile/Library/Caches",
            "/var/mobile/Library/Preferences",
            "/var/mobile/Media",
            "/var/mobile/Media/PhotoData",
            "/var/mobile/Media/PhotoData/Photos.sqlite",
            "/var/mobile/Library/Logs/CrashReporter",
            "/var/tmp",
            "/tmp",
            "/var/db/lockdown",
            "/var/mobile/Library/Caches/com.apple.akd",
        };
        for (unsigned i = 0; i < sizeof(paths) / sizeof(paths[0]); ++i) {
            struct stat st;
            if (stat(paths[i], &st) == 0) {
                printf("FXSYS_STAT path=%s ok=1 mode=%04o uid=%u gid=%u sz=%lld\n",
                       paths[i], (unsigned)(st.st_mode & 07777), st.st_uid, st.st_gid, (long long)st.st_size);
            } else {
                printf("FXSYS_STAT path=%s ok=0 errno=%d\n", paths[i], errno);
            }
        }
    }
}

static int findProcPid(const char *comm)
{
    int mib[4] = {CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0};
    size_t sz = 0;
    if (sysctl(mib, 4, NULL, &sz, NULL, 0) != 0 || !sz) return -1;
    struct kinfo_proc *kp = (struct kinfo_proc *)malloc(sz);
    int found = -1;
    if (kp && sysctl(mib, 4, kp, &sz, NULL, 0) == 0) {
        size_t cnt = sz / sizeof(struct kinfo_proc);
        for (size_t i = 0; i < cnt; ++i) {
            if (strncmp(kp[i].kp_proc.p_comm, comm, MAXCOMLEN) == 0) {
                found = kp[i].kp_proc.p_pid;
                break;
            }
        }
    }
    free(kp);
    return found;
}

#include "K70ServiceAccess.h"
#include "K70NetworkPath.h"
#ifdef K70_R2_LINK
#include "K70NetworkNotes.h"
#endif
#include "K70MotionReader.h"
#include "K70MetalReadback.h"
#ifdef K70_R2_CLIENT
#include "K70RouteView.h"
#include "K70MotionClient.h"
#endif
// Never print an NSError description, device identifier, account or URL.
static const char *shellReason(NSError *error) {
    if(!error)return "none";
    NSError *under=error.userInfo[NSUnderlyingErrorKey];
    NSArray *parts=@[error.localizedDescription?:@"",error.localizedFailureReason?:@"",
        under.localizedDescription?:@"",under.localizedFailureReason?:@""];
    NSString *d=[[parts componentsJoinedByString:@" "] lowercaseString];
    if([d containsString:@"lock"])return "lock";
    if([d containsString:@"activation"])return "activation";
    if([d containsString:@"entitlement"])return "entitlement";
    if([d containsString:@"not ready"])return "not_ready";
    if([d containsString:@"denied"])return "denied";
    if([d containsString:@"not found"])return "not_found";
    return "other";
}
static bool launchAppBundleId(NSString *bundleId, char *methodOut, size_t methodCap)
{
    char fbsBuf[96] = "na", sbsBuf[64] = "na", lswBuf[32] = "na";
    const int hint=lockHint();
    if(hint!=0) {
        printf("FXSHELL app=%s reason=deferred lock_hint=%d mono_ms=%llu\n",bundleId.UTF8String,hint,(unsigned long long)(now()*1000));
        snprintf(methodOut,methodCap,"skipped:session_not_ready");
        return false;
    }
    // 1. Try FrontBoardServices FBSOpenApplicationService using the current user lock state
    void *fbs = dlopen("/System/Library/PrivateFrameworks/FrontBoardServices.framework/FrontBoardServices", RTLD_NOW);
    Class fbsCls = fbs ? objc_getClass("FBSOpenApplicationService") : Nil;
    if (fbsCls && [fbsCls respondsToSelector:sel_registerName("serviceWithDefaultShellEndpoint")]) {
        id svc = ((id (*)(id, SEL))objc_msgSend)(fbsCls, sel_registerName("serviceWithDefaultShellEndpoint"));
        id opts = nil;
        Class optCls = objc_getClass("FBSOpenApplicationOptions");
        if (optCls && [optCls respondsToSelector:sel_registerName("optionsWithDictionary:")]) {
            NSMutableDictionary *d = [NSMutableDictionary dictionary];
            opts = ((id (*)(id, SEL, id))objc_msgSend)(optCls, sel_registerName("optionsWithDictionary:"), d);
        }
        if (svc && [svc respondsToSelector:sel_registerName("openApplication:withOptions:completion:")]) {
            dispatch_semaphore_t sem = dispatch_semaphore_create(0);
            __block BOOL ok = NO;
            __block NSString *errDesc = @"timeout";
            void (^cb)(id, NSError *) = ^(id proc, NSError *err) {
                (void)proc;
                ok = (err == nil);
                printf("FXSHELL app=%s reason=%s lock_hint=%d mono_ms=%llu\n",
                    bundleId.UTF8String,shellReason(err),lockHint(),(unsigned long long)(now()*1000));
                if (!err) {
                    errDesc = @"ok";
                } else {
                    NSError *u = err.userInfo[NSUnderlyingErrorKey];
                    errDesc = u ? [NSString stringWithFormat:@"%@:%ld(%@:%ld)", err.domain, (long)err.code, u.domain, (long)u.code]
                                : [NSString stringWithFormat:@"%@:%ld", err.domain, (long)err.code];
                }
                dispatch_semaphore_signal(sem);
            };
            ((void (*)(id, SEL, id, id, id))objc_msgSend)(
                svc, sel_registerName("openApplication:withOptions:completion:"), bundleId, opts, cb);
            if(dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 15 * NSEC_PER_SEC))){
                snprintf(methodOut, methodCap, "FBS:timeout");
                return false;
            }
            snprintf(fbsBuf, sizeof(fbsBuf), "%s", errDesc.UTF8String ?: "?");
            if (ok) {
                snprintf(methodOut, methodCap, "FBS:%s", fbsBuf);
                return true;
            }
        } else {
            snprintf(fbsBuf, sizeof(fbsBuf), "nosvc");
        }
    }
    if(lockHint()==1) {
        snprintf(methodOut,methodCap,"FBS:%s|lock_hint=1",fbsBuf);
        return false;
    }
    // 2. Fallback: SpringBoardServices SBSLaunchApplicationWithIdentifierAndLaunchOptions / SBSLaunchApplicationWithIdentifier
    void *sbs = dlopen("/System/Library/PrivateFrameworks/SpringBoardServices.framework/SpringBoardServices", RTLD_NOW);
    int (*sbsLaunchOpts)(CFStringRef, CFDictionaryRef, Boolean) =
        sbs ? (int (*)(CFStringRef, CFDictionaryRef, Boolean))dlsym(sbs, "SBSLaunchApplicationWithIdentifierAndLaunchOptions") : NULL;
    int (*sbsLaunch)(CFStringRef, Boolean) =
        sbs ? (int (*)(CFStringRef, Boolean))dlsym(sbs, "SBSLaunchApplicationWithIdentifier") : NULL;
    if (sbsLaunchOpts) {
        NSDictionary *sopts = @{};
        int rc = sbsLaunchOpts((__bridge CFStringRef)bundleId, (__bridge CFDictionaryRef)sopts, false);
        snprintf(sbsBuf, sizeof(sbsBuf), "opts_rc=%d", rc);
        if (rc == 0) {
            snprintf(methodOut, methodCap, "FBS:%s|SBS:%s", fbsBuf, sbsBuf);
            return true;
        }
    } else if (sbsLaunch) {
        int rc = sbsLaunch((__bridge CFStringRef)bundleId, false);
        snprintf(sbsBuf, sizeof(sbsBuf), "rc=%d", rc);
        if (rc == 0) {
            snprintf(methodOut, methodCap, "FBS:%s|SBS:%s", fbsBuf, sbsBuf);
            return true;
        }
    }
    // 3. Fallback: CoreServices LSApplicationWorkspace
    void *cs = dlopen("/System/Library/Frameworks/CoreServices.framework/CoreServices", RTLD_NOW);
    Class lsw = cs ? objc_getClass("LSApplicationWorkspace") : Nil;
    if (lsw && [lsw respondsToSelector:sel_registerName("defaultWorkspace")]) {
        id ws = ((id (*)(id, SEL))objc_msgSend)(lsw, sel_registerName("defaultWorkspace"));
        if (ws && [ws respondsToSelector:sel_registerName("openApplicationWithBundleID:")]) {
            BOOL ok = ((BOOL (*)(id, SEL, id))objc_msgSend)(ws, sel_registerName("openApplicationWithBundleID:"), bundleId);
            snprintf(lswBuf, sizeof(lswBuf), "ok=%d", ok ? 1 : 0);
            if (ok) {
                snprintf(methodOut, methodCap, "FBS:%s|SBS:%s|LSW:%s", fbsBuf, sbsBuf, lswBuf);
                return true;
            }
        }
    }
    snprintf(methodOut, methodCap, "FBS:%s|SBS:%s|LSW:%s", fbsBuf, sbsBuf, lswBuf);
    return false;
}

static void runPhotos3x35sSelftest(void)
{
    @autoreleasepool {
        printf("FXPHOTO_TEST start: waiting for SpringBoard + assetsd + desktop settle...\n");
        for (int i = 0; i < 60; ++i) {
            if (findProcPid("SpringBoard") > 0 && findProcPid("backboardd") > 0) break;
            sleep(1);
        }
        int sb=findProcPid("SpringBoard"),bb=findProcPid("backboardd");
        sleep(12);
        while(now()<102.0)sleep(1);
        if(lockHint()!=0 || sb<=0 || bb<=0 || findProcPid("SpringBoard")!=sb || findProcPid("backboardd")!=bb){
            printf("FXPHOTO_DEFER session=%d\n",lockHint());return;
        }
        struct stat stBefore = {0};
        int dbBeforeOk = (stat("/var/mobile/Media/PhotoData/Photos.sqlite", &stBefore) == 0);
        printf("FXPHOTO_TEST ready: sb=%d bb=%d assetsd=%d db_ok=%d db_sz=%lld\n",
               findProcPid("SpringBoard"), findProcPid("backboardd"), findProcPid("assetsd"),
               dbBeforeOk, (long long)stBefore.st_size);

        int roundsPassed = 0;
        for (int round = 1; round <= 3; ++round) {
            if(lockHint()!=0){printf("FXPHOTO_DEFER session=%d round=%d\n",lockHint(),round);break;}
            // Ensure no stale Photos process before cold launch
            int oldPid = findProcPid("Photos");
            if (oldPid > 0) {
                printf("FXPHOTO_ROUND round=%d skipped_existing=1\n",round);
                break;
            }
            char how[192] = {0};
            bool launched = launchAppBundleId(@"com.apple.mobileslideshow", how, sizeof(how));
            int pid = -1;
            for (int w = 0; w < 20 && pid <= 0; ++w) {
                usleep(500000);
                pid = findProcPid("Photos");
            }
            printf("FXPHOTO_ROUND round=%d launched=%d how=%s pid=%d assetsd=%d\n",
                   round, launched ? 1 : 0, how, pid, findProcPid("assetsd"));
            if (!launched || pid <= 0) {
                printf("FXPHOTO_ROUND round=%d FAIL no_pid\n", round);
                continue;
            }
            bool survived = true;
            for (int sec = 2; sec <= 34; sec += 2) {
                sleep(2);
                int cur = findProcPid("Photos");
                if (cur != pid) {
                    printf("FXPHOTO_ROUND round=%d FAIL exited_early sec=%d old_pid=%d cur_pid=%d\n",
                           round, sec, pid, cur);
                    survived = false;
                    break;
                }
                if (sec == 6 || sec == 16 || sec == 26 || sec == 34) {
                    printf("FXPHOTO_ALIVE round=%d pid=%d sec=%d assetsd=%d\n",
                           round, pid, sec, findProcPid("assetsd"));
                }
            }
            if (survived) {
                ++roundsPassed;
                printf("FXPHOTO_ROUND round=%d observed pid=%d stayed_alive_34s\n", round, pid);
                if(findProcPid("Photos")==pid)kill(pid, SIGTERM);
                for (int w = 0; w < 12; ++w) {
                    usleep(500000);
                    if (findProcPid("Photos") <= 0) break;
                }
                sleep(2);
            }
        }
        struct stat stAfter = {0};
        int dbAfterOk = (stat("/var/mobile/Media/PhotoData/Photos.sqlite", &stAfter) == 0);
        printf("FXPHOTO_SUMMARY passed=%d/3 db_before=%d/%lld db_after=%d/%lld assetsd=%d\n",
               roundsPassed, dbBeforeOk, (long long)stBefore.st_size,
               dbAfterOk, (long long)stAfter.st_size, findProcPid("assetsd"));
    }
}

#include "K70DirPolicy.h"
#include "K70Narrow.h"
static void auditDataDirs(void)
{
    int root=open("/private/var",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (root<0) { printf("FXDIR root_failed=%d\n",errno); return; }
    unsigned counts[K70States]={0};
    for (unsigned i=0;i<sizeof(k70Dirs)/sizeof(k70Dirs[0]);++i) {
        K70Receipt r;
        enum K70PathState st=k70Directory(root,i,k70Dirs[i].name,&r,false,NULL,fchmod,fstat);
        counts[st]++;
        if((i==2 || i==4) && (st==K70WouldChange || st==K70Correct)){
            K70Meta m=k70Meta(i,&r.old);
            printf("FXMETA idx=%u ino=%llu birth=%llu.%09llu uid=%u gid=%u mode=%04o flags=%u\n",
                   i,m.ino,m.birth_sec,m.birth_nsec,m.uid,m.gid,m.mode,r.old.st_flags);
        }
        printf("FXDIR idx=%u uid=%u gid=%u mode=%04o target=%04o state=%d err=%d\n",i,
               r.old.st_uid,r.old.st_gid,r.old.st_mode&07777,k70Dirs[i].mode,st,r.error);
    }
    close(root);
    printf("FXDIR audit missing=%u unexpected=%u correct=%u failed=%u changed=%u narrow=%u\n",
           counts[0],counts[1],counts[2],counts[3],counts[4],counts[5]);
}

static void runAppStoreStageProbe(void)
{
    @autoreleasepool {
        printf("FXSTORE_TEST start normal_shell=1 anonymous=1\n");
        // The photo library daemon is not part of the App Store's readiness test.
        int sb=-1,bb=-1,stable=0;
        for (unsigned i=0;i<145;i++) {
            int a=findProcPid("SpringBoard"),b=findProcPid("backboardd");
            stable=(a>0 && b>0 && sb==a && bb==b)?stable+1:0;
            sb=a;bb=b;
            if(now()>=102 && stable>=12 && time(NULL)>=1704067200 && en0HasIPv4())break;
            sleep(1);
        }
        if(stable<12 || time(NULL)<1704067200 || !en0HasIPv4()){
            printf("FXSTORE_TEST prerequisites_missing=1\n");return;
        }
        printf("FXSTORE_READY lookup=%u mono_ms=%llu lock_hint=%d\n",
               __atomic_load_n(&lastGoodLookup,__ATOMIC_ACQUIRE),(unsigned long long)(now()*1000),lockHint());
        dispatch_group_t checks=dispatch_group_create();
        dispatch_group_async(checks,dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{@autoreleasepool{
        // 1. Accountless Apple Store / Bag / GSA HTTPS reachability check
        NSURLSessionConfiguration *cfg = [NSURLSessionConfiguration ephemeralSessionConfiguration];
        cfg.URLCredentialStorage=nil;cfg.HTTPCookieStorage=nil;cfg.URLCache=nil;
        cfg.timeoutIntervalForRequest = 10.0;
        cfg.timeoutIntervalForResource = 12.0;
        NSURLSession *sess = [NSURLSession sessionWithConfiguration:cfg];
        NSArray<NSArray<NSString *> *> *urls = @[
            @[@"FXSTORE_LOOKUP", @"https://itunes.apple.com/us/lookup?id=284910350"],
            @[@"FXSTORE_BAG",    @"https://init.itunes.apple.com/bag.xml?ix=6&os=18&osVersion=27.0.1"],
            @[@"FXSTORE_GSA",    @"https://gsa.apple.com/"],
        ];
        for (NSArray<NSString *> *item in urls) {
            const double u0 = now();
            dispatch_semaphore_t sem = dispatch_semaphore_create(0);
            __block NSInteger sc = 0;
            __block NSUInteger blen = 0;
            __block NSString *edom = @"none";
            __block NSInteger ecode = 0;
            NSURLSessionDataTask *task = [sess dataTaskWithURL:[NSURL URLWithString:item[1]]
                                             completionHandler:^(NSData *data, NSURLResponse *resp, NSError *error) {
                if ([resp isKindOfClass:[NSHTTPURLResponse class]]) sc = [(NSHTTPURLResponse *)resp statusCode];
                blen = data.length;
                if (error) { edom = error.domain ?: @"err"; ecode = error.code; }
                dispatch_semaphore_signal(sem);
            }];
            [task resume];
            if (dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 13 * NSEC_PER_SEC))) {
                [task cancel];
                printf("%s status=0 bytes=0 err=deadline ms=13000\n",item[0].UTF8String);
                continue;
            }
            printf("%s status=%ld bytes=%lu err=%s:%ld ms=%d utc=%ld\n",
                   item[0].UTF8String, (long)sc, (unsigned long)blen, edom.UTF8String, (long)ecode,
                   (int)((now() - u0) * 1000.0), (long)time(NULL));
        }
        [sess invalidateAndCancel];

        }});
        if(findProcPid("AppStore")>0 || findProcPid("SpringBoard")!=sb || findProcPid("backboardd")!=bb){
            printf("FXSTORE_TEST existing_or_restarted=1\n");return;
        }
        printf("FXSTORE_SHELL mono_ms=%llu lock_hint=%d\n",(unsigned long long)(now()*1000),lockHint());
        // 2. Foreground cold launch of native App Store (com.apple.AppStore)
        char how[192] = {0};
        bool ok = launchAppBundleId(@"com.apple.AppStore", how, sizeof(how));
        int pid = -1;
        for (int w = 0; w < 20 && pid <= 0; ++w) {
            usleep(500000);
            pid = findProcPid("AppStore");
        }
        printf("FXSTORE_LAUNCH ok=%d how=%s pid=%d appstored=%d akd=%d amsaccountsd=%d mobileactivationd=%d lockdownd=%d installd=%d\n",
               ok ? 1 : 0, how, pid, findProcPid("appstored"), findProcPid("akd"),
               findProcPid("amsaccountsd"), findProcPid("mobileactivationd"),
               findProcPid("lockdownd"), findProcPid("installd"));
        bool survived = ok && (pid > 0);
        for (int sec = 4; sec <= 24 && survived; sec += 4) {
            sleep(4);
            int cur = findProcPid("AppStore");
            printf("FXSTORE_ALIVE sec=%d pid=%d cur=%d appstored=%d akd=%d\n",
                   sec, pid, cur, findProcPid("appstored"), findProcPid("akd"));
            if (cur != pid) survived = false;
        }
        printf("FXSTORE_SUMMARY launched=%d survived_24s=%d pid=%d\n", ok ? 1 : 0, survived ? 1 : 0, pid);
    }
}

static void runUiFrameBench(void)
{
    @autoreleasepool {
        printf("FXBENCH_UI start: waiting for SpringBoard + assetsd settle...\n");
        // Let SpringBoard enforce normal availability. Do not request an unlock,
        // use protected content or mutate the lock or screen timeout policy.
        int sb=-1,bb=-1,stable=0;
        for(int sec=0;sec<115;sec++){
            int s=findProcPid("SpringBoard"),b=findProcPid("backboardd");
            stable=(s>0 && s==sb && b>0 && b==bb)?stable+1:0;
            sb=s;bb=b;
            if(now()>=102.0 && stable>=12 && lockHint()==0)break;
            sleep(1);
        }
        if(stable<12 || lockHint()!=0) {
            printf("FXBENCH_DEFER session=%d stable=%d assets=%d\n",lockHint(),stable,findProcPid("assetsd")>0);
            return;
        }
        printf("FXBENCH_READY mono_ms=%llu lock_hint=%d sb=%d bb=%d\n",
            (unsigned long long)(now()*1000),lockHint(),findProcPid("SpringBoard"),findProcPid("backboardd"));
        NSArray<NSString *> *apps = @[
            @"com.apple.Preferences",
            @"com.apple.mobileslideshow",
            @"com.apple.DocumentsApp",
            @"com.apple.mobilesafari",
        ];
        printf("FXBENCH_UI_BEGIN apps=%lu cycles=3\n", (unsigned long)apps.count);
        int okCount = 0;
        for (int cyc = 1; cyc <= 3; ++cyc) {
            for (NSString *bid in apps) {
                if(lockHint()!=0){printf("FXBENCH_DEFER session=%d cyc=%d\n",lockHint(),cyc);return;}
                char how[192] = {0};
                bool ok = launchAppBundleId(bid, how, sizeof(how));
                if (ok) ++okCount;
                printf("FXBENCH_MARK cyc=%d app=%s sb=%d bb=%d mono_ms=%llu\n",cyc,bid.UTF8String,findProcPid("SpringBoard"),findProcPid("backboardd"),(unsigned long long)(now()*1000));
                printf("FXBENCH_UI_STEP cyc=%d app=%s ok=%d how=%s\n", cyc, bid.UTF8String, ok ? 1 : 0, how);
                sleep(3);
            }
        }
        printf("FXBENCH_UI_END launched=%d/%lu\n", okCount, (unsigned long)(apps.count * 3));
    }
}

int main(void)
{
    @autoreleasepool {
        char bootargs[1024] = {0};
        size_t bootargs_len = sizeof(bootargs) - 1;
        if (sysctlbyname("kern.bootargs", bootargs, &bootargs_len, NULL, 0) != 0 ||
            !strstr(bootargs, "vermeer_usb=1")) {
            return 0;
        }
        const int console = open("/dev/console", O_WRONLY | O_NOCTTY);
        if (console >= 0) {dup2(console, 1); dup2(console, 2); if (console > 2) close(console);}
        setvbuf(stdout, NULL, _IOLBF, 0);
        loadProcesses();
        void *ls = dlopen("/System/Library/PrivateFrameworks/LoggingSupport.framework/LoggingSupport", RTLD_NOW);
        void *(*forPid)(pid_t, uint32_t, fx_stream_block) = ls ? (void *(*)(pid_t, uint32_t, fx_stream_block))dlsym(ls, "os_activity_stream_for_pid") : NULL;
        void (*resume)(void *) = ls ? (void (*)(void *))dlsym(ls, "os_activity_stream_resume") : NULL;
        char *(*formatted)(void *) = ls ? (char *(*)(void *))dlsym(ls, "os_log_copy_formatted_message") : NULL;
        printf("FXLOG start: LoggingSupport %d stream %d resume %d format %d processes %u (k70-diag-v4)\n",
               ls != NULL, forPid != NULL, resume != NULL, formatted != NULL, gProcessCount);
        auditDataDirs();
        if (strstr(bootargs," r3perms=1 ") || strstr(bootargs," r3perms=2 ")) {
            k70Reconcile(strstr(bootargs," r3perms=2 ")!=NULL);
            auditDataDirs();
        }
        // Keep inventories and error codes available even with the full log stream off.
        printf("FXPATH start_ms=%llu lock_hint=%d\n",(unsigned long long)(now()*1000),lockHint());
        const bool rawLogs = strstr(bootargs, "k70-logs=1") != NULL;

        k70WatchPath();
#ifdef K70_R2_LINK
        if(strstr(bootargs," gwdiag=1 ") && !rawLogs && forPid && resume && formatted){
            static const char *const names[]={"wifid","configd","mDNSResponder","captiveagent"};
            static unsigned counts[4][K70NoteCount];
            static void *links[4];
            for(unsigned i=0;i<4;i++)dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{
                int candidate=-1;
                for(unsigned wait=0;wait<48 && candidate<=0;wait++) {
                    candidate=findProcPid(names[i]);
                    if(candidate<=0)sleep(1);
                }
                const int pid=candidate;
                if(pid<=0){printf("FXLINK source=%u absent=1\n",i);return;}
                links[i]=forPid(pid,0,^bool(fx_stream_entry *entry,int error){
                    if(error || !entry || entry->pid!=pid ||
                       (entry->type!=0x400 && entry->type!=0x480))return true;
                    size_t offset=0;
                    const char *path=imagePath(entry,&offset);
                    const char *tail=path?strrchr(path,'/'):NULL;
                    if(!tail || strcmp(tail+1,names[i]))return true;
                    char *message=formatted((uint8_t *)entry+offset);
                    if(!message)return true;
                    unsigned kind=k70NetworkCategory(message);
                    free(message);
                    if(!kind || kind>=K70NoteCount)return true;
                    unsigned n=__atomic_add_fetch(&counts[i][kind],1u,__ATOMIC_RELAXED);
                    if(n<=4 || (n<=128 && !(n&(n-1))) || (kind==K70NoteDisassoc && n<=40))
                        printf("FXLINK source=%u category=%u n=%u ms=%llu\n",
                           i,kind,n,(unsigned long long)(now()*1000));
                    return true;
                });
                printf("FXLINK source=%u open=%d ms=%llu\n",i,links[i]!=NULL,(unsigned long long)(now()*1000));
                if(links[i])resume(links[i]);
            });
        }
#endif
#ifdef K70_R2_CLIENT
        const bool extended=strstr(bootargs," cmread=2 ")!=NULL;
        if(extended || strstr(bootargs," cmread=1 ")){
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{
                for(unsigned i=0;i<112 && now()<(extended?263.0:207.0);i++){k70RouteState(i);sleep(2);}
            });
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{
                for(unsigned i=0;i<138 && now()<(extended?k70ClientAt:166.0);i++)sleep(1);
                k70ReadMotionClient(extended);
            });
            if(extended)dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{
                for(unsigned i=0;i<128 && now()<k70InventoryAt;i++)sleep(1);
                for(unsigned step=0;step<4;step++){
                    @autoreleasepool{k70MotionInventory(step);}
                    if(step!=3)sleep(30);
                }
            });
        }
#endif
        if(strstr(bootargs," d4limits=1 ")) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{
                for(unsigned i=0;i<124 && now()<150.0;i++)sleep(1);
                if(findProcPid("SpringBoard")>0 && findProcPid("backboardd")>0)
                    k70ReadMetalDevice();
                else printf("FXMTL shell_missing=1\n");
            });
        }
        if(strstr(bootargs," sensors=5 ")) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{@autoreleasepool{k70ObserveMotion();}});
        }
        // Background read-only inspectors:
        // 1) Crash .ips watcher (independent queue)
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            NSMutableSet<NSString *> *seenIps = [NSMutableSet set];
            sleep(5);
            scanCrashDirs(seenIps, true);
            for (;;) {
                sleep(3);
                scanCrashDirs(seenIps, false);
            }
        });
        // 2) System service/container/clock read-only snapshot (independent, never blocked by DNS)
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 35 * NSEC_PER_SEC),
                       dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            auditDataDirs();
            probeSystemStateOnce();
            sleep(55);
            auditDataDirs();
            probeSystemStateOnce();
        });
        // 3) Post-autojoin DNS/HTTP/HTTPS reachability probe (independent, with retry after settle)
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            for (;;) {
                if (en0HasIPv4()) {
                    probeNetworkOnce(1);
                    sleep(10);
                    probeNetworkOnce(2);
                    sleep(10);
                    probeNetworkOnce(3);
                    // Preserve all early attempts. Record the first request after plausible wall time separately.
                    for (int wait=0;wait<210 && time(NULL)<1704067200;wait++) sleep(1);
                    if(time(NULL)>=1704067200){
                        sleep(4); probeNetworkOnce(4);
                        sleep(10); probeNetworkOnce(5);
                        sleep(19); probeNetworkOnce(6);
                        sleep(51); probeNetworkOnce(7);
                    }
                    return;
                }
                sleep(2);
            }
        });

        // 4) Optional gated 3x35s real Photos foreground launch verification (ONLY when k70-selftest-photos=1)
        if (strstr(bootargs, "k70-selftest-photos=1")) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                runPhotos3x35sSelftest();
            });
        }
        // 5) Optional gated UI animation / frame-pacing benchmark (ONLY when k70-bench-ui=1)
        if (strstr(bootargs, "k70-bench-ui=1")) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                runUiFrameBench();
            });
        }
        // 6) Optional gated P4/P5 App Store + ownership stage probe (ONLY when k70-selftest-store=1)
        if (strstr(bootargs, "k70-selftest-store=1") || strstr(bootargs," d5test=1 ")) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                runAppStoreStageProbe();
            });
        }

        const bool categories=strstr(bootargs," d5test=1 ")!=NULL;
        if(categories) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
#ifdef K70_R2_SERVICES
                for(unsigned i=0;i<20;++i){sleep(i?10:4);k70AccessOnce();}
#else
                for(unsigned i=0;i<7;++i){sleep(i?30:4);k70AccessOnce();}
#endif
            });
        }
        if ((!rawLogs && !categories) || !forPid || !resume || !formatted) {
            printf("FXLOG structured=1 raw=0\n");
            for (;;) sleep(300);
        }
        static double windowStart;
        static unsigned windowLines, dropped, seen, kept, printed;
        const double started = now();
        void *stream = forPid(-1, 0, ^bool(fx_stream_entry *entry, int error) {
            if (error || !entry) return true;
            if (entry->type != 0x400 && entry->type != 0x480) return true;
            size_t offset = 0;
            const char *path = imagePath(entry, &offset);
            if (!path) return true;
            ++seen;
            if (!wanted(path)) return true;
            const char *name = strrchr(path, '/');
            name = name ? name + 1 : path;
            if(categories && strcmp(name,"akd") && strcmp(name,"appstored") && strcmp(name,"fairplayd.H2") &&
               strcmp(name,"mobileactivationd") && strcmp(name,"securityd") && strcmp(name,"lockdownd") &&
               strcmp(name,"AppStore"))return true;
            char *text = formatted((uint8_t *)entry + offset);
            if (!text) return true;
            if(categories) {
                const char *reason=NULL;
                if(strcasestr(text,"Truncate database failed") && strcasestr(text,"TMPDIR"))reason="truncate_tmpdir";
                else if(strcasestr(text,"Truncate database failed") && strcasestr(text,"permission denied"))reason="truncate_permission";
                else if(strcasestr(text,"SecKeyCreateRandomKey") && strcasestr(text,"-26276"))reason="keygen_26276";
                else if(strcasestr(text,"Failed to create reference key"))reason="activation_refkey";
                else if(strcasestr(text,"-25300"))reason="item_not_found_25300";
                else if(strcasestr(text,"TMPDIR"))reason="tmpdir";
                else if(strcasestr(text,"DeviceIdentity"))reason="device_identity";
                else if(strcasestr(text,"Permission denied") || strcasestr(text,"Operation not permitted"))reason="permission";
                else if(strcasestr(text,"not activated") || strcasestr(text,"activation failed"))reason="activation";
                else if(strcasestr(text,"keychain") && strcasestr(text,"err"))reason="keychain_error";
                else if(strcasestr(text,"container") && strcasestr(text,"fail"))reason="container_error";
                static unsigned lines;
                if(reason && __atomic_fetch_add(&lines,1u,__ATOMIC_RELAXED)<96)
                    printf("FXSERVICE process=%s pid=%d category=%s mono_ms=%llu\n",name,entry->pid,reason,(unsigned long long)(now()*1000));
                free(text);return true;
            }
            ++kept;
            const bool hi = isHighPriorityProc(name);
            if (!noisy(text) && (urgent(text) || hi)) {
                const double t = now();
                const double at = t - started;
                if (t - windowStart >= 1.0) {
                    if (dropped) printf("FXLOG %9.3f (%u critical lines throttled)\n", at, dropped);
                    windowStart = t; windowLines = 0; dropped = 0;
                }
                const unsigned cap = hi ? 80u : 60u;
                if (windowLines < cap) {
                    ++windowLines;
                    ++printed;
                    printf("FXLOG %9.3f %s[%d] %.460s\n", at, name, entry->pid, text);
                } else ++dropped;
            }
            free(text);
            return true;
        });
        printf("FXLOG stream %s categories_only=%d\n", stream ? "open" : "failed",categories);
        if (!stream) {sleep(3600); return 1;}
        resume(stream);
        for (;;) {
            sleep(300);
            printf("FXLOG status: seen %u kept %u printed %u\n", seen, kept, printed);
        }
    }
}
