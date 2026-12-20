// SPDX-License-Identifier: BSD-2-Clause-Patent
// The battery as iOS reads it (boot argument battery=1, started by BatteryProbe.cpp; needs adsp=2): an IOPMPowerSource whose
// values come from the battery manager in the audio DSP over the PMIC GLINK channel (ShengBattmgr.c). powerd finds every IOPMPowerSource,
// reads CurrentCapacity/MaxCapacity, IsCharging, ExternalConnected, voltage, amperage and AdapterDetails and listens for the status change
// message updateStatus sends; the status bar, the lock screen's charging state and Settings > Battery follow from that.
//
// Design: everything runs on the service's work loop. The DSP thread's callbacks only copy a message into a small ring and signal an
// IOInterruptEventSource (no provider: a software event), so the DSP thread never waits for this driver. One request is in flight at a
// time; a 2 s timer gives up on an unanswered one. Battery notifications start a refresh at once, and a 60 s timer refreshes in any case
// (the fields that hardly change, every tenth time). Charging itself is the DSP firmware's; writes synchronize keyboard attachment and the input current
// limit on a computer's USB port (ShengBattmgr.c; boot argument usb-sdp-ma, 0 leaves the firmware's limit).
#include <IOKit/IOLib.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOInterruptEventSource.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/pwr_mgt/IOPM.h>
#include <IOKit/pwr_mgt/IOPMPowerSource.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSSymbol.h>
#include <pexpert/pexpert.h>
#include <libkern/crypto/sha2.h>
#include <sys/random.h>
extern "C" {
#include "ShengAdsp.h"
#include "ShengBattmgr.h"
#include "ShengChargeAuth.h"
#include "K70ChargeRing.h"
}

extern "C" void qcom_dwc3_vbus(int);
// The USB-C owner (32779) shares this channel: K70 UCSI asks what is on the cable over PMIC GLINK.
extern "C" uint32_t qcom_ucsi_start(uint8_t *);
extern "C" uint32_t qcom_ucsi_receive(const uint8_t *, uint32_t, uint8_t *);
extern "C" uint32_t qcom_ucsi_tick(uint8_t *);
extern "C" bool qcom_ucsi_polling(void);
extern "C" uint32_t qcom_ucsi_request_data_host(uint8_t *);
extern "C" int qcom_ucsi_data_host(void);
extern "C" bool qcom_ucsi_connection(uint32_t *, uint32_t *);
extern "C" volatile uint32_t k70_ucsi_stats[6];
extern "C" ShengAdspChannel *sheng_adsp_channel(const char *, uint32_t, uint32_t, int, const ShengAdspClient *, void *);
extern "C" int sheng_adsp_send(ShengAdspChannel *, const void *, uint32_t);
// [0] stage (1 class up, 2 channel registered, 3 channel up, 4 published; negative: the step that failed), [1] percent, [2] mV,
// [3] mA, [4] temperature (raw), [5] flags (bit 0 present, 1 external, 2 charging, 3 full, 4 notifications enabled), [6] refresh
// cycles, [7] answers, [8] timeouts | errors << 16, [9] notifications, [10] USB type (raw), [11] full mAh, [12] design mAh,
// [13] cycles, [14] messages dropped (ring full) | ignored << 16, [15] send refusals
extern "C" {extern volatile int32_t native_battery_stats[16];}
// The raw readings behind the values: [0] capacity property (hundredths of a percent), [1] gauge 1 remaining, [2] gauge 1 full, [3] gauge 2
// remaining, [4] gauge 2 full, [5] temperature property, [6] current property (uA, discharge positive), [7] valid field bits, [8] the field
// the last timeout skipped (-1 none)
extern "C" {volatile int32_t native_battery_raw[10];}
// The charger as the firmware reports it (-1 no reading): [0] USB online, [1] USB type, [2] adapter type, [3] the board's adapter type,
// [4] input current limit mA, [5] the most the port offers mA, [6] USB mV, [7] USB mA, [8] battery status, [9] charge type, [10] thermal
// level, [11] charge current mA, [12] adapter watts, [13] bits: 0 cell 1 authenticated, 1 cell 2, 2 PD adapter authenticated, 3 input
// suspended (each with bit +8 set when read), [14] limit sets | tries << 8 | port type << 16, [15] last limit result
extern "C" {volatile int32_t native_charger_stats[16];}
extern "C" {volatile int32_t native_charger_auth_stats[32];}

