// SPDX-License-Identifier: BSD-2-Clause-Patent
// Redmi K70 (vermeer / 23113RKC6C / SM8550) touch controller board facts (M0 live-device + live.dtb verified).
// Every constant names its verified provenance from reports/full-m0-k70-hw-inventory.md.
// NEVER uses fuxi's ldom6 rail: K70 AVDD is RPMh ldob2 (regulator-pm-humu-l2), VDD is ldob12 (regulator-pm-humu-l12).
#ifndef K70_TOUCH_BOARD_H
#define K70_TOUCH_BOARD_H
#include <stdint.h>

// ---- QUP1 SE4 (live.dtb: /soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/goodix@0) ----
#define KTB_QUP_WRAPPER_BASE 0x00ac0000ULL
#define KTB_SE_BASE 0x00a90000ULL
#define KTB_SE_SIZE 0x4000ULL
#define KTB_QUP_SMMU_SID 0xa3
#define KTB_SE_GIC_SPI 357

// ---- SPI parameters (live.dtb: spi-max-frequency = <15000000>, Mode 0) ----
#define KTB_SPI_MODE 0
#define KTB_SPI_HZ 12000000u       // 12 MHz bring-up rate (within K70 15 MHz DT max, clean DFS divisor)
#define KTB_SPI_MAX_HZ 15000000u

// ---- TLMM (Kalama/SM8550 REG_BASE 0x100000 -> 0x0F100000 + 0x1000*gpio) ----
#define KTB_TLMM_GPIO_BASE 0x0f100000ULL
#define KTB_GPIO_STRIDE 0x1000u
#define KTB_GPIO_SPI_MISO 44       // qup1_se4_l0
#define KTB_GPIO_SPI_MOSI 45       // qup1_se4_l1
#define KTB_GPIO_SPI_CLK 46        // qup1_se4_l2
#define KTB_GPIO_SPI_CS 47         // qup1_se4_l3 (pull-up)
#define KTB_GPIO_RESET 24          // live.dtb: goodix,reset-gpio = <&tlmm 24 0>
#define KTB_GPIO_IRQ 25            // live.dtb: goodix,irq-gpio = <&tlmm 25 0x2008> (edge/active-low)
#define KTB_TLMM_SUMMARY_GIC_SPI 208
#define KTB_TLMM_INTR_STATUS_OFF 0xcu

static inline uint64_t ktb_tlmm_ctl(unsigned gpio) { return KTB_TLMM_GPIO_BASE + (uint64_t)gpio * KTB_GPIO_STRIDE; }
static inline uint64_t ktb_tlmm_io(unsigned gpio) { return ktb_tlmm_ctl(gpio) + 4u; }

// ---- RPMh Power Rails (M0 live.dtb verified: NEVER use fuxi ldom6!) ----
// vdd-supply  -> /soc/apps_rsc@17a00000/drv@2/rpmh-regulator-ldob12/regulator-pm-humu-l12 (1.8 V)
// avdd-supply -> /soc/apps_rsc@17a00000/drv@2/rpmh-regulator-ldob2/regulator-pm-humu-l2  (3.0-3.2 V)
// Both cmd-db addresses MUST be resolved at runtime from AOP cmd-db @ 0x81c60000 via qcom_cmd_db_find().
#define KTB_VDD_RPMH_RESOURCE "ldob12"
#define KTB_VDD_MV 1800u
#define KTB_AVDD_RPMH_RESOURCE "ldob2"
#define KTB_AVDD_MV 3000u
#define KTB_VRM_REG_VOLTAGE 0x0u
#define KTB_VRM_REG_ENABLE 0x4u
#define KTB_VRM_REG_MODE 0x8u
#define KTB_VRM_MODE_HPM 7u
#define KTB_POWER_SETTLE_MS 10u

// ---- Physical panel & NativeHidInput domain ----
#define KTB_PANEL_W 1440u
#define KTB_PANEL_H 3200u
#define KTB_HID_X_MAX 30480u
#define KTB_HID_Y_MAX 20320u

#endif
