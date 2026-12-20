// SPDX-License-Identifier: BSD-2-Clause-Patent
#import "K70Imx355Preview.h"
#import <AVFoundation/AVFoundation.h>
@implementation K70Imx355Preview {
    AVSampleBufferDisplayLayer *_view;
    unsigned _epoch,_highestEpoch,_sequence;
    uint64_t _last;
    int32_t _scale;
    CFUUIDRef _tag;
    dispatch_block_t _halt;
    id<UITraitChangeRegistration> _captureObserver;
}
-(BOOL)permitted{
    if(!NSThread.isMainThread || !self.window || self.window.hidden || self.hidden ||
       self.alpha<=0 || CGRectIsEmpty(self.bounds) || !self.window.windowScene ||
       self.window.windowScene.activationState!=UISceneActivationStateForegroundActive ||
       self.traitCollection.sceneCaptureState!=UISceneCaptureStateInactive)return NO;
    NSString *purpose=[NSBundle.mainBundle objectForInfoDictionaryKey:@"NSCameraUsageDescription"];
    return [purpose isKindOfClass:NSString.class] && purpose.length>0 &&
        [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeVideo]==AVAuthorizationStatusAuthorized;
}
-(BOOL)beginEpoch:(unsigned)epoch onStop:(dispatch_block_t)cancel{
    if(!NSThread.isMainThread || _view || _epoch || epoch<=_highestEpoch || !cancel || ![self permitted])return NO;
    AVSampleBufferDisplayLayer *layer=[AVSampleBufferDisplayLayer layer];
    if(!layer || !layer.sampleBufferRenderer)return NO;
    _view=layer;_view.videoGravity=AVLayerVideoGravityResizeAspect;_view.frame=self.bounds;
    [self.layer addSublayer:_view];
    _epoch=_highestEpoch=epoch;_last=_sequence=0;_scale=0;
    _enqueued=_rejectedForCapacity=0;_halt=[cancel copy];
    NSNotificationCenter *center=NSNotificationCenter.defaultCenter;
    [center addObserver:self selector:@selector(suspend:) name:UIApplicationWillResignActiveNotification object:nil];
    [center addObserver:self selector:@selector(suspend:) name:UISceneWillDeactivateNotification object:self.window.windowScene];
    _captureObserver=[self registerForTraitChanges:@[UITraitSceneCaptureState.class]
        withAction:@selector(captureChanged)];
    if(!_captureObserver || ![self permitted]){[self stopPreview];return NO;}
    return YES;
}
-(void)layoutSubviews{[super layoutSubviews];_view.frame=self.bounds;}
-(void)willMoveToWindow:(UIWindow *)window{
    if(_view && window!=self.window)[self stopPreview];
    [super willMoveToWindow:window];
}
-(void)suspend:(NSNotification *)note{(void)note;[self stopPreview];}
-(void)captureChanged{if(![self permitted])[self stopPreview];}
-(void)stopPreview{
    if(!NSThread.isMainThread || !_epoch)return;
    [[NSNotificationCenter defaultCenter] removeObserver:self];
    if(_captureObserver){[self unregisterForTraitChanges:_captureObserver];_captureObserver=nil;}
    _epoch=0;
    dispatch_block_t block=_halt;_halt=nil;
    AVSampleBufferDisplayLayer *old=_view;
    _view=nil;old.hidden=YES;
    [old removeFromSuperlayer];
    [old.sampleBufferRenderer flushWithRemovalOfDisplayedImage:YES completionHandler:nil];
    if(_tag){CFRelease(_tag);_tag=nullptr;}
    if(block)block();
}
-(void)dealloc{[self stopPreview];}
-(BOOL)readyForDisplay{
    return NSThread.isMainThread && _epoch && _enqueued && _view.isReadyForDisplay && [self permitted];
}
-(K70PreviewResult)submit:(const K70Imx::Packet &)packet{
    if(!NSThread.isMainThread || !_epoch || !_view)return K70PreviewInactive;
    if(![self permitted]){[self stopPreview];return K70PreviewInactive;}
    const K70Imx::Completed &src=packet.source();
    auto sample=packet.preview();
    if(!sample || !packet.sessionTag() || (_tag && packet.sessionTag()!=_tag) ||
       !K70Imx::ordered(src) || src.epoch!=_epoch || src.sequence!=_sequence+1 || src.times.sof<=_last ||
       !packet.statistics().variation() || !CMSampleBufferIsValid(sample) ||
       !CMSampleBufferDataIsReady(sample) || CMSampleBufferGetNumSamples(sample)!=1 ||
       !CMSampleBufferGetImageBuffer(sample)){
        [self stopPreview];return K70PreviewInvalid;
    }
    const CMTime t=CMSampleBufferGetPresentationTimeStamp(sample);
    if(!CMTIME_IS_NUMERIC(t) || t.value<=0 || uint64_t(t.value)!=src.times.sof ||
       t.timescale<=0 || (_scale && _scale!=t.timescale)){
        [self stopPreview];return K70PreviewInvalid;
    }
    if(!_tag){_tag=packet.sessionTag();CFRetain(_tag);}
    _sequence=src.sequence;_last=src.times.dma;_scale=t.timescale;
    AVSampleBufferVideoRenderer *renderer=_view.sampleBufferRenderer;
    if(renderer.requiresFlushToResumeDecoding || renderer.status==AVQueuedSampleBufferRenderingStatusFailed){
        [self stopPreview];return K70PreviewFailed;
    }
    if(!renderer.readyForMoreMediaData){++_rejectedForCapacity;return K70PreviewFull;}
    // Render the newest live image without overwriting its physical timestamp.
    auto a=CMSampleBufferGetSampleAttachmentsArray(sample,true);
    if(!a || CFArrayGetCount(a)!=1){[self stopPreview];return K70PreviewInvalid;}
    auto first=(CFMutableDictionaryRef)CFArrayGetValueAtIndex(a,0);
    if(!first){[self stopPreview];return K70PreviewInvalid;}
    CFDictionarySetValue(first,kCMSampleAttachmentKey_DisplayImmediately,kCFBooleanTrue);
    [renderer enqueueSampleBuffer:sample];
    if(renderer.status==AVQueuedSampleBufferRenderingStatusFailed){
        [self stopPreview];return K70PreviewFailed;
    }
    ++_enqueued;return K70PreviewEnqueued;
}
@end
