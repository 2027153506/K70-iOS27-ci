// SPDX-License-Identifier: BSD-2-Clause-Patent
// Publishes the native IOKit "AppleCamera" service matched by iOS 27 CMCapture.framework
// ("AppleCamera" -> "/System/Library/MediaCapture/ISP.mediacapture") and records K70
// real-hardware sensor chip IDs discovered by K70CameraProbe (WL2868C + CCI0/1/2).
#include <IOKit/IOService.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#if defined(K70_RX_LIVE)
#include <IOKit/IOUserClient.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include "K70CameraShm.h"
extern "C" {
void k70_cam_live_client_opened(void);
void k70_cam_live_client_closed(void);
int k70_cam_live_request_start(uint32_t slot);
void k70_cam_live_request_stop(void);
int k70_cam_live_acquire(uint64_t lastSeq, uint64_t out[9]);
void k70_cam_live_status(uint64_t out[5]);
IOBufferMemoryDescriptor *k70_cam_live_memory(uint32_t type);
}
#endif

extern "C" {
// [0] state (1 published; negative on failure), [1] postModLoad status, [2..3] reserved
volatile int32_t native_camera_service[4];
}

class AppleCamera : public IOService {
    OSDeclareDefaultStructors(AppleCamera)
public:
    bool startCamera() {
        setProperty("NativeSandboxGrantProcess", "cameracaptured,mediaserverd");
#if defined(K70_RX_LIVE)
        setProperty("IOUserClientClass", "AppleCameraUserClient");
#endif
        setProperty("K70CameraBoard", "vermeer-sm8550");
        setProperty("K70CameraPhase", "hw-probe+hal");
        if (IORegistryEntry *armIo = IORegistryEntry::fromPath("/arm-io", gIODTPlane)) {
            const uint32_t one = 1;
            setProperty("camera-front", (void *)&one, sizeof(one));
            setProperty("camera-rear", (void *)&one, sizeof(one));
            setProperty("device_type", (void *)"isp", 4);
            setName("isp", gIODTPlane);
            attachToParent(armIo, gIODTPlane);
            armIo->release();
        }
        registerService();
        return true;
    }

    void recordHwIds(uint32_t pmicId, uint32_t rearId, uint32_t frontId,
                     uint32_t ultraId, uint32_t macroId, uint32_t foundMask) {
        setProperty("K70CameraPmicId", pmicId, 32);
        setProperty("K70RearMainId", rearId, 32);
        setProperty("K70FrontId", frontId, 32);
        setProperty("K70UltraId", ultraId, 32);
        setProperty("K70MacroId", macroId, 32);
        setProperty("K70SensorsFoundMask", foundMask, 32);
    }
};
OSDefineMetaClassAndStructors(AppleCamera, IOService)

#if defined(K70_RX_LIVE)
class AppleCameraUserClient : public IOUserClient {
    OSDeclareDefaultStructors(AppleCameraUserClient)
public:
    bool start(IOService *provider) override {
        if (!OSDynamicCast(AppleCamera, provider) || !IOUserClient::start(provider)) return false;
        k70_cam_live_client_opened();
        return true;
    }
    IOReturn clientClose() override {
        k70_cam_live_client_closed();
        terminate();
        return kIOReturnSuccess;
    }
    IOReturn clientMemoryForType(UInt32 type, IOOptionBits *options, IOMemoryDescriptor **memory) override {
        IOBufferMemoryDescriptor *m = k70_cam_live_memory(type);
        if (!m) return kIOReturnBadArgument;
        *options = kIOMapReadOnly;
        *memory = m;
        return kIOReturnSuccess;
    }
    IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
                            IOExternalMethodDispatch *, OSObject *, void *) override {
        if (!args || args->structureInputSize || args->structureOutputSize) return kIOReturnBadArgument;
        switch (selector) {
            case K70_CAM_SEL_START_STREAM:
                if (args->scalarInputCount != 1) return kIOReturnBadArgument;
                {
                    int r = k70_cam_live_request_start((uint32_t)args->scalarInput[0]);
                    if (r == 0) return kIOReturnSuccess;
                    return r == -2 ? kIOReturnUnsupported : kIOReturnNotReady;
                }
            case K70_CAM_SEL_STOP_STREAM:
                if (args->scalarInputCount != 0) return kIOReturnBadArgument;
                k70_cam_live_request_stop();
                return kIOReturnSuccess;
            case K70_CAM_SEL_ACQUIRE_FRAME:
                if (args->scalarInputCount != 1 || args->scalarOutputCount < 9) return kIOReturnBadArgument;
                {
                    int r = k70_cam_live_acquire(args->scalarInput[0], args->scalarOutput);
                    args->scalarOutputCount = 9;
                    if (r == 0) return kIOReturnSuccess;
                    if (r == 1) return kIOReturnStillOpen;
                    if (r == -1) return kIOReturnNoMedia;
                    return kIOReturnNotReady;
                }
            case K70_CAM_SEL_GET_STATUS:
                if (args->scalarInputCount != 0 || args->scalarOutputCount < 5) return kIOReturnBadArgument;
                k70_cam_live_status(args->scalarOutput);
                args->scalarOutputCount = 5;
                return kIOReturnSuccess;
            default:
                return kIOReturnUnsupported;
        }
    }
};
OSDefineMetaClassAndStructors(AppleCameraUserClient, IOUserClient)
#endif

static AppleCamera *gK70CameraSvc = nullptr;

extern "C" void fuxi_camera_service_start(void) {
    AppleCamera *cam = OSTypeAlloc(AppleCamera);
    if (!cam || !cam->init() || !cam->attach(IOService::getPlatform())) {
        if (cam) cam->release();
        native_camera_service[0] = -1;
        IOLog("[k70-camera] AppleCamera attach failed\n");
        return;
    }
    if (!cam->start(IOService::getPlatform()) || !cam->startCamera()) {
        native_camera_service[0] = -2;
        cam->detach(IOService::getPlatform());
        cam->release();
        IOLog("[k70-camera] AppleCamera start failed\n");
        return;
    }
    gK70CameraSvc = cam;
    native_camera_service[0] = 1;
    IOLog("[k70-camera] AppleCamera service published\n");
}

extern "C" void k70_camera_service_record_hw(uint32_t pmicId, uint32_t rearId, uint32_t frontId,
                                             uint32_t ultraId, uint32_t macroId, uint32_t foundMask) {
    if (gK70CameraSvc) {
        gK70CameraSvc->recordHwIds(pmicId, rearId, frontId, ultraId, macroId, foundMask);
    }
}
