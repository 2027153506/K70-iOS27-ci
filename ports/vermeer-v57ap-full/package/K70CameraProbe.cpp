// SPDX-License-Identifier: BSD-2-Clause-Patent
// Real hardware probe for Redmi K70 (vermeer / SM8550) camera subsystem + AppleCamera HAL service.
// Live-device verified hardware topology (SOURCE_LIVE_DEVICE + SOURCE_LIVE_DTB):
//   - External Camera PMIC LDO: WL2868C / FAN53870 @ qupv3_hub_i2c3 (0x98c000), slave 0x2f (DT client 0x35),
//     enable GPIO 126, I2C pins GPIO 22/23 (func 1 = i2chub0_se3), GCC 0x52008 bits 7/8/13.
//   - SM8550 CAMCC @ 0xade0000 (titan_top_gdsc 0x14058), Titan CCI0 @ 0xac15000, CCI1 @ 0xac16000, CCI2 @ 0xac17000.
//   - Candidate modules only, pending exact CCI reads:
//       Slot 0 Rear Main:      vermeer_ofilm_ovx8000_wide_i  (CCI0 M0 GPIO 110/111, 7b=0x10, reg 0x300a -> 0x5650, MCLK2=GPIO 102, RST2=GPIO 118)
//       Slot 1 Front Selfie:   vermeer_aac_ov16a1q_front     (CCI2 M0 GPIO 74/75,   7b=0x10, reg 0x300a -> 0x5616, MCLK0=GPIO 100, RST4=GPIO 120)
//       Slot 2 Rear Ultrawide: vermeer_ofilm_imx355_ultra    (CCI0 M1 GPIO 112/113, 7b=0x1a, reg 0x0016 -> 0x0355, MCLK1=GPIO 101, RST1=GPIO 117)
//       Slot 3 Rear Macro:     vermeer_ofilm_gc02m1_macro    (CCI1 M0 GPIO 114/115, 7b=0x37, reg 0x00f0 -> 0x02e0, MCLK3=GPIO 103, RST3=GPIO 119)
//   - Modes 2..5 are PMIC reads. The active diagnostic is separately
//     restricted to a nonpersistent, timed test and one physical slot.
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOService.h>
#include <kern/debug.h>
#include <kern/thread.h>
#include <libkern/OSKextLib.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include <stdint.h>
#include <string.h>
#include "AppsSmmuLock.h"
#if defined(K70_RX_PM)
#if !defined(K70_IRIS_REPLY) || !((defined(K70_RX_PATH) && defined(K70_RX_BIND) && K70_RX_JOIN==5) || (defined(K70_METADATA_ONLY) && K70_RX_JOIN==6 && !defined(K70_RX_BIND)))
#error "An Iris hold requires the mapped, powered standby profile"
#endif
#include "QcomIrisDevice.h"
#include "K70CameraMediaRef.h"
#endif
#include "K70PmicId.h"
#include "K70Imx355Cci.h"
#include <kern/clock.h>
#include "QcomRpmh.h"
#include "BootResetCore.h"
#include "K70Imx355Survey.h"
#include "K70Imx355Vote.h"
#include "K70Imx355Power.h"
#include "K70Imx355Clocks.h"
#include "K70Imx355Master.h"
// A regular build has no energized camera mode. The dedicated build
// selects exactly one timed diagnostic, in addition to read-only modes.
#ifndef K70_IMX_TEST
#define K70_IMX_TEST 0
#endif
#if K70_IMX_TEST && (K70_IMX_TEST < 6 || K70_IMX_TEST > 23)
#error Unsupported camera diagnostic
#endif
#if (K70_IMX_TEST==16 || K70_IMX_TEST==17 || K70_IMX_TEST==19) != (K70_AUX_SLOT!=2)
#error Alternate ports require a dedicated image
#endif
#if K70_IMX_TEST==19 || (K70_IMX_TEST==17 && K70_AUX_SLOT==1)
#include "K70CameraFrontReset.h"
#endif
#if defined(K70_WIDE_SELECT)
#if K70_AUX_SLOT!=0 || !((K70_WIDE_SELECT==1 && K70_IMX_TEST==16) || (K70_WIDE_SELECT==2 && K70_IMX_TEST==17))
#error Unsupported L1C trial
#endif
#include "K70CameraWideDigital.h"
#endif
#if K70_IMX_TEST==17
#if K70_AUX_SLOT==0 && defined(K70_WIDE_SELECT) && K70_WIDE_SELECT==2
#include "K70CameraWidePower.h"
#elif K70_AUX_SLOT==1 || K70_AUX_SLOT==3
#include "K70CameraAuxPower.h"
#else
#error Supply profile does not match slot
#endif
#endif
#if K70_IMX_TEST==18
#include "K70CameraArc.h"
#elif K70_IMX_TEST==20 || K70_IMX_TEST==21
#include "K70CameraCorner.h"
#if K70_IMX_TEST==21
#if !defined(K70_CAM_PLL) || (K70_CAM_PLL!=0 && K70_CAM_PLL!=3)
#error Select one qualified camera clock source
#endif
#include "K70CameraPll.h"
extern "C" volatile int32_t native_video_stats[24];
#endif
#endif
#if K70_IMX_TEST==23
#if !defined(K70_SUPPLY_STAGE) || K70_SUPPLY_STAGE<1 || K70_SUPPLY_STAGE>11
#error "select a scoped PMIC observation"
#endif
#include "K70CameraSupplies.h"
#if K70_SUPPLY_STAGE>=4
#include "K70CameraMedia.h"
extern "C" volatile int32_t native_video_stats[24];
#if K70_SUPPLY_STAGE>=5
#include "K70CameraWake.h"
#if K70_SUPPLY_STAGE==8 || K70_SUPPLY_STAGE==10 || K70_SUPPLY_STAGE==11
#include "K70CameraTimer.h"
#endif
#if K70_SUPPLY_STAGE==9 || K70_SUPPLY_STAGE==10 || K70_SUPPLY_STAGE==11
#include "K70Imx355Island.h"
#endif
#if K70_SUPPLY_STAGE==11
#include "K70CameraDual.h"
#if defined(K70_RX_JOIN)
#if (K70_RX_JOIN<1 || K70_RX_JOIN>6) || K70_SUPPLY_STAGE!=11
#error Unknown camera receive clock test
#endif
#include "K70CameraRxJoin.h"
#include "K70CameraPacket.h"
#if K70_RX_JOIN>=2
#include "K70CameraDphyActive.h"
#if K70_RX_JOIN==3 || K70_RX_JOIN>=5
#define K70_RX_IMAGER 1
#include "K70CameraGuard.h"
#endif
#if K70_RX_JOIN>=4
#include "K70CameraHeaderPort.h"
#if K70_RX_JOIN==6
#if !defined(K70_IRIS_REPLY) || !defined(K70_METADATA_ONLY)
#error Sensor control requires a dedicated receiver-only build
#endif
#include "K70CameraPulse.h"
#endif
#endif
#endif
#endif
#endif
#include "K70CameraPll.h"
extern "C" uint32_t k70_iris_confirmed_votes;
#endif
#endif
#endif
#if K70_IMX_TEST==22
#if !defined(K70_PHY_STAGE) || K70_PHY_STAGE<1 || K70_PHY_STAGE>10
#error "Unqualified PHY test"
#endif
#include "K70CameraPhy.h"
#if K70_PHY_STAGE>=7
#include "K70CameraSettle.h"
#if K70_PHY_STAGE==10
#include "K70CameraLaneTrial.h"
#elif K70_PHY_STAGE==9
#include "K70CameraDphyPlan.h"
#endif
#endif
#endif
#if defined(K70_RX_BIND)
#include "K70CameraBound.h"
#if K70_RX_BIND!=1 || K70_IMX_TEST!=23 || K70_SUPPLY_STAGE!=11 || K70_RX_JOIN!=5 || K70_IRIS_REPLY!=1
#error "Mapped standby requires the powered receiver and video reply verification"
#endif
#if K70_BANK_SURVEY!=7 || K70_BUFFER_PROOF!=1 || defined(K70_DRY_JOIN) || defined(K70_METADATA_ONLY)
#error "Mapped standby has no sensor start or writer"
#endif
#if defined(K70_IFE_PROFILE) && !defined(K70_RX_PATH)
#error Profile must explicitly select powered standby
#endif
#endif
#if defined(K70_RX_PATH)
#if K70_RX_PATH!=1 || K70_RX_BIND!=1 || K70_PARKED_SPI!=1 || K70_IFE_PROFILE!=13 || defined(K70_RDI_METER)
#error Powered standby permits only the disabled path and previously reviewed masked interrupts
#endif
#endif
#if (K70_IMX_TEST >= 12 && K70_IMX_TEST <=15) || K70_IMX_TEST==22 || defined(K70_RX_BIND)
#include "K70Imx355Front.h"
#include "Sm8550AppsSmmu.h"
#endif
#if K70_IMX_TEST == 13 || K70_IMX_TEST == 14 || defined(K70_RX_BIND)
#include <IOKit/IOBufferMemoryDescriptor.h>
#include "K70Imx355Memory.h"
#endif
#if K70_IMX_TEST == 14 || defined(K70_RX_BIND)
#include "K70Imx355Domain.h"
#if !defined(K70_BANK_SURVEY) || (K70_BANK_SURVEY < 1 || K70_BANK_SURVEY > 7)
#error "Only scoped IFE context diagnostics may run"
#endif
#if K70_BANK_SURVEY>=6
#include "K70CameraContext.h"
#endif
#if K70_BANK_SURVEY==7
#include "K70CameraRoute.h"
#if defined(K70_BUFFER_PROOF)
#include "K70CameraBuffers.h"
#if defined(K70_RX_CACHE)
#if !defined(K70_RX_DEFER) || !defined(K70_CAMERA_KERNEL_CACHE)
#error "cache transition requires the verified deferred edge and real kernel cache primitives"
#endif
#include "K70CameraDmaWindow.h"
#if defined(K70_RX_WMCTL)
#include "K70CameraWmGate.h"
#endif
#endif
#endif
#endif
#if K70_BANK_SURVEY>=4
#include "K70CameraReservation.h"
#endif
#if K70_BANK_SURVEY>=3
extern "C" { volatile uint32_t k70_ife_last_op; }
#endif
extern "C" int armcpu_spi_attach(uint32_t,bool,void(*)(void*),void*,uint32_t*,uint64_t*);
extern "C" int armcpu_spi_mask(uint32_t,bool);
#endif
#if defined(K70_RDI_METER) && (K70_RDI_METER!=1 || !defined(K70_PARKED_SPI))
#error Meter comparison requires both receiver interrupts parked
#endif
#if defined(K70_PARKED_SPI) && (K70_PARKED_SPI!=1 || (!defined(K70_DRY_JOIN) && !defined(K70_RX_PATH)))
#error Masked receivers require the mapped inactive diagnostic
#endif
#if defined(K70_DRY_JOIN) && (K70_DRY_JOIN!=1 || K70_IMX_TEST!=14 || K70_BANK_SURVEY!=7 || K70_BUFFER_PROOF!=1 || K70_IFE_PROFILE!=13)
#error The mapped receiver must use the isolated no-source arm and verified physical ranges
#endif
#if K70_IMX_TEST == 15 || defined(K70_DRY_JOIN) || defined(K70_RX_PATH)
#if K70_IFE_PROFILE < 1 || K70_IFE_PROFILE > 13
#error No unqualified IFE profile
#endif
#include "K70Imx355Island.h"
#if K70_IFE_PROFILE==3
#include "K70CameraWriter.h"
#elif K70_IFE_PROFILE>=4
#include "K70CameraPhy.h"
#if K70_IFE_PROFILE>=6
#include "K70CameraCsid.h"
#if K70_IFE_PROFILE>=8
#include "K70CameraLink.h"
#if K70_IFE_PROFILE>=12
#include "K70CameraPrepare.h"
#if K70_IFE_PROFILE==13
#include "K70CameraRdiArm.h"
#if defined(K70_RX_LATCH)
#if !defined(K70_RX_PM) || !defined(K70_RX_BIND) || !defined(K70_RX_PATH) || K70_RX_JOIN!=5 || defined(K70_METADATA_ONLY)
#error "RDI0 control without a mapped standby camera"
#endif
#include "K70CameraPathLatch.h"
#endif
#if defined(K70_RX_DEFER)
#if !defined(K70_RX_LATCH) || !defined(K70_PARKED_SPI) || !defined(K70_IRIS_REPLY)
#error "no deferred IRQ without the checked IMX355 standby profile"
#endif
#include "K70CameraDeferred.h"
extern "C" int armcpu_spi_deferred(uint32_t,uint32_t,void(*)(void*),void*,uint32_t*);
#endif
#include "K70CameraSignal.h"
#if defined(K70_PARKED_SPI)
#include "K70CameraIrqPort.h"
#if defined(K70_RX_STREAMIRQ)
#if !defined(K70_RX_WMCTL) || !defined(K70_RX_CACHE)
#error "exclusive IRQ requires scoped writer and wired buffer handoff"
#endif
#include "K70CameraStreamIrq.h"
#if defined(K70_RX_CAPTURE)
#if K70_RX_JOIN!=5 || !defined(K70_RX_BIND) || defined(K70_METADATA_ONLY)
#error "dedicated isolated DMA diagnostic only"
#endif
#include "K70CameraPulse.h"
#include "K70CameraStreamStats.h"
#include "K70CameraFrontAck.h"
#if defined(K70_RX_BURST) || defined(K70_RX_LIVE)
#include "K70CameraBurst.h"
#if defined(K70_RX_LIVE)
#include <IOKit/IOLocks.h>
#include "K70CameraShm.h"
extern "C" void k70_video_hw_selftest(void);
#endif
#else
#include "K70CameraCapture.h"
#include "K70CameraArrival.h"
#include "K70CameraDuo.h"
#include "K70CameraBlank.h"
#include "K70CameraMargin.h"
#endif
#endif
#endif
#if defined(K70_RDI_METER)
#include "K70CameraMeter.h"
#endif
extern "C" int armcpu_spi_attach_masked(uint32_t,bool,void(*)(void*),void*,uint32_t*,uint64_t*);
extern "C" int armcpu_spi_check_masked(uint32_t,void(*)(void*),void*);
#endif
extern "C" int armcpu_spi_attach(uint32_t,bool,void(*)(void*),void*,uint32_t*,uint64_t*);
extern "C" int armcpu_spi_mask(uint32_t,bool);
#endif
#elif K70_IFE_PROFILE==11
#include "K70CameraIngress.h"
#elif K70_IFE_PROFILE>=9
#include "K70CameraSignal.h"
extern "C" int armcpu_spi_attach(uint32_t,bool,void(*)(void*),void*,uint32_t*,uint64_t*);
extern "C" int armcpu_spi_mask(uint32_t,bool);
#endif
#endif
#elif K70_IFE_PROFILE==5
#include "K70Imx355Rdi.h"
#endif
#endif
#endif
#if K70_IMX_TEST == 9 || defined(K70_RX_IMAGER)
#include "K70Imx355Standby.h"
#endif

