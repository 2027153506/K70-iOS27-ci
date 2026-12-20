/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* The K70 stock mixer programs four TDM slots. The K70 AudioReach
 * endpoint here is a 48 kHz, stereo, S16 secondary I2S sink.
 * Register fields are for chip ID 0x2113 only. Retain all board tuning,
 * gain limits and protection settings outside the digital interface. */
#ifndef K70_AW_LINK_H
#define K70_AW_LINK_H
#include "K70Aw882xx.h"

enum { K70AwI2sMode = 21, K70AwAll = (1u << K70_AW_AMPS) - 1u };
enum K70AwStage {
    K70AwOff, K70AwIdentify, K70AwFormat, K70AwClock, K70AwSwitch,
    K70AwLevel, K70AwUnmute, K70AwPlaying, K70AwShutdown
};
typedef struct {
    int (*read)(unsigned, uint8_t, uint16_t *);
    int (*write)(unsigned, uint8_t, uint16_t);
    void (*delay)(unsigned);
} K70AwBus;
typedef struct {
    unsigned stage, amp, known, ready, failed, shutdownFailure;
    uint16_t status[2], control[2], gain[2], serial[2][3];
} K70AwLink;

static inline int k70_aw_format(unsigned amp, uint8_t reg, uint16_t *value) {
    if (!value || amp >= K70_AW_AMPS) return 0;
    switch (reg) {
    case AW88261_REG_I2SCTRL1:
        /* Keep the profile's CFSEL and L/R. Philips I2S, 16 bits, 32fs, 48 kHz. */
        *value = (uint16_t)(0x3008u | ((amp + 1u) << 10));
        return 1;
    case AW88261_REG_I2SCTRL2:
        /* SLOT_NUM=0 selects stereo I2S, right and left slots 1 and 0. */
        *value = 0x0010u;
        return 1;
    case AW88261_REG_I2SCTRL3:
        /* Per-slot sync, receive only. Neither chip drives the feedback bus. */
        *value = (uint16_t)(0x0036u | amp);
        return 1;
    default:
        return 0;
    }
}

static inline int k70_aw_identify(K70AwLink *s, const K70AwBus *b) {
    s->stage = K70AwIdentify;
    s->known = s->ready = s->failed = s->shutdownFailure = 0;
    for (unsigned a = 0; a < K70_AW_AMPS; a++) {
        uint16_t id = 0;
        s->amp = a;
        if (!b->read(a, AW88261_REG_ID, &id) || id != AW88261_CHIP_ID) {
            s->failed |= 1u << a;
            return 0;
        }
        s->known |= 1u << a;
    }
    return 1;
}

static inline int k70_aw_both(const K70AwLink *s) {
    return s->known == K70AwAll && !s->failed && !s->shutdownFailure;
}

static inline int k70_aw_readback(K70AwLink *s, const K70AwBus *b, unsigned a,
                                  uint16_t control, uint16_t gain) {
    if (a >= K70_AW_AMPS || !k70_aw_both(s)) return 0;
    s->amp = a;
    if (!b->read(a, AW88261_REG_SYSCTRL, &s->control[a]) || s->control[a] != control ||
        !b->read(a, AW88261_REG_SYSCTRL2, &s->gain[a]) || s->gain[a] != gain) return 0;
    for (unsigned i = 0; i < 3; i++) {
        uint16_t expected;
        uint8_t reg = (uint8_t)(AW88261_REG_I2SCTRL1 + i);
        if (!k70_aw_format(a, reg, &expected) || !b->read(a, reg, &s->serial[a][i]) ||
            s->serial[a][i] != expected) return 0;
    }
    return 1;
}

/* Retract both channels even if a preceding transfer failed. Never try
 * to unmute after an unresolved fault. */
static inline int k70_aw_silence(K70AwLink *s, const K70AwBus *b) {
    s->ready = 0;
    if (s->known != K70AwAll) return 0;
    for (unsigned a = 0; a < K70_AW_AMPS; a++) {
        uint16_t ctrl = 0, gain = 0;
        int ok = b->write(a, AW88261_REG_SYSCTRL2, AW88261_SYSCTRL2_MUTE);
        ok &= b->write(a, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_MUTED);
        b->delay(1);
        ok &= b->write(a, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_SLEEP);
        ok &= b->read(a, AW88261_REG_SYSCTRL, &ctrl);
        ok &= b->read(a, AW88261_REG_SYSCTRL2, &gain);
        if (!ok || ctrl != AW88261_SYSCTRL_SLEEP || gain != AW88261_SYSCTRL2_MUTE)
            s->shutdownFailure |= 1u << a;
    }
    return !s->shutdownFailure;
}

static inline int k70_aw_fail(K70AwLink *s, const K70AwBus *b) {
    s->failed |= 1u << s->amp;
    (void)k70_aw_silence(s, b);
    return 0;
}

static inline int k70_aw_wait_status(K70AwLink *s, const K70AwBus *b, unsigned a, uint16_t mask) {
    s->amp = a;
    for (unsigned i = 0; i < 10; i++) {
        b->delay(2);
        if (!b->read(a, AW88261_REG_SYSST, &s->status[a])) return 0;
        const uint16_t status = s->status[a];
        if (status & AW88261_SYSST_ERRORS) return 0;
        if ((status & (mask | AW88261_SYSST_NOCLKS)) == mask) return 1;
    }
    return 0;
}

static inline int k70_aw_start_pair(K70AwLink *s, const K70AwBus *b) {
    if (!k70_aw_both(s) || s->ready) return 0;
    s->stage = K70AwFormat;
    for (unsigned a = 0; a < K70_AW_AMPS; a++)
        if (!k70_aw_readback(s, b, a, AW88261_SYSCTRL_SLEEP, AW88261_SYSCTRL2_MUTE))
            return k70_aw_fail(s, b);
    s->stage = K70AwClock;
    for (unsigned a = 0; a < K70_AW_AMPS; a++) {
        s->amp = a;
        if (!b->write(a, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_WAIT_PLL) ||
            !k70_aw_wait_status(s, b, a, AW88261_SYSST_CLOCK)) return k70_aw_fail(s, b);
    }
    s->stage = K70AwSwitch;
    for (unsigned a = 0; a < K70_AW_AMPS; a++) {
        s->amp = a;
        if (!b->write(a, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_MUTED) ||
            !k70_aw_wait_status(s, b, a, AW88261_SYSST_OUTPUT)) return k70_aw_fail(s, b);
    }
    s->stage = K70AwLevel;
    for (unsigned a = 0; a < K70_AW_AMPS; a++) {
        s->amp = a;
        if (!b->write(a, AW88261_REG_SYSCTRL2, AW88261_SYSCTRL2_ACTIVE_M24DB) ||
            !k70_aw_readback(s, b, a, AW88261_SYSCTRL_MUTED, AW88261_SYSCTRL2_ACTIVE_M24DB))
            return k70_aw_fail(s, b);
    }
    s->stage = K70AwUnmute;
    for (unsigned a = 0; a < K70_AW_AMPS; a++) {
        s->amp = a;
        if (!b->write(a, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_ACTIVE) ||
            !k70_aw_readback(s, b, a, AW88261_SYSCTRL_ACTIVE, AW88261_SYSCTRL2_ACTIVE_M24DB))
            return k70_aw_fail(s, b);
        s->ready |= 1u << a;
    }
    s->stage = K70AwPlaying;
    return 1;
}
#endif