namespace {
// The keyboard thread only writes atomics. This service and its event source live for the platform lifetime.
volatile int gKeyboardAttached = -1;
IOInterruptEventSource *volatile gKeyboardInbox;
static K70ChargeRing *gChgRing;
static IOLock *gChgRingLock;
constexpr uint32_t kRequestMs = 2000, kRefreshMs = 10000, kSlowEvery = 6, kRing = 16, kMessage = 560;
uint64_t chargeNowMs() {uint64_t ns; absolutetime_to_nanoseconds(mach_absolute_time(), &ns); return ns / 1000000;}
void chargeRandom(void *bytes, uint32_t count) {read_random(bytes, count);}
void chargeHmac(const uint8_t *key, uint32_t keyBytes, const uint8_t *message, uint32_t bytes, uint8_t digest[32]) {
    uint8_t pad[64], inner[32];
    SHA256_CTX sha;
    for (unsigned i = 0; i < sizeof pad; ++i) pad[i] = (i < keyBytes ? key[i] : 0) ^ 0x36;
    SHA256_Init(&sha); SHA256_Update(&sha, pad, sizeof pad); SHA256_Update(&sha, message, bytes); SHA256_Final(inner, &sha);
    for (unsigned i = 0; i < sizeof pad; ++i) pad[i] ^= 0x36 ^ 0x5c;
    SHA256_Init(&sha); SHA256_Update(&sha, pad, sizeof pad); SHA256_Update(&sha, inner, sizeof inner); SHA256_Final(digest, &sha);
    bzero(pad, sizeof pad); bzero(inner, sizeof inner); bzero(&sha, sizeof sha);
}
const ShengChargeCrypto kChargeCrypto = {chargeRandom, chargeHmac};
}

class ShengBattery : public IOPMPowerSource {
    OSDeclareDefaultStructors(ShengBattery)
    IOWorkLoop *loop = nullptr;
    IOTimerEventSource *request = nullptr, *refresh = nullptr;
    IOInterruptEventSource *inbox = nullptr;
    IOSimpleLock *ringLock = nullptr;
    struct {uint32_t length; uint8_t data[kMessage];} ring[kRing];
    uint32_t ringHead = 0, ringCount = 0;
    volatile uint32_t channelUp = 0, channelChanged = 0, channelLost = 0;
    bool wasUp = false, published = false;
    uint32_t refreshes = 0;
    ShengBattmgr bm;
    ShengChargeAuth auth;
    bool chargeAuthEnabled = false;
    uint32_t diag=0,lastCycle=0,lastObserved=0;
    bool ucsiEnabled = true;
    bool cableKnown = false, usbDisconnected = false;
    uint32_t cableGeneration = 0;
    uint32_t lastRingAuthState = 0;
    int32_t lastRingRealType = -1;
    int32_t lastRingUsbType = -1;
    int32_t lastRingPowerMax = -1;
    IOTimerEventSource *authTimer = nullptr;
    uint32_t sdpLimit = 0;
    ShengAdspChannel *channel = nullptr;
    IOTimerEventSource *ucsiTimer = nullptr;
    uint8_t ucsiOut[kMessage];
    // Diagnosis (boot argument ucsi-delay, seconds): default 2 s so Mac USB CDC-ACM enumerates cleanly before UCSI PPM_RESET.
    uint32_t ucsiDelayMs = 2000;
    bool ucsiPending = false;

    void recordChargeRing(uint8_t event) {
        if (!gChgRing || !gChgRingLock) return;
        K70ChargeSample s = {};
        s.uptime_ms = (uint32_t)chargeNowMs();
        if (!(bm.valid & (1u<<BmUsbOnline))) return;
        if (lastCycle!=bm.cycles_done) {lastObserved=s.uptime_ms;lastCycle=bm.cycles_done;}
        s.valid_mask=bm.valid;s.cycle=lastCycle;s.observed_ms=lastObserved;
        s.soc = (uint8_t)(native_battery_stats[1] > 0 ? native_battery_stats[1] : 0);
        s.online = (native_charger_stats[0] > 0) ? 1u : 0u;
        s.usb_type = (native_charger_stats[1] >= 0) ? (uint8_t)native_charger_stats[1] : 0u;
        s.adapter_type = (native_charger_stats[2] >= 0) ? (uint8_t)native_charger_stats[2] : 0u;
        s.real_type = (native_charger_stats[3] >= 0) ? (uint8_t)native_charger_stats[3] : 0u;
        s.charge_type = (native_charger_stats[9] >= 0) ? (uint8_t)native_charger_stats[9] : 0u;
        s.batt_status = (native_charger_stats[8] >= 0) ? (uint8_t)native_charger_stats[8] : 0u;
        s.batt_temp_dc = (int16_t)(native_battery_stats[4] / 10);
        s.thermal_level = (int16_t)(native_charger_stats[10] >= -1 ? native_charger_stats[10] : -1);
        s.batt_mv = (int16_t)native_battery_stats[2];
        s.batt_ma = (int16_t)native_battery_stats[3];
        s.usb_mv = (int16_t)(native_charger_stats[6] > 0 ? native_charger_stats[6] : 0);
        s.usb_ma = (int16_t)(native_charger_stats[7] > 0 ? native_charger_stats[7] : 0);
        s.input_limit_ma = (int16_t)(native_charger_stats[4] > 0 ? native_charger_stats[4] : 0);
        s.usb_max_ma = (int16_t)(native_charger_stats[5] > 0 ? native_charger_stats[5] : 0);
        s.chg_cur_ma = (int16_t)(native_charger_stats[11] > 0 ? native_charger_stats[11] : 0);
        s.power_max_w = (uint16_t)(native_charger_stats[12] > 0 ? native_charger_stats[12] : 0);
        s.auth_flags = (uint16_t)(native_charger_stats[13] & 0xffff);
        s.auth_state = (uint8_t)(auth.state & 0xffu);
        s.auth_verified = (uint8_t)((auth.gauge_verified & 3u) | ((auth.adapter_verified != 0 ? 1u : 0u) << 2));
        s.auth_result = (int16_t)auth.result;
        s.ucsi_state = (int16_t)(k70_ucsi_stats[0] & 0xffffu);
        s.ucsi_status = k70_ucsi_stats[1];
        IOLockLock(gChgRingLock);
        k70_chg_ring_record(gChgRing, &s, event);
        IOLockUnlock(gChgRingLock);
    }