extern kmod_info_t g_kernel_kmod_info;

extern "C" {
void fuxi_camera_service_static_init(void) __asm__("__GLOBAL__sub_I_K70CameraService.cpp");
void fuxi_camera_service_start(void);
void k70_camera_service_record_hw(uint32_t pmicId, uint32_t rearId, uint32_t frontId,
                                  uint32_t ultraId, uint32_t macroId, uint32_t foundMask);
void k70_fingerprint_hw_probe(void);
void k70_sensor_probe_start(void);
void k70_fp_dump_status(void);
void k70_sensors_dump_status(void);

extern volatile int32_t native_camera_service[4];
extern volatile int32_t native_audio_stats[16];
extern volatile int native_camera_hal_stage;
extern volatile int native_camera_hal_status;

// [0] hw_stage (0 init, 1 disabled, 2 pmic_ok, 3 camcc_cci_ok, 4 sensors_probed, <0 err)
// [1] pmic_id (id0 | id1<<8), [2] cci0_ver, [3] cci1_ver, [4] cci2_ver,
// [5] found_mask (bit0=ovx8000, bit1=ov16a1q, bit2=imx355, bit3=gc02m1),
// [6] rear_id, [7] front_id, [8] ultra_id, [9] macro_id, [10] pmic_i2c_err, [11] cci_err
volatile int32_t k70_cam_stats[12];
}

