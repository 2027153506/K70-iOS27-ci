// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70Imx355Photo.h"
#import <Foundation/Foundation.h>
#import <Photos/Photos.h>
namespace K70Imx {
PhotoResult saveSelected(Delivery &camera,Packet &packet,PhotoFinish finish){
    // This adapter never asks for a privilege. Prompting, user intent and
    // cancellation belong to the foreground app. Never open the photo library
    // or issue a change request for an absent source or a failed shutter.
    if(!packet.selected() || !camera.pending())return PhotoResult::NoSelection;
    if(!finish){camera.cancel();return PhotoResult::NoCompletion;}
    @autoreleasepool {
        NSString *text=[NSBundle.mainBundle objectForInfoDictionaryKey:@"NSPhotoLibraryAddUsageDescription"];
        if(![text isKindOfClass:NSString.class] || !text.length){
            camera.cancel();return PhotoResult::NoUsageString;
        }
        if([PHPhotoLibrary authorizationStatusForAccessLevel:PHAccessLevelAddOnly]!=PHAuthorizationStatusAuthorized){
            camera.cancel();return PhotoResult::NoPermission;
        }
        NSData *jpeg=CFBridgingRelease(camera.copySelectedJpeg(packet));
        if(!jpeg || !jpeg.length)return PhotoResult::InvalidPacket;
        PHPhotoLibrary *library=PHPhotoLibrary.sharedPhotoLibrary;
        if(!library)return PhotoResult::NoLibrary;
        __block bool submitted=false;
        [library performChanges:^{
            PHAssetCreationRequest *create=[PHAssetCreationRequest creationRequestForAsset];
            if(!create)return;
            PHAssetResourceCreationOptions *options=[PHAssetResourceCreationOptions new];
            options.uniformTypeIdentifier=@"public.jpeg";
            [create addResourceWithType:PHAssetResourceTypePhoto data:jpeg options:options];
            submitted=create.placeholderForCreatedAsset!=nil;
        } completionHandler:^(BOOL success,NSError *error){
            const bool ok=submitted && success && !error;
            const long reason=ok?0:(error?(long)error.code:-1);
            dispatch_async(dispatch_get_main_queue(),^{finish(ok,reason);});
        }];
    }
    return PhotoResult::Queued;
}
}