    bool observeCable() {
        uint32_t generation = 0, status = 0;
        if (!ucsiEnabled || !qcom_ucsi_connection || !qcom_ucsi_connection(&generation, &status)) return false;
        const uint64_t now = chargeNowMs();
        if (!cableKnown || generation != cableGeneration) {
            cableKnown = true; cableGeneration = generation; usbDisconnected = false;
            sheng_charge_auth_reconnect(&auth, now);
            authTimer->cancelTimeout();
            sheng_battmgr_refresh(&bm, 1);
        }
        const int connected = ((status >> 19) & 1) && !usbDisconnected;
        int pd_sink = ((status >> 16) & 7) == 3 && !((status >> 20) & 1);
        if (connected && !pd_sink) {
            if (((bm.valid >> BmRealType) & 1) && bm.value[BmRealType] >= 6 && bm.value[BmRealType] <= 8) pd_sink = 1;
            else if (((bm.valid >> BmUsbAdapter) & 1) && bm.value[BmUsbAdapter] >= 6 && bm.value[BmUsbAdapter] <= 8) pd_sink = 1;
            else if (((bm.valid >> BmUsbType) & 1) && bm.value[BmUsbType] >= 6 && bm.value[BmUsbType] <= 8) pd_sink = 1;
        }
        sheng_charge_auth_observe(&auth, connected, pd_sink ? 6 : 5, now);
        return true;
    }

    void ucsiSend(uint32_t n) {
        if (n) sheng_adsp_send(channel, ucsiOut, n);
        if (qcom_ucsi_polling && qcom_ucsi_polling()) ucsiTimer->setTimeoutMS(20);
    }
    static void ucsiTick(OSObject *owner, IOTimerEventSource *) {
        ShengBattery *self = OSDynamicCast(ShengBattery, owner);
        if (self && self->wasUp && self->ucsiPending) {
            self->ucsiPending = false;
            if (qcom_ucsi_start) self->ucsiSend(qcom_ucsi_start(self->ucsiOut));
            return;
        }
        if (self && self->wasUp && qcom_ucsi_tick) self->ucsiSend(qcom_ucsi_tick(self->ucsiOut));
    }

    static void dspState(void *context, int up) {
        ShengBattery *self = static_cast<ShengBattery *>(context);
        if (!up) __atomic_store_n(&self->channelLost, 1u, __ATOMIC_RELEASE);
        __atomic_store_n(&self->channelUp, up ? 1u : 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&self->channelChanged, 1u, __ATOMIC_RELEASE);
        self->inbox->interruptOccurred(nullptr, nullptr, 0);
    }
    static void dspReceive(void *context, const uint8_t *data, uint32_t length) {
        ShengBattery *self = static_cast<ShengBattery *>(context);
        IOSimpleLockLock(self->ringLock);
        if (self->ringCount < kRing && length <= kMessage) {
            auto &slot = self->ring[(self->ringHead + self->ringCount) % kRing];
            memcpy(slot.data, data, length);
            slot.length = length;
            self->ringCount++;
        } else {
            native_battery_stats[14] = native_battery_stats[14] + 1;
        }
        IOSimpleLockUnlock(self->ringLock);
        self->inbox->interruptOccurred(nullptr, nullptr, 0);
    }

