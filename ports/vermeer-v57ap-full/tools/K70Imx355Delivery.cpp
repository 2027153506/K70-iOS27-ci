// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70Imx355Delivery.h"
#include <CoreGraphics/CoreGraphics.h>
#include <ImageIO/ImageIO.h>
namespace K70Imx {
namespace {
template<class T> void drop(T &v){if(v){CFRelease(v);v=nullptr;}}
CGImageRef freeze(CVPixelBufferRef image);
bool number(CFMutableDictionaryRef d,CFStringRef key,int v){
    auto value=CFNumberCreate(kCFAllocatorDefault,kCFNumberIntType,&v);
    if(!value)return false;
    CFDictionarySetValue(d,key,value);drop(value);
    return true;
}
CFMutableDictionaryRef attributes(){
    return CFDictionaryCreateMutable(kCFAllocatorDefault,0,&kCFTypeDictionaryKeyCallBacks,&kCFTypeDictionaryValueCallBacks);
}
}
void Packet::release(){
    drop(sample);drop(photo);drop(session);actual={};measured={};still=false;
}
void Delivery::cancel(){button={};stillTick=0;}
void Delivery::close(){
    cancel();presented=0;
    drop(format);drop(cap);drop(pool);drop(session);surface.stop();
}
bool Delivery::open(unsigned gen,int32_t hz,const Calibration &cal){
    if(pool || !surface.open(gen,hz,cal))return false;
    auto attrs=attributes(),limit=attributes(),ios=attributes();
    session=CFUUIDCreate(kCFAllocatorDefault);
    bool ok=attrs && limit && ios && session &&
        number(attrs,kCVPixelBufferWidthKey,int(cal.width())) &&
        number(attrs,kCVPixelBufferHeightKey,int(cal.height())) &&
        number(attrs,kCVPixelBufferPixelFormatTypeKey,int(kCVPixelFormatType_32BGRA)) &&
        number(limit,kCVPixelBufferPoolAllocationThresholdKey,3);
    if(ok){
        CFDictionarySetValue(attrs,kCVPixelBufferIOSurfacePropertiesKey,ios);
        // A 3-deep output pool must not grow with the display backlog.
        ok=CVPixelBufferPoolCreate(kCFAllocatorDefault,nullptr,attrs,&pool)==kCVReturnSuccess && pool;
    }
    drop(ios);drop(attrs);cap=limit;
    if(!ok)close();
    return ok;
}
bool Delivery::shutter(unsigned gen,uint64_t at){
    return pool && surface.live && gen==surface.epoch && presented && !stillTick &&
        button.arm(gen,at,surface.lastDma,surface.ticksPerSecond);
}
bool Delivery::prepare(CVPixelBufferRef image,CMTime pts,CMSampleBufferRef &out){
    if(out || !image || !CMTIME_IS_NUMERIC(pts) || pts.timescale!=surface.ticksPerSecond ||
       pts.value<=0 || !CVPixelBufferGetIOSurface(image))return false;
    // Disabled in production until the white point, gains, colour and
    // displayed orientation have been checked against the real module.
    CVBufferRemoveAllAttachments(image);
    CVBufferSetAttachment(image,kCVImageBufferTransferFunctionKey,kCVImageBufferTransferFunction_Linear,
                          kCVAttachmentMode_ShouldPropagate);
    CVBufferSetAttachment(image,kCVImageBufferColorPrimariesKey,kCVImageBufferColorPrimaries_ITU_R_709_2,
                          kCVAttachmentMode_ShouldPropagate);
    if(!format && CMVideoFormatDescriptionCreateForImageBuffer(kCFAllocatorDefault,image,&format)!=noErr)return false;
    if(!format || !CMVideoFormatDescriptionMatchesImageBuffer(format,image))return false;
    // Duration remains unspecified. No synthetic frame clock or timing interpolation.
    CMSampleTimingInfo timing={kCMTimeInvalid,pts,kCMTimeInvalid};
    if(CMSampleBufferCreateReadyWithImageBuffer(kCFAllocatorDefault,image,format,&timing,&out)!=noErr || !out ||
       !CMSampleBufferIsValid(out) || !CMSampleBufferDataIsReady(out) || CMSampleBufferGetNumSamples(out)!=1 ||
       CMSampleBufferGetImageBuffer(out)!=image ||
       CMTimeCompare(CMSampleBufferGetPresentationTimeStamp(out),pts)){
        drop(out);return false;
    }
    return true;
}
PixelError Delivery::receive(const RawView &raw,Scratch &work,Packet &out){
    // Reject reuse and invalidate a caller's old display reference. A failure
    // cannot leave a previous output presented as the current exposure.
    if(out.sample){out.release();close();return PixelError::Output;}
    if(!pool || !cap || !session || !surface.live)return PixelError::NotReady;
    CVPixelBufferRef dst=nullptr;CMTime when=kCMTimeInvalid;FrameStats stats={};
    PixelError e=surface.copy(raw,pool,work,dst,when,stats,cap);
    if(e==PixelError::Success){
        if(!stats.variation() || !prepare(dst,when,out.sample))e=PixelError::Output;
        else if(!raw.held())e=PixelError::Recycled;
    }
    drop(dst);
    if(e!=PixelError::Success){
        out.release();close();return e;
    }
    out.actual=raw.event;out.measured=stats;
    out.session=session;CFRetain(session);
    out.still=button.accept(raw.event,surface.ticksPerSecond);
    if(out.still){
        out.photo=freeze(CMSampleBufferGetImageBuffer(out.sample));
        if(!out.photo || !raw.held()){
            const auto failure=out.photo?PixelError::Recycled:PixelError::Output;
            out.release();close();return failure;
        }
        stillTick=raw.event.times.sof;
    }
    ++presented;
    return PixelError::Success;
}
namespace {
bool genuineJpeg(CFDataRef bytes,size_t w,size_t h){
    if(!bytes || CFDataGetLength(bytes)<4)return false;
    CGImageSourceRef decoder=CGImageSourceCreateWithData(bytes,nullptr);
    if(!decoder)return false;
    auto options=attributes();
    if(options)CFDictionarySetValue(options,kCGImageSourceShouldCacheImmediately,kCFBooleanTrue);
    bool ok=options && CGImageSourceGetCount(decoder)==1 && CGImageSourceGetType(decoder) &&
        CFEqual(CGImageSourceGetType(decoder),CFSTR("public.jpeg")) &&
        CGImageSourceGetStatus(decoder)==kCGImageStatusComplete;
    auto decoded=ok?CGImageSourceCreateImageAtIndex(decoder,0,options):nullptr;
    ok=decoded && CGImageGetWidth(decoded)==w && CGImageGetHeight(decoded)==h &&
       CGImageSourceGetStatusAtIndex(decoder,0)==kCGImageStatusComplete;
    drop(decoded);drop(options);drop(decoder);
    return ok;
}
// This routine is private and only reached for the next physical exposure
// after a shutter event. Detach before sharing the mutable preview.
// Defer colour conversion, encoding and verification until after DMA requeue.
CGImageRef freeze(CVPixelBufferRef image){
    if(!image || CVPixelBufferGetPixelFormatType(image)!=kCVPixelFormatType_32BGRA ||
        CVPixelBufferLockBaseAddress(image,kCVPixelBufferLock_ReadOnly)!=kCVReturnSuccess)return nullptr;
    const size_t w=CVPixelBufferGetWidth(image),h=CVPixelBufferGetHeight(image);
    const size_t stride=CVPixelBufferGetBytesPerRow(image),length=CVPixelBufferGetDataSize(image);
    void *p=CVPixelBufferGetBaseAddress(image);
    CGColorSpaceRef linear=CGColorSpaceCreateWithName(kCGColorSpaceLinearSRGB);
    const CGBitmapInfo flags=CGBitmapInfo(kCGBitmapByteOrder32Little)|CGBitmapInfo(kCGImageAlphaNoneSkipFirst);
    const bool valid=((w==Width && h==Height) || (w==Height && h==Width)) && p &&
        stride>=4*w && stride<=length/h && stride<=size_t(INT64_MAX)/h;
    auto bytes=valid?CFDataCreate(kCFAllocatorDefault,static_cast<const UInt8*>(p),CFIndex(stride*h)):nullptr;
    if(CVPixelBufferUnlockBaseAddress(image,kCVPixelBufferLock_ReadOnly)!=kCVReturnSuccess)drop(bytes);
    auto provider=bytes?CGDataProviderCreateWithCFData(bytes):nullptr;
    auto src=provider && linear?CGImageCreate(w,h,8,32,stride,linear,flags,provider,nullptr,false,kCGRenderingIntentDefault):nullptr;
    drop(provider);drop(bytes);drop(linear);
    return src;
}
CFDataRef encode(CGImageRef src){
    if(!src)return nullptr;
    const size_t w=CGImageGetWidth(src),h=CGImageGetHeight(src);
    if(!((w==Width && h==Height) || (w==Height && h==Width)))return nullptr;
    auto rgb=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    const CGBitmapInfo flags=CGBitmapInfo(kCGBitmapByteOrder32Little)|CGBitmapInfo(kCGImageAlphaNoneSkipFirst);
    auto dst=rgb?CGBitmapContextCreate(nullptr,w,h,8,w*4,rgb,flags):nullptr;
    CGImageRef copy=nullptr;
    if(dst){
        CGContextSetBlendMode(dst,kCGBlendModeCopy);
        CGContextDrawImage(dst,CGRectMake(0,0,w,h),src);
        CGContextFlush(dst);
        copy=CGBitmapContextCreateImage(dst);
    }
    drop(dst);drop(rgb);
    if(!copy)return nullptr;
    auto data=CFDataCreateMutable(kCFAllocatorDefault,0);
    auto dest=data?CGImageDestinationCreateWithData(data,CFSTR("public.jpeg"),1,nullptr):nullptr;
    if(dest)CGImageDestinationAddImage(dest,copy,nullptr);
    const bool ok=dest && CGImageDestinationFinalize(dest);
    drop(dest);drop(copy);
    if(!ok || !genuineJpeg(data,w,h))drop(data);
    return data;
}
}
CFDataRef Delivery::copySelectedJpeg(Packet &packet){
    if(!surface.live || !session || session!=packet.session || !packet.sample || !packet.photo ||
       !packet.still || !stillTick || packet.actual.epoch!=surface.epoch ||
       packet.actual.times.sof!=stillTick || !ordered(packet.actual) || !packet.measured.variation())return nullptr;
    CFDataRef result=encode(packet.photo);
    drop(packet.photo);packet.still=false;stillTick=0;
    return result;
}
}
