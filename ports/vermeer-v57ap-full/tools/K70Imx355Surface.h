// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "K70Imx355Pixels.h"
#include <CoreVideo/CoreVideo.h>
#include <CoreMedia/CoreMedia.h>
namespace K70Imx {
// Only the serial camera worker may access a session. The provider must
// supply monotonic timestamps in the declared hardware clock domain.
struct SurfaceSession {
    unsigned epoch=0,lastSequence=0;
    uint64_t lastDma=0;
    int32_t ticksPerSecond=0;
    bool live=false;
    Calibration calibration={};
    bool open(unsigned gen,int32_t rate,const Calibration &cal);
    // On success returns a retained CVPixelBuffer and its physical SOF time.
    // The downstream consumer releases it after presentation or encoding.
    PixelError copy(const RawView &src,CVPixelBufferPoolRef pool,Scratch &scratch,
                    CVPixelBufferRef &image,CMTime &pts,FrameStats &stats,
                    CFDictionaryRef allocation=nullptr);
    void stop(){live=false;calibration={};}
};
}
