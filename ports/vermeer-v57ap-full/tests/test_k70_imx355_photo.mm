// SPDX-License-Identifier: BSD-2-Clause-Patent
// No image, no PHPhotoLibrary access and no writes.
#import <Foundation/Foundation.h>
#include "K70Imx355Photo.h"
#include <cassert>
#include <cstdio>
int main(){
    using namespace K70Imx;
    @autoreleasepool {
        Delivery d;Packet p;
        __block unsigned callbacks=0;
        assert(!d.pending() && !p.selected());
        assert(saveSelected(d,p,nil)==PhotoResult::NoSelection);
        for(unsigned i=0;i<100;i++){
            auto rc=saveSelected(d,p,^(bool,long){++callbacks;});
            assert(rc==PhotoResult::NoSelection);
        }
        assert(!callbacks && !p.preview() && !d.copySelectedJpeg(p));
        puts("HOST ONLY: absent selection rejected 101 times, zero queued PhotoKit transactions");
    }
}
