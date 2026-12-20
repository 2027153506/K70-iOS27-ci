// Host unit test for K70ChargeAuth (single-cell K70 MiPPS auth) + K70Ucsi state machine.
#include <CommonCrypto/CommonHMAC.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern "C" {
#include "ShengChargeAuth.h"
#include "K70Ucsi.h"
}

static uint32_t rd32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static void wr32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}
static void fakeRand(void *buf, uint32_t len) {
    uint8_t *p = (uint8_t *)buf;
    for (uint32_t i = 0; i < len; ++i) p[i] = (uint8_t)(0x42 + i);
}
static void realHmac(const uint8_t *key, uint32_t keyLen, const uint8_t *msg, uint32_t msgLen, uint8_t out[32]) {
    CCHmac(kCCHmacAlgSHA256, key, keyLen, msg, msgLen, out);
}
static void vdmSwap(uint8_t *out, const uint8_t *in) {
    for (unsigned i = 0; i < 16; i += 4)
        for (unsigned j = 0; j < 4; ++j) out[i + j] = in[i + 3 - j];
}
static unsigned hexNib(char c) { return c <= '9' ? (unsigned)(c - '0') : (unsigned)(c - 'a' + 10); }
static void unhexStr(uint8_t *out, const char *h, unsigned n) {
    for (unsigned i = 0; i < n; ++i) out[i] = (uint8_t)((hexNib(h[2 * i]) << 4) | hexNib(h[2 * i + 1]));
}