    void pump() {
        if (!wasUp) return;
        if (auth.pending || bm.in_flight || bm.limit_in_flight || bm.keyboard_in_flight >= 0) return;
        uint8_t out[SHENG_CHARGE_REQUEST_BYTES];
        uint32_t n = sheng_battmgr_next(&bm, out);
        if (!n) {
            if (auth.state == ChargeHostRole) {
                auth.host_ready = qcom_ucsi_data_host ? qcom_ucsi_data_host() : -95;
                if (!auth.host_ready && qcom_ucsi_request_data_host) ucsiSend(qcom_ucsi_request_data_host(ucsiOut));
            }
            n = sheng_charge_auth_next(&auth, chargeNowMs(), out);
        }
        if (!n) {
            const uint32_t delay = sheng_charge_auth_wait_ms(&auth, chargeNowMs());
            if (delay) authTimer->setTimeoutMS(delay);
            return;
        }
        if (sheng_adsp_send(channel, out, n)) native_battery_stats[15] = native_battery_stats[15] + 1;  // the timer skips the field
        request->setTimeoutMS(kRequestMs);
    }
    void number(const char *key, int64_t value) {
        const OSSymbol *symbol = OSSymbol::withCString(key);
        OSNumber *n = OSNumber::withNumber((unsigned long long)value, 32);
        if (symbol && n) setPSProperty(symbol, n);
        OSSafeReleaseNULL(n); OSSafeReleaseNULL(symbol);
    }
    void flag(const char *key, bool value) {
        const OSSymbol *symbol = OSSymbol::withCString(key);
        if (symbol) setPSProperty(symbol, value ? kOSBooleanTrue : kOSBooleanFalse);
        OSSafeReleaseNULL(symbol);
    }
    void recordRaw() {
        static const int fields[8] = {BmCapacity, BmGauge1Remaining, BmGauge1Full, BmGauge2Remaining, BmGauge2Full, BmTemperature, BmCurrent, -1};
        for (unsigned i = 0; i < 7; ++i) native_battery_raw[i] = (bm.valid >> fields[i]) & 1 ? bm.value[fields[i]] : -999999;
        native_battery_raw[7] = (int32_t)bm.valid;
        native_battery_raw[8] = bm.last_timeout;
        static const int charger[13] = {BmUsbOnline, BmUsbType, BmUsbAdapter, BmRealType, BmUsbLimit, BmUsbMax, BmUsbVoltage, BmUsbCurrent,
                                        BmStatus, BmChargeType, BmThermalLevel, BmChargeCurrent, BmPowerMax};
        static const int milli[13] = {0, 0, 0, 0, 1, 1, 1, 1, 0, 0, 0, 1, 0};
        if (qcom_dwc3_vbus && (bm.valid >> BmUsbOnline) & 1) qcom_dwc3_vbus(bm.value[BmUsbOnline]);
        for (unsigned i = 0; i < 13; ++i)
            native_charger_stats[i] = (bm.valid >> charger[i]) & 1 ? (milli[i] ? bm.value[charger[i]] / 1000 : bm.value[charger[i]]) : -1;
        static const int bits[4] = {BmAuthentic, BmSlaveAuthentic, BmPdVerified, BmInputSuspend};
        int32_t flags = 0;
        for (unsigned i = 0; i < 4; ++i)
            if ((bm.valid >> bits[i]) & 1) flags |= (bm.value[bits[i]] != 0) << i | 1 << (i + 8);
        native_charger_stats[13] = flags;
        native_charger_stats[14] = (int32_t)(bm.limit_sets | bm.limit_tries << 8 | (uint32_t)(bm.limit_port & 0xff) << 16);
        native_charger_stats[15] = bm.limit_result;
    }
    void publish() {
        ShengBatterySnapshot s;
        sheng_battmgr_snapshot(&bm, &s);
        setBatteryInstalled(s.present);
        if (s.external_known) {
            setExternalConnected(s.external);
            setExternalChargeCapable(s.external);
            // macOS powerd reads AppleRawExternalConnected to decide whether displayed capacity may rise while charging.
            flag("AppleRawExternalConnected", s.external);
        }
        if (s.external_known && s.status_known) setIsCharging(s.charging);
        setAtCriticalLevel(s.critical);
        setCurrentCapacity((unsigned)s.percent);
        setMaxCapacity(100);
        setVoltage((unsigned)(s.voltage_mv > 0 ? s.voltage_mv : 0));
        setAmperage(s.current_ma);
        if (s.cycles > 0) setCycleCount((unsigned)s.cycles);
        setTimeRemaining(s.charging ? (s.time_to_full_min >= 0 ? s.time_to_full_min : 0xffff)
                                    : (s.time_to_empty_min >= 0 ? s.time_to_empty_min : 0xffff));
        if (s.external_known && s.status_known) flag("FullyCharged", s.fully_charged);
        number("InstantAmperage", s.current_ma);
        if (s.temperature_valid) number("Temperature", s.temperature);
        if (s.raw_mah > 0) number("AppleRawCurrentCapacity", s.raw_mah);
        if (s.full_mah > 0) {number("AppleRawMaxCapacity", s.full_mah); number("NominalChargeCapacity", s.full_mah);}
        if (s.design_mah > 0) number("DesignCapacity", s.design_mah);
        OSDictionary *adapter = OSDictionary::withCapacity(5);
        if (adapter) {
            OSNumber *family = OSNumber::withNumber(s.adapter_family, 32);
            if (family) {adapter->setObject(kIOPMPSAdapterDetailsFamilyKey, family); family->release();}
            if (s.external) {
                OSNumber *w = OSNumber::withNumber((unsigned long long)s.adapter_watts, 32), *mv = OSNumber::withNumber((unsigned long long)s.adapter_mv, 32),
                         *ma = OSNumber::withNumber((unsigned long long)s.adapter_ma, 32);
                if (w) {adapter->setObject(kIOPMPSAdapterDetailsWattsKey, w); w->release();}
                if (mv) {adapter->setObject(kIOPMPSAdapterDetailsVoltage, mv); mv->release();}
                if (ma) {adapter->setObject(kIOPMPSAdapterDetailsAmperageKey, ma); ma->release();}
            }
            const OSSymbol *key = OSSymbol::withCString(kIOPMPSAdapterDetailsKey);
            if (key) setPSProperty(key, adapter);
            OSSafeReleaseNULL(key);
            adapter->release();
        }
        native_battery_stats[1] = s.percent; native_battery_stats[2] = s.voltage_mv; native_battery_stats[3] = s.current_ma;
        native_battery_stats[4] = s.temperature;
        native_battery_stats[5] = s.present | s.external << 1 | s.charging << 2 | s.fully_charged << 3 | bm.enabled << 4;
        native_battery_stats[10] = (bm.valid >> BmUsbType) & 1 ? bm.value[BmUsbType] : -1;
        native_battery_stats[11] = s.full_mah; native_battery_stats[12] = s.design_mah; native_battery_stats[13] = s.cycles;
        recordRaw();
        if (!published && !s.charge_known) return;  // no charge reading yet: 0 % would read as an empty battery
        if (!published) {
            // The properties are in place before anyone finds the service.
            published = true;
            registerService();
            native_battery_stats[0] = 4;
            printf("[k70-battery] published: pct=%d%% mv=%d ma=%d ext=%d chg=%d full=%d cap=%d/%d temp=%d(%d)\n",
                   s.percent, s.voltage_mv, s.current_ma, s.external, s.charging, s.fully_charged,
                   s.full_mah, s.design_mah, s.temperature, s.temperature_valid);
        }
        updateStatus();
    }
    void counters() {
        native_battery_stats[6] = (int32_t)bm.cycles_done;
        native_battery_stats[7] = (int32_t)bm.responses;
        native_battery_stats[8] = (int32_t)(bm.timeouts | bm.errors << 16);
        native_battery_stats[9] = (int32_t)bm.notifications;
        native_battery_stats[14] = (native_battery_stats[14] & 0xffff) | (int32_t)(bm.ignored << 16);
        native_charger_auth_stats[0] = (int32_t)auth.state;
        native_charger_auth_stats[1] = (int32_t)auth.generation;
        native_charger_auth_stats[2] = auth.result; native_charger_auth_stats[3] = auth.last_result;
        native_charger_auth_stats[4] = (int32_t)auth.gauge_verified; native_charger_auth_stats[5] = (int32_t)auth.adapter_verified;
        native_charger_auth_stats[6] = auth.pending ? (int32_t)(auth.opcode | auth.property << 8) : 0;
        native_charger_auth_stats[7] = (int32_t)auth.reads; native_charger_auth_stats[8] = (int32_t)auth.writes;
        native_charger_auth_stats[9] = (int32_t)auth.errors; native_charger_auth_stats[10] = (int32_t)auth.timeouts;
        native_charger_auth_stats[11] = (int32_t)auth.retries; native_charger_auth_stats[12] = auth.host_ready;
        native_charger_auth_stats[13] = (int32_t)auth.diagnostic_valid;
        for (unsigned i = 0; i < ChargeDiagnosticCount; ++i)
            native_charger_auth_stats[14+i] = (auth.diagnostic_valid >> i) & 1 ? auth.diagnostic[i] : -1;
    }
    void handle(int result) {
        if (result == BmCycleDone) {
            publish();
            if (!observeCable() && (bm.valid >> BmUsbOnline) & 1) {
                int type = (bm.valid >> BmUsbAdapter) & 1 ? bm.value[BmUsbAdapter] : 0;
                if (!type && (bm.valid >> BmUsbType) & 1) type = bm.value[BmUsbType];
                if (type < 6 && (bm.valid >> BmRealType) & 1 && bm.value[BmRealType] >= 6 && bm.value[BmRealType] <= 8)
                    type = bm.value[BmRealType];
                sheng_charge_auth_observe(&auth, bm.value[BmUsbOnline], type, chargeNowMs());
            }
        }
        pump();
        counters();
        if (result == BmCycleDone) {
            uint8_t ev = K70ChgEvPeriodic;
            if (auth.state != lastRingAuthState) {
                ev = K70ChgEvAuth;
                lastRingAuthState = auth.state;
            } else if (native_charger_stats[3] != lastRingRealType ||
                       native_charger_stats[1] != lastRingUsbType ||
                       native_charger_stats[12] != lastRingPowerMax) {
                ev = K70ChgEvTypeChange;
                lastRingRealType = native_charger_stats[3];
                lastRingUsbType = native_charger_stats[1];
                lastRingPowerMax = native_charger_stats[12];
            }
            recordChargeRing(ev);
        } else if (auth.state != lastRingAuthState) {
            lastRingAuthState = auth.state;
            recordChargeRing(K70ChgEvAuth);
        }
    }

