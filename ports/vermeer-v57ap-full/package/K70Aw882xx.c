/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Redmi K70 (vermeer / N11) dual AW88261 SmartPA program generator & runner.
 * Register profiles extracted directly from K70's real /odm/firmware/aw882xx_acf.bin (Music profile,
 * desc[1] ch0 @ 0x34 and desc[6] ch1 @ 0x35), cross-verified against live HyperOS 2-0034/reg.
 */
#include "K70Aw882xx.h"

typedef struct { uint8_t reg; uint16_t val; } AwRegVal;

/* Channel 0 (0x34, Left / Top) — K70 OEM Music profile (desc[1], 58 registers) */
static const AwRegVal kK70AwCh0Music[] = {
    {0x39, 0x0000}, {0x03, 0xffff}, {0x04, AW88261_SYSCTRL_SLEEP}, {0x05, AW88261_SYSCTRL2_MUTE},
    {0x06, 0x34e8}, {0x07, 0x3020}, {0x08, 0x00f6}, {0x09, 0x6672},
    {0x0a, 0x0964}, {0x0b, 0x2590}, {0x0c, 0x1c64}, {0x0d, 0x005b},
    {0x0e, 0x4a9b}, {0x0f, 0x5264}, {0x10, 0xd008}, {0x11, 0x1f20},
    {0x12, 0x002b}, {0x13, 0x2102}, {0x14, 0xc003}, {0x15, 0x0643},
    {0x16, 0x000a}, {0x30, 0x866d}, {0x31, 0x7193}, {0x32, 0x4306},
    {0x33, 0x689b}, {0x34, 0x90dc}, {0x35, 0xd508}, {0x36, 0xa835},
    {0x37, 0xf184}, {0x38, 0x0800}, {0x3a, 0x8884}, {0x3b, 0x0666},
    {0x3c, 0x0ed2}, {0x3d, 0x0663}, {0x3e, 0x01ae}, {0x3f, 0x0505},
    {0x40, 0xffa0}, {0x51, 0x00f3}, {0x52, 0x3ee8}, {0x53, 0x8005},
    {0x54, 0x1748}, {0x55, 0x0202}, {0x56, 0x3800}, {0x57, 0x84c9},
    {0x58, 0x41d6}, {0x59, 0x0000}, {0x5a, 0x0000}, {0x5b, 0x01c0},
    {0x5c, 0x0049}, {0x60, 0x0fcd}, {0x61, 0x796c}, {0x62, 0x4a40},
    {0x63, 0x6077}, {0x64, 0x0053}, {0x65, 0x5ca1}, {0x66, 0x40f9},
    {0x67, 0x508e}, {0x68, 0x0048},
};

/* Channel 1 (0x35, Right / Bottom) — K70 OEM Music profile (desc[6], 58 registers) */
static const AwRegVal kK70AwCh1Music[] = {
    {0x39, 0x0000}, {0x03, 0xffff}, {0x04, AW88261_SYSCTRL_SLEEP}, {0x05, AW88261_SYSCTRL2_MUTE},
    {0x06, 0x38e8}, {0x07, 0x3111}, {0x08, 0x00f7}, {0x09, 0x6672},
    {0x0a, 0x0964}, {0x0b, 0x2590}, {0x0c, 0x1c64}, {0x0d, 0x005b},
    {0x0e, 0x4a9b}, {0x0f, 0x5264}, {0x10, 0xd008}, {0x11, 0x1f20},
    {0x12, 0x002b}, {0x13, 0x2102}, {0x14, 0xc003}, {0x15, 0x0643},
    {0x16, 0x000a}, {0x30, 0x866d}, {0x31, 0x7193}, {0x32, 0x4306},
    {0x33, 0x689b}, {0x34, 0x90dc}, {0x35, 0xd508}, {0x36, 0xa835},
    {0x37, 0xf184}, {0x38, 0x0800}, {0x3a, 0x8884}, {0x3b, 0x0666},
    {0x3c, 0x0ed2}, {0x3d, 0x0663}, {0x3e, 0x01ae}, {0x3f, 0x0505},
    {0x40, 0xffa0}, {0x51, 0x00f3}, {0x52, 0x3ee8}, {0x53, 0x8005},
    {0x54, 0x1748}, {0x55, 0x0202}, {0x56, 0x3800}, {0x57, 0x84c9},
    {0x58, 0x41d6}, {0x59, 0x0000}, {0x5a, 0x0000}, {0x5b, 0x01c0},
    {0x5c, 0x0049}, {0x60, 0x0fcd}, {0x61, 0x796c}, {0x62, 0x4a40},
    {0x63, 0x6077}, {0x64, 0x0053}, {0x65, 0x5ca1}, {0x66, 0x40f9},
    {0x67, 0x508e}, {0x68, 0x0048},
};

