#import <Foundation/Foundation.h>
#include <arpa/inet.h>
#include <dlfcn.h>
#include <netinet/in.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static dispatch_queue_t gMescalQueue = NULL;
static id gMescalBag = nil;
static id gMescalSession = nil;

static NSData *sign_absinthe(NSData *input) {
    Class cls = objc_getClass("AAAbsintheSigner");
    if (!cls) return nil;
    id signer = ((id (*)(id, SEL))objc_msgSend)((id)cls, sel_registerName("sharedSigner"));
    if (!signer) return nil;
    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    __block NSData *outSig = nil;
    __block NSError *outErr = nil;
    void (^cb)(id, NSError *) = ^(id sig, NSError *err) {
        if ([sig isKindOfClass:NSData.class]) outSig = (NSData *)sig;
        else if ([sig isKindOfClass:NSString.class]) outSig = [(NSString *)sig dataUsingEncoding:NSUTF8StringEncoding];
        outErr = err;
        dispatch_semaphore_signal(sem);
    };
    dispatch_async(dispatch_get_main_queue(), ^{
        ((void (*)(id, SEL, NSData *, void (^)(id, NSError *)))objc_msgSend)(
            signer, sel_registerName("signatureForData:completion:"), input, cb);
    });
    long timedOut = dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 15 * NSEC_PER_SEC));
    printf("[k70-relay] absinthe %lu B -> sig=%lu B type=0x%02x timeout=%ld err=%s\n",
           (unsigned long)input.length, (unsigned long)outSig.length,
           outSig.length > 0 ? ((const uint8_t *)outSig.bytes)[0] : 0u,
           timedOut, outErr ? outErr.description.UTF8String : "(nil)");
    fflush(stdout);
    return outSig;
}

static NSData *sign_mescal_once(NSData *input, NSError **errOut) {
    Class bagCls = objc_getClass("AMSBag");
    Class sessCls = objc_getClass("AMSMescalSession");
    if (!bagCls || !sessCls) return nil;
    if (!gMescalBag) {
        gMescalBag = ((id (*)(id, SEL, id, id))objc_msgSend)(
            (id)bagCls, sel_registerName("bagForProfile:profileVersion:"), @"AppStore", @"1");
    }
    if (!gMescalSession) {
        gMescalSession = ((id (*)(id, SEL))objc_msgSend)(
            (id)sessCls, sel_registerName("defaultSession"));
    }
    if (!gMescalBag || !gMescalSession) return nil;
    NSData *payload = input ?: [NSData data];
    id promise = ((id (*)(id, SEL, id, id))objc_msgSend)(
        gMescalSession, sel_registerName("signData:bag:"), payload, gMescalBag);
    if (!promise) return nil;
    NSError *err = nil;
    id res = ((id (*)(id, SEL, NSError **))objc_msgSend)(
        promise, sel_registerName("resultWithError:"), &err);
    if (errOut) *errOut = err;
    if ([res isKindOfClass:NSData.class]) return (NSData *)res;
    return nil;
}

static NSData *sign_mescal(NSData *input) {
    __block NSData *outSig = nil;
    __block NSError *outErr = nil;
    dispatch_sync(gMescalQueue, ^{
        @autoreleasepool {
            NSError *err = nil;
            NSData *sig = sign_mescal_once(input, &err);
            if (!sig || sig.length == 0) {
                if (gMescalSession && [gMescalSession respondsToSelector:sel_registerName("_resetSession")]) {
                    ((void (*)(id, SEL))objc_msgSend)(gMescalSession, sel_registerName("_resetSession"));
                }
                gMescalSession = nil;
                err = nil;
                sig = sign_mescal_once(input, &err);
            }
            outSig = sig;
            outErr = err;
        }
    });
    printf("[k70-relay] mescal %lu B -> sig=%lu B head=0x%02x err=%s\n",
           (unsigned long)input.length, (unsigned long)outSig.length,
           outSig.length > 0 ? ((const uint8_t *)outSig.bytes)[0] : 0u,
           outErr ? outErr.description.UTF8String : "(nil)");
    fflush(stdout);
    return outSig;
}