    static void inboxAction(OSObject *owner, IOInterruptEventSource *, int) {
        ShengBattery *self = OSDynamicCast(ShengBattery, owner);
        if (!self || !self->channel) return;
        if (__atomic_exchange_n(&self->channelChanged, 0u, __ATOMIC_ACQ_REL)) {
            const bool up = __atomic_load_n(&self->channelUp, __ATOMIC_ACQUIRE) != 0;
            // A down/up pair may coalesce into one event. Remember the loss so the latest cover state is always replayed.
            if (__atomic_exchange_n(&self->channelLost, 0u, __ATOMIC_ACQ_REL)) {
                self->request->cancelTimeout();
                self->authTimer->cancelTimeout();
                sheng_battmgr_init(&self->bm);
                sheng_charge_auth_init(&self->auth, self->chargeAuthEnabled ? &kChargeCrypto : nullptr);
                self->cableKnown = self->usbDisconnected = false;
                self->bm.sdp_limit_ua = self->sdpLimit;
                self->wasUp = false;
            }
            const bool before = self->wasUp;
            self->wasUp = up;
            if (up && !before) {
                const int attached = __atomic_load_n(&gKeyboardAttached, __ATOMIC_ACQUIRE);
                if (attached >= 0) sheng_battmgr_keyboard(&self->bm, attached);
                native_battery_stats[0] = self->published ? 4 : 3;
                uint8_t enable[SHENG_BATTMGR_ENABLE_BYTES];
                sheng_adsp_send(self->channel, enable, sheng_battmgr_enable_request(enable));
                if (self->ucsiEnabled && qcom_ucsi_start && self->ucsiDelayMs) {self->ucsiPending = true; self->ucsiTimer->setTimeoutMS(self->ucsiDelayMs);}
                else if (self->ucsiEnabled && qcom_ucsi_start) self->ucsiSend(qcom_ucsi_start(self->ucsiOut));
                sheng_battmgr_refresh(&self->bm, 1);
                self->pump();
                self->refresh->setTimeoutMS(kRefreshMs);
            }
            if (!up && before) {
                self->request->cancelTimeout(); self->authTimer->cancelTimeout();
                sheng_battmgr_init(&self->bm); self->bm.sdp_limit_ua = self->sdpLimit;
                sheng_charge_auth_init(&self->auth, self->chargeAuthEnabled ? &kChargeCrypto : nullptr);
                self->cableKnown = self->usbDisconnected = false;
            }
        }
        const int attached = __atomic_load_n(&gKeyboardAttached, __ATOMIC_ACQUIRE);
        if (self->wasUp && attached >= 0) {
            sheng_battmgr_keyboard(&self->bm, attached);
            self->pump();
        }
        for (;;) {
            uint8_t data[kMessage];
            uint32_t length = 0;
            IOSimpleLockLock(self->ringLock);
            if (self->ringCount) {
                auto &slot = self->ring[self->ringHead];
                length = slot.length;
                memcpy(data, slot.data, length);
                self->ringHead = (self->ringHead + 1) % kRing;
                self->ringCount--;
            }
            IOSimpleLockUnlock(self->ringLock);
            if (!length) break;
            if (self->ucsiEnabled && qcom_ucsi_receive && length >= 4 && (data[0] | data[1] << 8 | data[2] << 16 | (uint32_t)data[3] << 24) == 32779u) {
                self->ucsiSend(qcom_ucsi_receive(data, length, self->ucsiOut));
                self->observeCable();
                self->pump();
                self->counters();
                continue;
            }
            if (sheng_charge_auth_receive(&self->auth, data, length, chargeNowMs())) {
                self->request->cancelTimeout();
                if (self->auth.state == ChargeDiagnostics && !self->auth.diagnostic_cursor)
                    sheng_battmgr_refresh(&self->bm, 1);
                self->handle(BmAnswer);
                continue;
            }
            const bool onlineReply = self->bm.in_flight && self->bm.cursor == BmUsbOnline;
            const int result = sheng_battmgr_receive(&self->bm, data, length);
            if (onlineReply && (result == BmAnswer || result == BmCycleDone) && (self->bm.valid >> BmUsbOnline) & 1) {
                self->usbDisconnected = self->bm.value[BmUsbOnline] == 0;
                if (self->usbDisconnected) {
                    sheng_charge_auth_observe(&self->auth, 0, 0, chargeNowMs());
                    self->authTimer->cancelTimeout();
                }
            }
            if (result == BmAnswer || result == BmCycleDone) self->request->cancelTimeout();
            self->handle(result);
        }
    }
    static void requestAction(OSObject *owner, IOTimerEventSource *) {
        ShengBattery *self = OSDynamicCast(ShengBattery, owner);
        if (!self || !self->wasUp) return;
        if (self->auth.pending) {
            sheng_charge_auth_timeout(&self->auth, chargeNowMs()); self->handle(BmAnswer); return;
        }
        const uint32_t before = self->bm.cycles_done;
        sheng_battmgr_timeout(&self->bm);
        self->handle(self->bm.cycles_done != before ? BmCycleDone : BmAnswer);
    }
    static void refreshAction(OSObject *owner, IOTimerEventSource *sender) {
        ShengBattery *self = OSDynamicCast(ShengBattery, owner);
        if (!self || !self->wasUp) return;
        sheng_battmgr_refresh(&self->bm, ++self->refreshes % kSlowEvery == 0);
        self->handle(BmAnswer);
        sender->setTimeoutMS(self->diag==1?2000u:kRefreshMs);
    }
    static void authAction(OSObject *owner, IOTimerEventSource *) {
        ShengBattery *self = OSDynamicCast(ShengBattery, owner);
        if (self && self->wasUp) self->handle(BmAnswer);
    }

public:
    bool startBattery() {
        sheng_battmgr_init(&bm);
        uint32_t authentication=0;
        PE_parse_boot_argn("chg-diag",&diag,sizeof diag);
        PE_parse_boot_argn("charge-auth", &authentication, sizeof authentication);
        chargeAuthEnabled = authentication != 0;
        uint32_t ucsiArg = 0;
        PE_parse_boot_argn("ucsi", &ucsiArg, sizeof ucsiArg);
        ucsiEnabled = ucsiArg != 0;
        sheng_charge_auth_init(&auth, chargeAuthEnabled ? &kChargeCrypto : nullptr);
        if (!gChgRing) {
            gChgRing = static_cast<K70ChargeRing *>(IOMallocZero(sizeof(K70ChargeRing)));
            if (gChgRing) k70_chg_ring_init(gChgRing);
        }
        if (!gChgRingLock) gChgRingLock = IOLockAlloc();
        uint32_t ma = 0;
        if (PE_parse_boot_argn("usb-sdp-ma", &ma, sizeof ma)) bm.sdp_limit_ua = ma > 3000 ? 3000000u : ma * 1000u;
        sdpLimit = bm.sdp_limit_ua;
        uint32_t delay = 0;
        if (PE_parse_boot_argn("ucsi-delay", &delay, sizeof delay)) ucsiDelayMs = delay > 600 ? 600000u : delay * 1000u;
        loop = IOWorkLoop::workLoop();
        ringLock = IOSimpleLockAlloc();
        inbox = IOInterruptEventSource::interruptEventSource(this, &ShengBattery::inboxAction);
        request = IOTimerEventSource::timerEventSource(this, &ShengBattery::requestAction);
        refresh = IOTimerEventSource::timerEventSource(this, &ShengBattery::refreshAction);
        ucsiTimer = IOTimerEventSource::timerEventSource(this, &ShengBattery::ucsiTick);
        authTimer = IOTimerEventSource::timerEventSource(this, &ShengBattery::authAction);
        if (!loop || !ringLock || !inbox || !request || !refresh || !ucsiTimer || !authTimer || loop->addEventSource(inbox) != kIOReturnSuccess ||
            loop->addEventSource(request) != kIOReturnSuccess || loop->addEventSource(refresh) != kIOReturnSuccess ||
            loop->addEventSource(ucsiTimer) != kIOReturnSuccess || loop->addEventSource(authTimer) != kIOReturnSuccess)
            return false;
        native_battery_stats[0] = 1;
        const ShengAdspClient client = {&ShengBattery::dspState, &ShengBattery::dspReceive};
        channel = sheng_adsp_channel ? sheng_adsp_channel("PMIC_RTR_ADSP_APPS", 1024, 4, 0, &client, this) : nullptr;
        if (!channel) return false;
        native_battery_stats[0] = 2;
        __atomic_store_n(&gKeyboardInbox, inbox, __ATOMIC_RELEASE);
        inbox->interruptOccurred(nullptr, nullptr, 0);  // replay a cover state received before this service started
        return true;
    }
};
OSDefineMetaClassAndStructors(ShengBattery, IOPMPowerSource)

