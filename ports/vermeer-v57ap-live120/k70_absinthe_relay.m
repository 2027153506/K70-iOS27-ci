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
    printf("[k70-absinthe-relay] signed %lu bytes -> sig=%lu bytes type=0x%02x timeout=%ld err=%s\n",
           (unsigned long)input.length, (unsigned long)outSig.length,
           outSig.length > 0 ? ((const uint8_t *)outSig.bytes)[0] : 0u,
           timedOut, outErr ? outErr.description.UTF8String : "(nil)");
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
                char bodyBuf[96];
                int bl = snprintf(bodyBuf, sizeof(bodyBuf), "{\"ok\":true,\"unix_time\":%lld}", (long long)time(NULL));
                char hdr[256];
                int hl = snprintf(hdr, sizeof(hdr),
                                  "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n",
                                  bl);
                send(c, hdr, (size_t)hl, 0);
                send(c, bodyBuf, (size_t)bl, 0);
                printf("[k70-absinthe-relay] GET /healthz -> 200 OK (%s)\n", bodyBuf);
                fflush(stdout);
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
        dlopen("/System/Library/PrivateFrameworks/AppleAccount.framework/AppleAccount", RTLD_NOW);
        int srv = socket(AF_INET, SOCK_STREAM, 0);
        int one = 1;
        setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
        struct sockaddr_in addr = {};
        addr.sin_family = AF_INET;
        addr.sin_addr.s_addr = INADDR_ANY;
        addr.sin_port = htons(16969);
        if (bind(srv, (struct sockaddr *)&addr, sizeof(addr)) != 0 || listen(srv, 16) != 0) {
            perror("bind/listen");
            return 1;
        }
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            NSData *warm = sign_absinthe([@"warmup" dataUsingEncoding:NSUTF8StringEncoding]);
            printf("[k70-absinthe-relay] warmup sig=%lu bytes, listening on 0.0.0.0:16969\n", (unsigned long)warm.length);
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
