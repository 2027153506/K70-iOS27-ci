// SPDX-License-Identifier: BSD-2-Clause-Patent
// Standalone foreground client for a future, authorized physical provider.
// Main thread only. No camera access, stream startup or permission prompt.
#pragma once
#import <UIKit/UIKit.h>
#include "K70Imx355Delivery.h"
typedef NS_ENUM(NSInteger,K70PreviewResult){
    K70PreviewInactive,K70PreviewInvalid,K70PreviewFull,K70PreviewFailed,K70PreviewEnqueued
};
@interface K70Imx355Preview : UIView
@property(nonatomic,readonly) NSUInteger enqueued;
@property(nonatomic,readonly) NSUInteger rejectedForCapacity;
@property(nonatomic,readonly) BOOL readyForDisplay;
// Provider must stop producing on cancellation. The callback must be
// nonblocking and should not strongly retain the preview.
-(BOOL)beginEpoch:(unsigned)epoch onStop:(dispatch_block_t)cancel;
-(K70PreviewResult)submit:(const K70Imx::Packet &)packet;
-(void)stopPreview;
@end