// Called by BatteryProbe.cpp once this file's classes are registered.
extern "C" void sheng_battery_start(void) {
    ShengBattery *battery = OSTypeAlloc(ShengBattery);
    if (!battery || !battery->init() || !battery->attach(IOService::getPlatform())) {
        if (battery) battery->release();
        native_battery_stats[0] = -1;
        return;
    }
    if (!battery->startBattery()) {
        native_battery_stats[0] = native_battery_stats[0] > 0 ? -native_battery_stats[0] - 1 : -1;
        battery->detach(IOService::getPlatform());
        battery->release();
        return;
    }
    battery->release();  // the platform's attachment keeps it
}

static void k70_dump_one_chg_session(const char *label, const K70ChargeSession *sess, unsigned maxPrint) {
    if (!sess || sess->count == 0u) {
        printf("[k70-chglog] %s: empty\n", label);
        return;
    }
    const uint32_t dur = (sess->end_ms >= sess->start_ms) ? (sess->end_ms - sess->start_ms) : 0u;
    printf("[k70-chglog] %s: gen=%u n=%u/%u dur=%ums wall=%u auth_pass=%u peak_usb=%dmW(%dmV/%dmA) peak_batt=%dmW(%dmA) peak_pmax=%uW peak_t=%d.%dC max_t=%u/rt=%u\n",
           label, sess->gen, sess->count, sess->total_samples, dur,
           sess->saw_pd_or_wall, sess->auth_passed,
           sess->peak_usb_mw, sess->peak_usb_mv, sess->peak_usb_ma,
           sess->peak_batt_mw, sess->peak_batt_ma,
           sess->peak_power_max_w, sess->peak_temp_dc / 10, (sess->peak_temp_dc < 0 ? -sess->peak_temp_dc : sess->peak_temp_dc) % 10,
           sess->max_usb_type, sess->max_real_type);
    const uint32_t total = sess->count;
    maxPrint=K70_CHG_SESSION_CAP;
    const uint32_t startIdx = (sess->write_idx >= total) ? (sess->write_idx - total) : 0u;
    const uint32_t step = (total > maxPrint && maxPrint > 1u) ? ((total - 1u) / (maxPrint - 1u)) : 1u;
    unsigned printed = 0;
    for (uint32_t i = 0; i < total; ++i) {
        const bool want = (i == 0u) || (i + 1u == total) || ((i % step) == 0u && printed < maxPrint);
        const K70ChargeSample *sp = &sess->samples[(startIdx + i) & (K70_CHG_SESSION_CAP - 1u)];
        if (!want && sp->event != K70ChgEvPlug && sp->event != K70ChgEvUnplug && sp->event != K70ChgEvAuth) continue;
        if (printed >= maxPrint + 6u && i + 1u != total) continue;
        ++printed;
        printf("[k70-chglog]   #%u t=%ums dt=%u cycle=%u observed=%u valid=0x%x ev=%u on=%u soc=%u%% ut=%u/%u/rt=%u ct=%u st=%u usb=%dmV/%dmA lim=%d/%d chg=%dmA pmax=%uW bat=%dmV/%dmA T=%d.%dC tl=%d auth=st%u/v%x/f%x/r%d ucsi=%d/0x%x\n",
               sp->seq, sp->uptime_ms,sp->interval_ms,sp->cycle,sp->observed_ms,sp->valid_mask,sp->event, sp->online, sp->soc,
               sp->usb_type, sp->adapter_type, sp->real_type, sp->charge_type, sp->batt_status,
               sp->usb_mv, sp->usb_ma, sp->input_limit_ma, sp->usb_max_ma,
               sp->chg_cur_ma, sp->power_max_w, sp->batt_mv, sp->batt_ma,
               sp->batt_temp_dc / 10, (sp->batt_temp_dc < 0 ? -sp->batt_temp_dc : sp->batt_temp_dc) % 10,
               sp->thermal_level, sp->auth_state, sp->auth_verified, sp->auth_flags, sp->auth_result,
               sp->ucsi_state, sp->ucsi_status);
    }
}

