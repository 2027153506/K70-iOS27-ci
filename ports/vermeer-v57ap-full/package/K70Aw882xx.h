/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Dual Awinic AW88261 SmartPA driver for Redmi K70 (vermeer / SM8550 / N11).
 *
 * Verified from K70 live DT (/proc/device-tree) and real /odm/firmware/aw882xx_acf.bin (3440 B)
 * plus live HyperOS sysfs register readback (2-0034/reg -> 0x00=0x2113):
 *   - Bus: QUP2 SE0 I2C (0x00880000), GPIO 0 (SDA) / GPIO 1 (SCL), 400 kHz.
 *   - Amp 0 (ch 0, Left / Top):    I2C 0x34, reset GPIO 182 (eGPIO), irq GPIO 98, spksw GPIO 68.
 *   - Amp 1 (ch 1, Right / Bottom): I2C 0x35, reset GPIO 183 (eGPIO), irq GPIO 99.
 *   - Audio interface: Secondary MI2S (GPIO 121-124), 48 kHz stereo 16-bit I2S slave.
 *   - Wire format: 8-bit register address, 16-bit BIG-ENDIAN data.
 */
#ifndef K70_AW882XX_H
#define K70_AW882XX_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AW88261_REG_ID        0x00u
#define AW88261_REG_SYSST     0x01u
#define AW88261_REG_SYSINT    0x02u
#define AW88261_REG_SYSINTM   0x03u
#define AW88261_REG_SYSCTRL   0x04u
#define AW88261_REG_SYSCTRL2  0x05u
#define AW88261_REG_I2SCTRL1  0x06u
#define AW88261_REG_I2SCTRL2  0x07u
#define AW88261_REG_I2SCTRL3  0x08u

#define AW88261_CHIP_ID       0x2113u

/* AW88261 / 0x2113 SYSST (0x01). CLKS is not BSTS. See the board
 * aw882xx_pid_2113_reg.h at 92a9fde479d3, fields 15 through 0. */
#define AW88261_SYSST_PLLS    (1u << 0)   /* PLL locked */
#define AW88261_SYSST_OTHS    (1u << 1)   /* Over-temperature */
#define AW88261_SYSST_BOPS    (1u << 2)   /* Brownout protection */
#define AW88261_SYSST_OCDS    (1u << 3)   /* Over-current */
#define AW88261_SYSST_CLKS    (1u << 4)   /* Clock stable */
#define AW88261_SYSST_NOCLKS  (1u << 5)   /* No I2S clock */
#define AW88261_SYSST_SWS     (1u << 8)   /* Switching active */
#define AW88261_SYSST_BSTS    (1u << 9)   /* Boost startup complete */
#define AW88261_SYSST_OVPS    (1u << 10)  /* Over-voltage */
#define AW88261_SYSST_BSTOCS  (1u << 11)  /* Boost over-current */
#define AW88261_SYSST_UVLS    (1u << 14)  /* Under-voltage */
#define AW88261_SYSST_OVP2S   (1u << 15)  /* Second over-voltage indicator */
#define AW88261_SYSST_CLOCK   (AW88261_SYSST_PLLS | AW88261_SYSST_CLKS)
#define AW88261_SYSST_OUTPUT  (AW88261_SYSST_CLOCK | AW88261_SYSST_SWS | AW88261_SYSST_BSTS)
#define AW88261_SYSST_ERRORS  (AW88261_SYSST_OTHS | AW88261_SYSST_BOPS | AW88261_SYSST_OCDS | \
                               AW88261_SYSST_OVPS | AW88261_SYSST_BSTOCS | AW88261_SYSST_UVLS | AW88261_SYSST_OVP2S)

/* SYSCTRL (0x04) control bits */
#define AW88261_SYSCTRL_PWDN       (1u << 0)
#define AW88261_SYSCTRL_AMPPD      (1u << 1)
#define AW88261_SYSCTRL_HMUTE      (1u << 8)
#define AW88261_SYSCTRL_ULS_HMUTE  (1u << 14)
/* OEM Music profile base SYSCTRL (0x3240) with PWDN/AMPPD/HMUTE/ULS_HMUTE toggled cleanly */
#define AW88261_SYSCTRL_ACTIVE     0x3240u
#define AW88261_SYSCTRL_MUTED      (AW88261_SYSCTRL_ACTIVE | AW88261_SYSCTRL_HMUTE | AW88261_SYSCTRL_ULS_HMUTE) /* 0x7340 */
#define AW88261_SYSCTRL_WAIT_PLL   (AW88261_SYSCTRL_MUTED | AW88261_SYSCTRL_AMPPD) /* 0x7342 */
#define AW88261_SYSCTRL_SLEEP      (AW88261_SYSCTRL_MUTED | AW88261_SYSCTRL_AMPPD | AW88261_SYSCTRL_PWDN) /* 0x7343 */

/* SYSCTRL2 (0x05): [9:6] counts 6 dB steps, [5:0] counts eighths
 * within one step (0..47). The original muted value encodes 90 dB. */
#define AW88261_SYSCTRL2_ACTIVE_0DB   0x0800u
#define AW88261_SYSCTRL2_ACTIVE_M6DB  0x0840u
#define AW88261_SYSCTRL2_ACTIVE_M24DB 0x0900u
#define AW88261_SYSCTRL2_MUTE         0x0bc0u /* matches live K70 2-0034 idle readback */

#define K70_AW_AMPS      2u
#define K70_AW_MAX_STEPS 72u

static inline uint8_t k70_aw_address(unsigned amp) { return amp == 0u ? 0x34u : 0x35u; }
static inline unsigned k70_aw_channel(unsigned amp) { return amp == 0u ? 0u : 1u; }
static inline uint16_t k70_aw_wire_value(uint32_t rx) {
    return (uint16_t)(((rx & 0xffu) << 8) | ((rx >> 8) & 0xffu));
}

enum { AwStepWrite = 1, AwStepRead = 2, AwStepDelayMs = 3 };
typedef struct {
    uint8_t op;
    uint8_t reg;
    uint16_t value;
} K70AwStep;

typedef struct {
    const K70AwStep *steps;
    unsigned count, index;
    uint16_t reads[4];
    unsigned read_count;
} K70AwRun;

enum { AwActTransfer = 1, AwActWait = 2, AwActFinished = 3 };
typedef struct {
    uint8_t bytes[4];
    uint32_t length;
    uint32_t read_length;
    uint32_t delay_ms;
} K70AwAction;

unsigned k70_aw_init_program(K70AwStep *out, unsigned channel);
unsigned k70_aw_power_up_program(K70AwStep *out, uint16_t sysctrl2_vol);
unsigned k70_aw_power_down_program(K70AwStep *out);
unsigned k70_aw_status_program(K70AwStep *out);

void k70_aw_run_start(K70AwRun *r, const K70AwStep *steps, unsigned count);
int k70_aw_run_next(K70AwRun *r, K70AwAction *a);
void k70_aw_run_result(K70AwRun *r, uint16_t value);

#ifdef __cplusplus
}
#endif
#endif