#include "K70CameraTrace.h"
namespace {

constexpr uint64_t kGccPa    = 0x00100000ULL;
constexpr uint64_t kHubSe3Pa = 0x0098c000ULL;
constexpr uint64_t kCci0Pa   = 0x0ac15000ULL;
constexpr uint64_t kCci1Pa   = 0x0ac16000ULL;
constexpr uint64_t kCci2Pa   = 0x0ac17000ULL;
constexpr uint64_t kCamCcPa  = 0x0ade0000ULL;
constexpr uint64_t kTlmmPa      = 0x0f100000ULL;
constexpr uint64_t kAppsRscDrv2 = 0x17a20000ULL;
constexpr uint32_t kTcsOffset   = 0xd00u;
constexpr uint64_t kCmdDbPa     = 0x81c60000ULL;
constexpr uint32_t kCmdDbSz     = 0x20000u;
constexpr unsigned kOwnedTcs    = 2u;
constexpr uint32_t kVrmVoltage  = 0x0u, kVrmEnable = 0x4u, kVrmMode = 0x8u, kVrmModeHpm = 7u;
constexpr uint32_t kLevelNominal = 256u;

// GENI I2C 400 kHz from 19.2 MHz (matches K70AudioProbe.cpp / i2c-qcom-geni.c)
constexpr uint32_t kSclCounters = (5u << 20) | (11u << 10) | 22u;
constexpr uint32_t kClkCfg      = (2u << 4) | 1u;

// Qualcomm Titan CCI registers (mainline drivers/i2c/busses/i2c-qcom-cci.c)
constexpr uint32_t CCI_HW_VERSION        = 0x000u;
constexpr uint32_t CCI_RESET_CMD         = 0x004u;
constexpr uint32_t CCI_RESET_CMD_MASK    = 0x0f73f3f7u;
constexpr uint32_t CCI_QUEUE_START       = 0x008u;
constexpr uint32_t CCI_IRQ_GLOBAL_CLEAR  = 0xc00u;
constexpr uint32_t CCI_IRQ_MASK_0        = 0xc04u;
constexpr uint32_t CCI_IRQ_CLEAR_0       = 0xc08u;
constexpr uint32_t CCI_IRQ_STATUS_0      = 0xc0cu;
constexpr uint32_t CCI_IRQ_M0_RD_DONE    = (1u << 0);
constexpr uint32_t CCI_IRQ_M0_Q0_REPORT  = (1u << 4);
constexpr uint32_t CCI_IRQ_M1_RD_DONE    = (1u << 12);
constexpr uint32_t CCI_IRQ_M1_Q0_REPORT  = (1u << 16);
constexpr uint32_t CCI_IRQ_RST_DONE_ACK  = (1u << 24);
constexpr uint32_t CCI_IRQ_M0_ERROR      = 0x18000ee6u;
constexpr uint32_t CCI_IRQ_M1_ERROR      = 0x60ee6000u;

constexpr uint32_t CCI_I2C_SET_PARAM     = 1u;
constexpr uint32_t CCI_I2C_REPORT        = 8u;
constexpr uint32_t CCI_I2C_WRITE         = 9u;
constexpr uint32_t CCI_I2C_READ          = 10u;
constexpr uint32_t CCI_I2C_REPORT_IRQ_EN = (1u << 8);

struct Map {
    IOMemoryDescriptor *md = nullptr;
    IOMemoryMap *mm = nullptr;
    uintptr_t va = 0;
    bool open(uint64_t pa, uint32_t sz, IOOptionBits opt = kIOMapInhibitCache) {
        md = IOMemoryDescriptor::withPhysicalAddress(pa, sz, kIODirectionInOut);
        mm = md ? md->map(opt) : nullptr;
        if (!mm) { close(); return false; }
        va = mm->getVirtualAddress();
        return true;
    }
    void close() {
        if (mm) { mm->release(); mm = nullptr; }
        if (md) { md->release(); md = nullptr; }
        va = 0;
    }
    ~Map() { close(); }
};

inline uint32_t rd32(uintptr_t base, uint32_t off) {
    const uint32_t v = *reinterpret_cast<volatile uint32_t *>(base + off);
    __asm__ volatile("dsb ld" ::: "memory");
    return v;
}
inline void wr32(uintptr_t base, uint32_t off, uint32_t v) {
    *reinterpret_cast<volatile uint32_t *>(base + off) = v;
    __asm__ volatile("dsb st" ::: "memory");
}

uint32_t geniRd(void *ctx, uint32_t reg) { return rd32(reinterpret_cast<uintptr_t>(ctx), reg); }
void geniWr(void *ctx, uint32_t reg, uint32_t val) { wr32(reinterpret_cast<uintptr_t>(ctx), reg, val); }

extern "C" bool sm8550_gcc_update32(volatile uint32_t *,uint32_t,uint32_t);
static uint32_t owner;
static uint64_t timeUs() {
    uint64_t ns=0; absolutetime_to_nanoseconds(mach_absolute_time(),&ns);return ns/1000;
}
static K70Pmic::ReadSet boardReads;
static unsigned boardPublished;
static void printBoardReadback(){
    if(!__atomic_load_n(&boardPublished,__ATOMIC_ACQUIRE))return;
    for(unsigned j=0;j<2;j++){
        const auto *b=boardReads.value[j];const auto *u=boardReads.us[j];
        printf("[k70-board-raw] pass=%u regs=14,3,4,5,6,7,8,9,14 bytes=%u,%u,%u,%u,%u,%u,%u,%u,%u us=%u,%u,%u,%u,%u,%u,%u,%u,%u\n",
            j,b[0],b[1],b[2],b[3],b[4],b[5],b[6],b[7],b[8],
            u[0],u[1],u[2],u[3],u[4],u[5],u[6],u[7],u[8]);
    }
}
struct HubI2c {
    Map pins[3],se,vote,rcg,ahb;
    uint32_t cfg[3]={},io[3]={},saved[24]={},voteOwn=0,oldRcg=0;
    unsigned pinCount=0,regCount=0,writes=0;
    bool held=false,rcgSet=false,cmdBad=false;
    GeniI2c bus={};
    static unsigned reg(unsigned i) {
        static const uint32_t offsets[]={
            0x028,0x024,0xe18,0x07c,GENI_CLK_CFG,GENI_SCL_COUNTERS,
            GENI_DMA_MODE,GENI_TX_PACK0,GENI_TX_PACK1,GENI_RX_PACK0,GENI_RX_PACK1,
            GENI_BYTE_GRAN,GENI_TX_WATERMARK,GENI_M_IRQ_EN,GENI_SE_IRQ_EN,
            GENI_TX_LEN,GENI_RX_LEN};
        return i<sizeof(offsets)/sizeof(*offsets)?offsets[i]:~0u;
    }
    bool updateClock(uint32_t value) {
        wr32(rcg.va,0x60,value);wr32(rcg.va,0x5c,1);
        for (unsigned i=0;i<500;i++) {
            if (!(rd32(rcg.va,0x5c)&1)) return rd32(rcg.va,0x60)==value;
            IODelay(10);
        }
        return false;
    }
    bool pin(unsigned i,unsigned gpio,uint32_t ctl,int out) {
        uintptr_t p=pins[i].va;
        if (out>=0) wr32(p,4,(unsigned)out<<1);
        wr32(p,0,ctl);
        if (out>=0) IOSleep(25);
        unsigned c=rd32(p,0),v=rd32(p,4);
        printf("[k70-cam-pin] gpio=%u original=0x%x/0x%x ctl=0x%x io=0x%x out=%d t_us=%llu\n",
               gpio,cfg[i],io[i],c,v,out,timeUs());
        return (c&0x3ff)==ctl && (out<0 || (int)((v>>1)&1)==out);
    }
    bool init() {
        // SE3 and EN belong only to this profile. Refuse an active GPIO, mux or eGPIO owner.
        if (__atomic_exchange_n(&owner,1u,__ATOMIC_ACQ_REL)) return false;
        held=true;
        static const unsigned gpios[]={126,22,23};
        for (unsigned i=0;i<3;i++) {
            if (!pins[i].open(kTlmmPa+gpios[i]*0x1000ULL,0x1000)) return false;
            cfg[i]=rd32(pins[i].va,0);io[i]=rd32(pins[i].va,4);
            if ((cfg[i]&0x1a3c) || (rd32(pins[i].va,8)&1)) {
                printf("[k70-cam-pmic] busy gpio=%u ctl=0x%x\n",gpios[i],cfg[i]);return false;
            }
        }
        if (!vote.open(kGccPa+0x52000,4096) || !rcg.open(kGccPa+0x17000,4096)
            || !ahb.open(kGccPa+0x23000,4096) || !se.open(kHubSe3Pa,0x4000)) return false;
        constexpr uint32_t bits=(1u<<7)|(1u<<8)|(1u<<13);
        uint32_t previous=rd32(vote.va,8);
        if ((previous&(1u<<13)) || (rd32(rcg.va,0x5c)&1)) return false;
        oldRcg=rd32(rcg.va,0x60);rcgSet=true;
        if (!updateClock(0)) return false;
        voteOwn=bits&~previous;
        if (!sm8550_gcc_update32(reinterpret_cast<volatile uint32_t *>(vote.va+8),0,voteOwn)) return false;
        auto running=[](unsigned v){return !(v&0x80000000u) || (v&2);};
        unsigned tries=0;
        while (!(running(rd32(ahb.va,0x140)) && running(rd32(ahb.va,0x144)) && running(rd32(rcg.va,0x58)))) {
            if (++tries>=2000) return false;
            IODelay(10);
        }
        unsigned fw=rd32(se.va,GENI_FW_REVISION),status=rd32(se.va,0x40);
        printf("[k70-cam-pmic] fw=0x%x status=0x%x vote=0x%x\n",fw,status,previous);
        if (((fw>>8)&255)!=GENI_PROTO_I2C || (rd32(se.va,GENI_IF_DISABLE)&1)
            || (status&0x1001) || (rd32(se.va,GENI_RX_FIFO_STATUS)&0x1ffffffu)
            || (rd32(se.va,0x800)&0xffff) || (rd32(se.va,GENI_M_IRQ_STATUS)&GENI_M_ERRORS)) return false;
        pinCount=1;
        if (!pin(0,126,0x201,0) || !pin(0,126,0x200,1)) return false;
        pinCount=2;if (!pin(1,22,7,-1)) return false;
        pinCount=3;if (!pin(2,23,7,-1)) return false;
        while (reg(regCount)!=~0u) {saved[regCount]=rd32(se.va,reg(regCount));++regCount;}
        wr32(se.va,0x028,saved[0]|0x7f);wr32(se.va,0x024,0x7f);
        wr32(se.va,0x020,1);wr32(se.va,0xe18,0);wr32(se.va,0x7c,0);
        wr32(se.va,GENI_CLK_CFG,kClkCfg);wr32(se.va,GENI_SCL_COUNTERS,kSclCounters);
        GeniIo ops={geniRd,geniWr,reinterpret_cast<void *>(se.va)};
        return !K70Pmic::prepare(bus,ops) && rd32(se.va,GENI_CLK_CFG)==kClkCfg
            && rd32(se.va,GENI_SCL_COUNTERS)==kSclCounters && !(rd32(se.va,GENI_DMA_MODE)&1);
    }
    unsigned survey=0;
    bool readReg(unsigned pair,uint8_t index,uint8_t *out) {
        uint64_t start=timeUs();
        if(survey) {
            if(!held || cmdBad || bus.address!=K70Pmic::Address ||
               (survey==K70Pmic::BoardSurvey ? !K70Pmic::boardRegister(index) :
                (survey!=K70Pmic::RailSurvey || (index!=0x04 && index!=0x05 && index!=0x0e))) ||
               geni_i2c_start_read(&bus,index))return false;
        } else if (K70Pmic::pointer(bus,index)) return false;
        bool timeout=false;
        for (unsigned stage=0;stage<3;stage++) {
            for (unsigned i=0;i<1000;++i) {
                uint32_t irq=rd32(se.va,GENI_M_IRQ_STATUS);
                if (!irq) {IODelay(20);continue;}
                // Capture before write-one-to-clear and before the state machine advances.
                uint32_t phase=bus.phase,cmd=rd32(se.va,GENI_M_CMD0),gp=rd32(se.va,0x910),ios=rd32(se.va,0x908);
                wr32(se.va,GENI_M_IRQ_CLEAR,irq);
                int r=geni_i2c_event(&bus,irq);
                if (r==GeniPending) {IODelay(20);continue;}
                bool ok=r==GeniDone && !timeout && phase==GeniReadDone && bus.rx_length==1;
                if (ok) *out=bus.data;
                uint64_t elapsed=timeUs()-start;
                if(ok && survey==K70Pmic::BoardSurvey){
                    // Log successful board reads only outside the tight GENI
                    // transaction sequence. Errors retain their full IRQ dump.
                    return boardReads.append(pair,index,*out,elapsed);
                }
                printf("[k70-cam-id] pair=%u addr7=0x%x reg=%u phase=%u cmd=0x%x irq=0x%x gp_len=%u ios=0x%x rc=%d byte=0x%02x reason=%s us=%llu\n",
                       pair,bus.address,index,phase,cmd,irq,gp,ios,ok?0:-1,ok?*out:0,
                       ok?"ok":timeout?"timeout":K70Pmic::reason(irq,gp,phase),elapsed);
                return ok;
            }
            timeout=true;
            printf("[k70-cam-timeout] pair=%u addr7=0x%x reg=%u phase=%u cmd=0x%x irq=0x%x gp_len=%u ios=0x%x us=%llu\n",
                   pair,bus.address,index,bus.phase,rd32(se.va,GENI_M_CMD0),rd32(se.va,GENI_M_IRQ_STATUS),
                   rd32(se.va,0x910),rd32(se.va,0x908),timeUs()-start);
            if (geni_i2c_timeout(&bus)!=GeniPending) break;
        }
        cmdBad=true;return false;
    }
    bool cleanup() {
        bool ok=held && !cmdBad;
        if (regCount && (rd32(se.va,0x40)&0x1001)) ok=false;
        while(regCount) {
            unsigned i=--regCount;wr32(se.va,reg(i),saved[i]);
            if (rd32(se.va,reg(i))!=saved[i]) ok=false;
        }
        while(pinCount) {
            unsigned i=--pinCount;uintptr_t v=pins[i].va;
            wr32(v,0,cfg[i]);if (!i) wr32(v,4,io[i]&2);
            if(rd32(v,0)!=cfg[i] || ((rd32(v,4)^io[i])&2)) ok=false;
        }
        if (voteOwn && !sm8550_gcc_update32(reinterpret_cast<volatile uint32_t *>(vote.va+8),voteOwn,0)) ok=false;
        if (rcgSet && !updateClock(oldRcg)) ok=false;
        if (held) __atomic_store_n(&owner,0u,__ATOMIC_RELEASE);
        return ok;
    }
};
static bool boardSnapshot(HubI2c &pmic,unsigned pairs,const uint8_t *id) {
    // Two complete passes. No data-write transactions. Do not read a channel
    // when it may belong to a running client. Leave all voltage votes alone.
    uint8_t samples[2][9]={};
    constexpr uint8_t indices[]={14,3,4,5,6,7,8,9,14};
    pmic.survey=K70Pmic::BoardSurvey;
    for(unsigned p=0;p<2;p++) {
        for(unsigned j=0;j<9;j++) {
            if(!K70Pmic::boardAllowed(pairs,id[0],id[1],indices[j]) ||
               !pmic.readReg(2+9*p+j,indices[j],&samples[p][j]))return false;
            if((j==0 || j==8) && (samples[p][j]&0x7f))return false;
        }
        if(samples[p][0]!=samples[p][8])return false;
    }
    if(memcmp(samples[0],samples[1],9) || pmic.writes)return false;
    for(unsigned c=1;c<=7;c++)
        printf("[k70-cam-config] ch=%u code=0x%x setting_mv=%u enable=0x%x loaded=0\n",
            c,samples[0][c],K70Pmic::codeMv(c,samples[0][c]),samples[0][0]);
    return true;
}
void probePmic(unsigned mode) {
    bool survey=mode!=K70Pmic::IdOnly;
    bool looked=false;
    HubI2c pmic;
    uint8_t id[2]={};unsigned pairs=0;
    bool initialized=pmic.init();
    if (initialized) for (unsigned i=0;i<2;++i) {
        if (!pmic.readReg(i,0,&id[0]) || !pmic.readReg(i,1,&id[1])) {++k70_cam_stats[10];break;}
        if (id[0]!=0x82 || id[1]!=0x33) break;
        ++pairs;
    }
    if(mode==K70Pmic::BoardSurvey && pairs==2 && !pmic.writes) {
        looked=boardSnapshot(pmic,pairs,id);
        if(!looked)++k70_cam_stats[10];
    } else if(mode==K70Pmic::RailSurvey && pairs==2 && pmic.writes==0) {
        constexpr uint8_t indices[]={0x0e,0x04,0x05,0x0e};
        uint8_t b[4]={};unsigned count=0;
        pmic.survey=K70Pmic::RailSurvey;
        for(unsigned j=0;j<4;j++){
            if(!K70Pmic::surveyAllowed(pairs,id[0],id[1],indices[j]) ||
               !pmic.readReg(2+j,indices[j],&b[j])){++k70_cam_stats[10];break;}
            ++count;
        }
        // No inferred tolerance, no vote, no LDO writes and no capture.
        printf("[k70-imx355] survey=%u stable=%d en0=0x%x l2=0x%x l3=0x%x en1=0x%x power=0 frames=0\n",
            count,count==4 && b[0]==b[3],b[0],b[1],b[2],b[3]);
    }
    bool clean=pmic.cleanup();
    if(mode==K70Pmic::BoardSurvey && looked && clean && boardReads.verified() && !pmic.writes){
        __atomic_store_n(&boardPublished,1u,__ATOMIC_RELEASE);
        printBoardReadback();
    }else if(mode==K70Pmic::BoardSurvey)looked=false;
    bool match=K70Pmic::identity(pairs,id[0],id[1],clean,pmic.writes);
    k70_cam_stats[0]=match?2:-1;
    if (match) k70_cam_stats[1]=id[0]|(id[1]<<8);
    if(mode==K70Pmic::BoardSurvey) {
        printf("[k70-cam-board] pairs=%u id_ok=%d config_ok=%d ldo_writes=%u cleanup=%d power=0 frames=0\n",
               pairs,match,looked && clean,pmic.writes,clean);
        return;
    }
    if(survey) {
        printf("[k70-imx355] pairs=%u id_ok=%d ldo_writes=%u cleanup=%d\n",pairs,match,pmic.writes,clean);
        return;
    }
    printf("[k70-cam-pmic] mode=id_only addr7=0x%x init=%d pairs=%u match=%d ldo_writes=%u cleanup=%d\n",
           K70Pmic::Address,initialized,pairs,match,pmic.writes,clean);
}

// Bind only after a checked, single-master resource lease. No automatic global reset on error.
static K70Imx::CciResult imxCciRead(void *ctx,unsigned ctrl,unsigned master,unsigned addr,unsigned reg) {
    return static_cast<K70Imx::CciIdQueue *>(ctx)->run(ctrl,master,addr,reg);
}

#include "K70Imx355Board.inc"

void k70M6HwThread(void *, wait_result_t) {
    thread_set_thread_name(current_thread(), "k70-m6-hw");
    // Wait for audio init (uses RPMh TCS 2 around t=14s) so TCS 2 has zero contention.
    for (int i = 0; i < 200; ++i) {
        if (native_audio_stats[0] >= 50 || i >= 160) break;
        IOSleep(100);
    }
    IOSleep(2000);

    unsigned camEn=0;
    PE_parse_boot_argn("camera",&camEn,sizeof(camEn));
    printf("[k70-cam-hw] mode=%u\n",camEn);
#if defined(K70_RX_LIVE)
    if (camEn==K70Pmic::IdOnly || camEn==K70Pmic::RailSurvey)
        probePmic(camEn);
    else if(camEn==4 || camEn==5 || (K70_IMX_TEST && camEn==K70_IMX_TEST)){
        probePmic(K70Pmic::BoardSurvey);
        if(k70_cam_stats[0]==2 && __atomic_load_n(&boardPublished,__ATOMIC_ACQUIRE)){
            Slot2HW::survey(camEn==4 ? 23u : camEn);
            if(camEn==4)Slot2HW::livePublishService();
        }
    } else k70_cam_stats[0]=camEn?-2:1;
#else
    if (camEn==K70Pmic::IdOnly || camEn==K70Pmic::RailSurvey || camEn==K70Pmic::BoardSurvey)
        probePmic(camEn);
    else if(camEn==5 || (K70_IMX_TEST && camEn==K70_IMX_TEST)){
        probePmic(K70Pmic::BoardSurvey);
        if(k70_cam_stats[0]==2 && __atomic_load_n(&boardPublished,__ATOMIC_ACQUIRE))
            Slot2HW::survey(camEn);
    } else k70_cam_stats[0]=camEn?-2:1;
#endif

    // ---- Phase 4: Serialized Goodix Optical Fingerprint Probe (shares RPMh TCS 2 safely) ----
    k70_fingerprint_hw_probe();
#if K70_IMX_TEST==23 && K70_SUPPLY_STAGE>=4
#if defined(K70_RX_LIVE)
    if(camEn==23 || camEn==4)Slot2HW::waitMedia();
#else
    if(camEn==23)Slot2HW::waitMedia();
#endif
#endif

    thread_terminate(current_thread());
}

}  // namespace