extern "C" void k70_m3_dump_chglog(void) {
    if (!gChgRing || !gChgRingLock) {
        printf("[k70-chglog] uninitialized\n");
        return;
    }
    K70ChargeSession *snap = static_cast<K70ChargeSession *>(IOMallocData(sizeof(K70ChargeSession)));
    if (!snap) {
        printf("[k70-chglog] oom\n");
        return;
    }
    IOLockLock(gChgRingLock);
    const uint32_t seq = gChgRing->seq;
    const uint32_t curGen = gChgRing->cur_gen;
    const uint32_t frzCnt = gChgRing->freeze_count;
    const uint32_t wallGen = gChgRing->frozen_wall.gen;
    const uint32_t frzGen = gChgRing->frozen.gen;
    const uint32_t frzCntSamples = gChgRing->frozen.count;
    *snap = gChgRing->active;
    IOLockUnlock(gChgRingLock);
    printf("[k70-chglog] ring seq=%u cur_gen=%u freezes=%u ucsi(st=%u ver=0x%x st_word=0x%x cci=0x%x chg/err=%u/%u gen=%u conn=%u part=%u dh=%u/%u)\n",
           seq, curGen, frzCnt,
           k70_ucsi_stats[0] & 0xffffu, k70_ucsi_stats[0] >> 16,
           k70_ucsi_stats[1], k70_ucsi_stats[2],
           k70_ucsi_stats[3] & 0xffffu, k70_ucsi_stats[3] >> 16,
           k70_ucsi_stats[4] & 0xffffu, (k70_ucsi_stats[4] >> 16) & 1u, k70_ucsi_stats[4] >> 24,
           k70_ucsi_stats[5] & 0xffu, (k70_ucsi_stats[5] >> 8) & 0xffu);
    k70_dump_one_chg_session("active", snap, 8u);
    IOLockLock(gChgRingLock);
    *snap = gChgRing->frozen_wall;
    IOLockUnlock(gChgRingLock);
    k70_dump_one_chg_session("frozen_wall", snap, 16u);
    if (frzCntSamples > 0u && frzGen != wallGen) {
        IOLockLock(gChgRingLock);
        *snap = gChgRing->frozen;
        IOLockUnlock(gChgRingLock);
        k70_dump_one_chg_session("frozen_last", snap, 8u);
    }
    printf("[k70-chglog] end\n");
    IOFreeData(snap, sizeof(K70ChargeSession));
}

// Nonblocking handoff; PMIC requests stay on the battery work loop and share its one-request queue.
extern "C" void sheng_battery_keyboard_attached(int attached) {
    __atomic_store_n(&gKeyboardAttached, attached ? 1 : 0, __ATOMIC_RELEASE);
    IOInterruptEventSource *event = __atomic_load_n(&gKeyboardInbox, __ATOMIC_ACQUIRE);
    if (event) event->interruptOccurred(nullptr, nullptr, 0);
}
