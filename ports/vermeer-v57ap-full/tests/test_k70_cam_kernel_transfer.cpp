// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile-only check against the actual IOBufferMemoryDescriptor and IFEPool.
// No request implementation, standalone entry point, or device command.
#define K70_CAMERA_KERNEL_CACHE 1
#include "K70CameraProbe.cpp"
#include "K70CameraWirePort.h"
struct RequiredOwner {
    bool held(unsigned);
    bool ownsWriter(unsigned);
    bool audit(unsigned);
};
struct RequiredCaptureGate {
    bool foreground(unsigned);bool cameraAccess(unsigned);
    bool exclusive(unsigned);bool worker(unsigned);
    bool inInterrupt();bool platformLocked();bool drained(unsigned);
};
namespace K70Imx {
namespace Memory {
using DeviceWire = WirePort<Slot2HW::IFEPool,RequiredOwner,RequiredCaptureGate,Arm64Lines>;
template struct WirePort<Slot2HW::IFEPool,RequiredOwner,RequiredCaptureGate,Arm64Lines>;
template struct Transfer<DeviceWire>;
// Externally visible to prevent removal from the object under -Oz.
extern "C" int k70_check_image_transfer_arm(void *ctx,const Mapped *m,bool cpu){
    return Transfer<DeviceWire>::sync(ctx,m,cpu);
}
extern "C" int k70_check_image_consumer_arm(void *ctx,const Mapped *m,const Completed *e){
    return Transfer<DeviceWire>::consume(ctx,m,e);
}
}
}
