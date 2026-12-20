// SPDX-License-Identifier: BSD-2-Clause-Patent
// Real Qualcomm PMIC GLINK UCSI state machine (owner 32779) for Redmi K70 (vermeer / SM8550),
// plus Adreno submit counter helper and DWC3 VBUS hook.
// Must be STRONG (non-weak) so arm64e -fixup_chains emits zero DYLD_CHAINED_IMPORT entries.
#include <stdbool.h>
#include <stdint.h>
#include "K70Ucsi.h"

extern bool native_adreno_fences(uint32_t *submitted, uint32_t *retired);
extern volatile uint32_t native_adreno_method_stats[20][4];

#ifdef K70_D6_EXPERIMENT
extern void k70_native_device_probe(void);
void fuxi_usb_probe(void) { k70_native_device_probe(); }
#else
void fuxi_usb_probe(void) {}
#endif
void native_adreno_gpu_interrupt(uint32_t status) { (void)status; }

/* Real GPU submit count helper for CpuFreqProbe frame floor (M2 Adreno740 -> M3 CPUFreq). */
uint32_t native_adreno_submit_count(void) {
    uint32_t submitted = 0, retired = 0;
    if (native_adreno_fences(&submitted, &retired) && submitted > 0u) {
        return submitted;
    }
    return native_adreno_method_stats[5][0] + native_adreno_method_stats[19][0];
}

/* DWC3 is owned by k70_full_usb.c (CDC ACM debug); VBUS notifications are observational only. */
#ifndef K70_D6_EXPERIMENT
void qcom_dwc3_vbus(int online) { (void)online; }
#endif

/* Real UCSI over PMIC_RTR_ADSP_APPS GLINK (owner 32779) for PD/PPS connection & MiPPS host data role. */
static struct K70Ucsi gK70Ucsi;
volatile uint32_t k70_ucsi_stats[6];

static void k70_ucsi_publish_stats(void) {
    k70_ucsi_stats[0] = (uint32_t)gK70Ucsi.state | (gK70Ucsi.version << 16);
    k70_ucsi_stats[1] = gK70Ucsi.status;
    k70_ucsi_stats[2] = gK70Ucsi.cci;
    k70_ucsi_stats[3] = (gK70Ucsi.changes & 0xffffu) | ((gK70Ucsi.errors & 0xffffu) << 16);
    k70_ucsi_stats[4] = (gK70Ucsi.connection_generation & 0xffffu) |
                        ((uint32_t)(gK70Ucsi.connected != 0) << 16) |
                        ((uint32_t)(gK70Ucsi.partner & 0xff) << 24);
    k70_ucsi_stats[5] = ((uint32_t)(gK70Ucsi.data_host_requested != 0)) |
                        ((uint32_t)(gK70Ucsi.data_host_error != 0) << 8) |
                        ((uint32_t)(gK70Ucsi.status_valid != 0) << 16);
}

uint32_t qcom_ucsi_start(uint8_t *out) {
    const uint32_t n = k70_ucsi_start(&gK70Ucsi, out);
    k70_ucsi_publish_stats();
    return n;
}

uint32_t qcom_ucsi_receive(const uint8_t *in, uint32_t len, uint8_t *out) {
    const uint32_t n = k70_ucsi_receive(&gK70Ucsi, in, len, out);
    k70_ucsi_publish_stats();
    return n;
}

uint32_t qcom_ucsi_tick(uint8_t *out) {
    const uint32_t n = k70_ucsi_tick(&gK70Ucsi, out);
    k70_ucsi_publish_stats();
    return n;
}

bool qcom_ucsi_polling(void) {
    return gK70Ucsi.polling != 0;
}

uint32_t qcom_ucsi_request_data_host(uint8_t *out) {
    const uint32_t n = k70_ucsi_request_data_host(&gK70Ucsi, out);
    k70_ucsi_publish_stats();
    return n;
}

int qcom_ucsi_data_host(void) {
    return k70_ucsi_data_host(&gK70Ucsi);
}

bool qcom_ucsi_connection(uint32_t *generation, uint32_t *status) {
    if (!gK70Ucsi.status_valid || gK70Ucsi.state == kUcsiFailed) return false;
    *generation = gK70Ucsi.connection_generation;
    *status = gK70Ucsi.status;
    return true;
}