static void testSingleCellMiPpsAuth(void) {
    ShengChargeAuth a;
    const ShengChargeCrypto crypto = {fakeRand, realHmac};
    sheng_charge_auth_init(&a, &crypto);
    uint64_t t = 1000;
    sheng_charge_auth_observe(&a, 1, 8 /* PD_PPS */, t);
    assert(a.state == ChargeGaugeCheck);

    uint8_t out[SHENG_CHARGE_REQUEST_BYTES];
    uint8_t resp[64];
    int sawSlaveAuth = 0, sawPdVerified = 0;
    uint32_t pdVerifiedVal = 0;
    uint8_t lastChallenge[16] = {};
    const uint32_t adapterId = 0x12345678u;
    /* seed index for fakeRand(1) = 0x42 % 10 = 6 */
    const char *adapterKey6 = "eaf45b6ff3ccce769e82bd0b007b69c406a66b98f427a2bbe455d1ffcb1ecdcc";
    const char *gaugeKey0 = "45f0f5a023b09a7437d9b85a6ea2033539321d5437b9543f3f2292e0c966d675";
    uint8_t gaugeChal[32] = {};

    for (int step = 0; step < 80 && a.state != ChargeDone && a.state != ChargeFailed; ++step) {
        uint32_t w = sheng_charge_auth_wait_ms(&a, t);
        t += w;
        if (a.state == ChargeHostRole) a.host_ready = 1;
        uint32_t n = sheng_charge_auth_next(&a, t, out);
        if (!n) { t += 50; continue; }
        uint32_t op = rd32(out + 8);
        uint32_t prop = rd32(out + (n == 24 ? 16 : 12));
        if (prop == 0xa5) sawSlaveAuth = 1;

        memset(resp, 0, sizeof resp);
        wr32(resp, 32778u); wr32(resp + 4, 1u); wr32(resp + 8, op); wr32(resp + 12, prop);

        if (op == 0x50 && prop == 3) {
            /* Authentic = 0 -> forces full challenge/HMAC/mark verification */
            wr32(resp + 16, 0u); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else if (op == 0x51 && prop == 1) {
            memcpy(gaugeChal, out + 16, 32);
            wr32(resp + 16, 0u); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else if (op == 0x50 && prop == 1) {
            uint8_t k[32], d[32];
            unhexStr(k, gaugeKey0, 32);
            realHmac(k, 32, gaugeChal, 32, d);
            memcpy(resp + 16, d, 32);
            assert(sheng_charge_auth_receive(&a, resp, 48, t) == 1);
        } else if (op == 0x50 && prop == 0x17) {
            wr32(resp + 16, 0x2717u); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else if (op == 0x50 && prop == 0x19) {
            wr32(resp + 16, 0x2201903cu); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else if (op == 0x51 && prop == 0x11) {
            vdmSwap(lastChallenge, out + 16);
            wr32(resp + 16, 0u); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else if (op == 0x50 && prop == 0x1a) {
            wr32(resp + 16, a.vdm_command); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else if (op == 0x50 && prop == 0x11) {
            uint8_t k[32], msg[20], d[32];
            unhexStr(k, adapterKey6, 32);
            memcpy(msg, lastChallenge, 16);
            msg[16] = (uint8_t)(adapterId >> 24);
            msg[17] = (uint8_t)(adapterId >> 16);
            msg[18] = (uint8_t)(adapterId >> 8);
            msg[19] = (uint8_t)(adapterId);
            realHmac(k, 32, msg, 20, d);
            vdmSwap(resp + 16, d);
            assert(sheng_charge_auth_receive(&a, resp, 32, t) == 1);
        } else if (op == 0x50 && prop == 0x16) {
            wr32(resp + 16, adapterId); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else if (op == 0x51 && prop == 0x18) {
            sawPdVerified = 1;
            pdVerifiedVal = rd32(out + 20);
            wr32(resp + 16, pdVerifiedVal); wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        } else {
            wr32(resp + 16, (prop == 0x33) ? 120u : 1u);
            wr32(resp + 20, 0u);
            assert(sheng_charge_auth_receive(&a, resp, 24, t) == 1);
        }
    }

    assert(!sawSlaveAuth);
    assert(a.state == ChargeDone);
    assert(a.result == 0);
    assert(a.gauge_verified == 1u);
    assert(a.adapter_verified == 1u);
    assert(sawPdVerified && pdVerifiedVal == 1u);
    assert(a.diagnostic[ChargePowerMax] == 120);
    printf("PASS single-cell MiPPS auth: gauge=0x%x adapter=%u pd_ver=%u power_max=%dW\n",
           a.gauge_verified, a.adapter_verified, pdVerifiedVal, a.diagnostic[ChargePowerMax]);
}

static void testUcsiHostRoleSwap(void) {
    struct K70Ucsi u;
    uint8_t out[QCOM_UCSI_MAX_MESSAGE];
    uint8_t rx[12 + 48 + 4];
    uint32_t n = k70_ucsi_start(&u, out);
    assert(n == 12u && u.state == kUcsiFirstRead);

    auto sendRead = [&](uint32_t cci, uint32_t msgIn) -> uint32_t {
        memset(rx, 0, sizeof rx);
        wr32(rx, QCOM_UCSI_OWNER); wr32(rx + 4, 1u); wr32(rx + 8, K70_UCSI_OP_READ);
        wr32(rx + 12 + K70_UCSI_OFF_VERSION, 0x0120u);
        wr32(rx + 12 + K70_UCSI_OFF_CCI, cci);
        wr32(rx + 12 + K70_UCSI_OFF_MESSAGE_IN, msgIn);
        return k70_ucsi_receive(&u, rx, 16u + 48u, out);
    };

    /* FirstRead -> PPM_RESET */
    n = sendRead(0u, 0u);
    assert(n == 12u + 48u + 4u && u.state == kUcsiResetting);
    /* Reset complete -> EnableAll */
    n = sendRead(K70_UCSI_CCI_RESET_COMPLETE, 0u);
    assert(u.state == kUcsiEnabling);
    /* EnableAll complete -> AckEnable */
    n = sendRead(K70_UCSI_CCI_COMMAND_COMPLETE, 0u);
    assert(u.state == kUcsiAckEnable);
    /* AckEnable complete -> AskStatus */
    n = sendRead(K70_UCSI_CCI_ACK_COMPLETE, 0u);
    assert(u.state == kUcsiAskStatus);
    /* Status: connected (bit19) | PD op mode 3 (bits18:16) | partner DFP (1 << 29) */
    uint32_t pdDfp = (1u << 19) | (3u << 16) | (1u << 29);
    n = sendRead(K70_UCSI_CCI_COMMAND_COMPLETE, pdDfp);
    assert(u.state == kUcsiAckStatus && u.connected == 1 && u.partner == kUcsiPartnerDfp);
    n = sendRead(K70_UCSI_CCI_ACK_COMPLETE, 0u);
    assert(u.state == kUcsiReady && k70_ucsi_data_host(&u) == 0);

    /* Request SET_UOR data host swap (leaves PD power role untouched) */
    n = k70_ucsi_request_data_host(&u, out);
    assert(n == 12u + 48u + 4u && u.state == kUcsiSetDataHost);
    n = sendRead(K70_UCSI_CCI_COMMAND_COMPLETE, 0u);
    assert(u.state == kUcsiAckDataHost);
    n = sendRead(K70_UCSI_CCI_ACK_COMPLETE, 0u);
    assert(u.state == kUcsiAskStatus);
    /* Now partner is UFP (2 << 29) -> phone is data host! */
    uint32_t pdUfp = (1u << 19) | (3u << 16) | (2u << 29);
    n = sendRead(K70_UCSI_CCI_COMMAND_COMPLETE, pdUfp);
    n = sendRead(K70_UCSI_CCI_ACK_COMPLETE, 0u);
    assert(u.state == kUcsiReady && k70_ucsi_data_host(&u) == 1);
    printf("PASS K70Ucsi PD host-role swap: ver=0x%x gen=%u host_ready=%d\n",
           u.version, u.connection_generation, k70_ucsi_data_host(&u));
}

int main(void) {
    testSingleCellMiPpsAuth();
    testUcsiHostRoleSwap();
    return 0;
}