static void handle_client(int c) {
    @autoreleasepool {
        NSMutableData *buf = [NSMutableData data];
        char tmp[4096];
        ssize_t n;
        NSUInteger headerEnd = NSNotFound;
        NSUInteger contentLen = 0;
        struct timeval tv = {5, 0};
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        setsockopt(c, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        NSData *sep = [@"\r\n\r\n" dataUsingEncoding:NSUTF8StringEncoding];
        while ((n = recv(c, tmp, sizeof(tmp), 0)) > 0) {
            [buf appendBytes:tmp length:(NSUInteger)n];
            if (headerEnd == NSNotFound) {
                NSRange r = [buf rangeOfData:sep options:0 range:NSMakeRange(0, buf.length)];
                if (r.location != NSNotFound) {
                    headerEnd = NSMaxRange(r);
                    NSString *hdrStr = [[NSString alloc] initWithBytes:buf.bytes length:headerEnd encoding:NSUTF8StringEncoding] ?: @"";
                    for (NSString *line in [hdrStr componentsSeparatedByString:@"\r\n"]) {
                        if ([[line lowercaseString] hasPrefix:@"content-length:"]) {
                            contentLen = (NSUInteger)[[line substringFromIndex:15] integerValue];
                        }
                    }
                }
            }
            if (headerEnd != NSNotFound && buf.length >= headerEnd + contentLen) break;
        }
        if (headerEnd != NSNotFound) {
            NSString *hdrStr = [[NSString alloc] initWithBytes:buf.bytes length:headerEnd encoding:NSUTF8StringEncoding] ?: @"";
            if ([hdrStr hasPrefix:@"GET /healthz"]) {
                char bodyBuf[128];
                int bl = snprintf(bodyBuf, sizeof(bodyBuf), "{\"ok\":true,\"mescal\":true,\"unix_time\":%lld}", (long long)time(NULL));
                char hdr[256];
                int hl = snprintf(hdr, sizeof(hdr),
                                  "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n",
                                  bl);
                send(c, hdr, (size_t)hl, 0);
                send(c, bodyBuf, (size_t)bl, 0);
                printf("[k70-relay] GET /healthz -> 200 OK (%s)\n", bodyBuf);
                fflush(stdout);
            } else if ([hdrStr hasPrefix:@"POST /mescal-sign"]) {
                NSData *body = [buf subdataWithRange:NSMakeRange(headerEnd, buf.length - headerEnd)];
                NSData *sig = sign_mescal(body);
                if (sig.length > 0) {
                    char hdr[256];
                    int hl = snprintf(hdr, sizeof(hdr),
                                      "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: %lu\r\nConnection: close\r\n\r\n",
                                      (unsigned long)sig.length);
                    send(c, hdr, (size_t)hl, 0);
                    send(c, sig.bytes, sig.length, 0);
                } else {
                    const char *errResp = "HTTP/1.1 500 Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
                    send(c, errResp, strlen(errResp), 0);
                }
            } else {
                NSData *body = [buf subdataWithRange:NSMakeRange(headerEnd, buf.length - headerEnd)];
                NSData *sig = sign_absinthe(body);
                if (sig.length > 0) {
                    char hdr[256];
                    int hl = snprintf(hdr, sizeof(hdr),
                                      "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: %lu\r\nConnection: close\r\n\r\n",
                                      (unsigned long)sig.length);
                    send(c, hdr, (size_t)hl, 0);
                    send(c, sig.bytes, sig.length, 0);
                } else {
                    const char *errResp = "HTTP/1.1 500 Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
                    send(c, errResp, strlen(errResp), 0);
                }
            }
        }
        close(c);
    }
}

int main(void) {
    @autoreleasepool {
        signal(SIGPIPE, SIG_IGN);
        gMescalQueue = dispatch_queue_create("org.unixnu.k70.mescal", DISPATCH_QUEUE_SERIAL);
        dlopen("/System/Library/PrivateFrameworks/AppleAccount.framework/AppleAccount", RTLD_NOW);
        dlopen("/System/Library/PrivateFrameworks/AppleMediaServices.framework/AppleMediaServices", RTLD_NOW);
        int srv = socket(AF_INET, SOCK_STREAM, 0);
        int one = 1;
        setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
        struct sockaddr_in addr = {};
        addr.sin_family = AF_INET;
        addr.sin_addr.s_addr = INADDR_ANY;
        addr.sin_port = htons(16969);
        if (bind(srv, (struct sockaddr *)&addr, sizeof(addr)) != 0 || listen(srv, 32) != 0) {
            perror("bind/listen");
            return 1;
        }
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            NSData *warmA = sign_absinthe([@"warmup" dataUsingEncoding:NSUTF8StringEncoding]);
            NSData *warmM = sign_mescal([@"warmup" dataUsingEncoding:NSUTF8StringEncoding]);
            printf("[k70-relay] warmup absinthe=%lu B mescal=%lu B, listening on 0.0.0.0:16969\n",
                   (unsigned long)warmA.length, (unsigned long)warmM.length);
            fflush(stdout);
            for (;;) {
                int c = accept(srv, NULL, NULL);
                if (c < 0) continue;
                dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                    handle_client(c);
                });
            }
        });
        [[NSRunLoop mainRunLoop] run];
    }
    return 0;
}