unsigned k70_aw_init_program(K70AwStep *out, unsigned channel)
{
    unsigned n = 0;
    /* Read chip ID (0x00 -> 0x2113) and initial SYSST (0x01) */
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_ID, 0};
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSST, 0};
    /* Write full 58-register K70 OEM profile (leaves amp cleanly muted & powered down) */
    const AwRegVal *tbl = (channel == 0u) ? kK70AwCh0Music : kK70AwCh1Music;
    const unsigned cnt = (unsigned)(sizeof(kK70AwCh0Music) / sizeof(kK70AwCh0Music[0]));
    for (unsigned i = 0; i < cnt; ++i) {
        out[n++] = (K70AwStep){AwStepWrite, tbl[i].reg, tbl[i].val};
    }
    /* Clear latched interrupt flags by reading SYSINT twice */
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSINT, 0};
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSINT, 0};
    return n;
}

unsigned k70_aw_power_up_program(K70AwStep *out, uint16_t sysctrl2_vol)
{
    unsigned n = 0;
    /* Follow mainline aw88261_dev_start: PWDN=0 -> 2ms -> AMPPD=0 -> 2ms -> read SYSST -> unmute -> set volume -> clear SYSINT */
    out[n++] = (K70AwStep){AwStepWrite, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_WAIT_PLL};
    out[n++] = (K70AwStep){AwStepDelayMs, 0, 2};
    out[n++] = (K70AwStep){AwStepWrite, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_MUTED};
    out[n++] = (K70AwStep){AwStepDelayMs, 0, 2};
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSST, 0};
    out[n++] = (K70AwStep){AwStepWrite, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_ACTIVE};
    out[n++] = (K70AwStep){AwStepWrite, AW88261_REG_SYSCTRL2, sysctrl2_vol ? sysctrl2_vol : AW88261_SYSCTRL2_ACTIVE_M6DB};
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSINT, 0};
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSINT, 0};
    return n;
}

unsigned k70_aw_power_down_program(K70AwStep *out)
{
    unsigned n = 0;
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSINT, 0};
    out[n++] = (K70AwStep){AwStepWrite, AW88261_REG_SYSCTRL2, AW88261_SYSCTRL2_MUTE};
    out[n++] = (K70AwStep){AwStepWrite, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_MUTED};
    out[n++] = (K70AwStep){AwStepDelayMs, 0, 1};
    out[n++] = (K70AwStep){AwStepWrite, AW88261_REG_SYSCTRL, AW88261_SYSCTRL_SLEEP};
    return n;
}

unsigned k70_aw_status_program(K70AwStep *out)
{
    unsigned n = 0;
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSST, 0};
    out[n++] = (K70AwStep){AwStepRead, AW88261_REG_SYSINT, 0};
    return n;
}

void k70_aw_run_start(K70AwRun *r, const K70AwStep *steps, unsigned count)
{
    r->steps = steps;
    r->count = count;
    r->index = 0;
    r->read_count = 0;
    for (unsigned i = 0; i < 4; ++i) r->reads[i] = 0;
}

int k70_aw_run_next(K70AwRun *r, K70AwAction *a)
{
    if (r->index >= r->count) return AwActFinished;
    const K70AwStep *s = &r->steps[r->index];
    if (s->op == AwStepDelayMs) {
        a->length = 0;
        a->read_length = 0;
        a->delay_ms = s->value;
        r->index++;
        return AwActWait;
    }
    if (s->op == AwStepRead) {
        a->bytes[0] = s->reg;
        a->length = 1;
        a->read_length = 2;
        a->delay_ms = 0;
        return AwActTransfer;
    }
    /* AwStepWrite: 8-bit reg + 16-bit big-endian data */
    a->bytes[0] = s->reg;
    a->bytes[1] = (uint8_t)(s->value >> 8);
    a->bytes[2] = (uint8_t)(s->value & 0xffu);
    a->length = 3;
    a->read_length = 0;
    a->delay_ms = 0;
    return AwActTransfer;
}

void k70_aw_run_result(K70AwRun *r, uint16_t value)
{
    if (r->index >= r->count) return;
    if (r->steps[r->index].op == AwStepRead && r->read_count < 4u) {
        r->reads[r->read_count++] = value;
    }
    r->index++;
}