extern "C" void fuxi_camera_probe(void) {
    static bool started = false;
    if (started) return;
    started = true;

    // No AppleCamera publication until a tested physical stream is available.
    // Launch serialized WL2868C and independent Goodix checks
    thread_t hwTh = nullptr;
    if (kernel_thread_start(k70M6HwThread, nullptr, &hwTh) == KERN_SUCCESS)
        thread_deallocate(hwTh);

    // Launch ADSP SSC SEE QRTR Sensors thread
    k70_sensor_probe_start();
}

extern "C" void k70_m6_dump_status(void) {
    Slot2HW::print();
    printBoardReadback();
    printf("[k70-m6] cam(svc=%d hal=%d/%d hw=%d pmic=0x%x cci=0x%x/0x%x/0x%x mask=0x%x "
           "rear=0x%04x front=0x%04x ultra=0x%04x macro=0x%04x i2c_err=%d cci_err=%d)\n",
           native_camera_service[0], native_camera_hal_stage, native_camera_hal_status,
           k70_cam_stats[0], (unsigned)k70_cam_stats[1],
           (unsigned)k70_cam_stats[2], (unsigned)k70_cam_stats[3], (unsigned)k70_cam_stats[4],
           (unsigned)k70_cam_stats[5], (unsigned)k70_cam_stats[6], (unsigned)k70_cam_stats[7],
           (unsigned)k70_cam_stats[8], (unsigned)k70_cam_stats[9],
           k70_cam_stats[10], k70_cam_stats[11]);
    k70_sensors_dump_status();
    k70_fp_dump_status();
}
