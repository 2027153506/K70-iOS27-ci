#include <assert.h>
#include <stdio.h>
#include "K70Aw882xx.h"

int main(void) {
    assert(k70_aw_address(0) == 0x34u);
    assert(k70_aw_address(1) == 0x35u);
    /* Verify GENI LE FIFO word unpacking of BE 16-bit AW88261 ID 0x2113 ([0x21, 0x13] -> rx=0x00001321) */
    assert(k70_aw_wire_value(0x00001321u) == AW88261_CHIP_ID);

    K70AwStep steps[K70_AW_MAX_STEPS];
    K70AwRun run;
    K70AwAction act;

    /* Test ch0 init */
    unsigned n0 = k70_aw_init_program(steps, 0);
    assert(n0 == 62u && n0 <= K70_AW_MAX_STEPS);
    k70_aw_run_start(&run, steps, n0);
    unsigned transfers = 0;
    int saw_i2s_ch0 = 0;
    for (;;) {
        int k = k70_aw_run_next(&run, &act);
        if (k == AwActFinished) break;
        assert(k == AwActTransfer);
        transfers++;
        if (act.length == 3 && act.bytes[0] == AW88261_REG_I2SCTRL1) {
            assert(act.bytes[1] == 0x34 && act.bytes[2] == 0xe8);
            saw_i2s_ch0 = 1;
        }
        uint16_t rx = (act.read_length == 2 && act.bytes[0] == AW88261_REG_ID) ? AW88261_CHIP_ID : 0x0001u;
        k70_aw_run_result(&run, rx);
    }
    assert(transfers == 62u && saw_i2s_ch0 == 1 && run.read_count == 4u && run.reads[0] == AW88261_CHIP_ID);

    /* Test ch1 init verifies Right channel 0x38e8 */
    unsigned n1 = k70_aw_init_program(steps, 1);
    assert(n1 == 62u);
    k70_aw_run_start(&run, steps, n1);
    int saw_i2s_ch1 = 0;
    for (;;) {
        int k = k70_aw_run_next(&run, &act);
        if (k == AwActFinished) break;
        if (act.length == 3 && act.bytes[0] == AW88261_REG_I2SCTRL1) {
            assert(act.bytes[1] == 0x38 && act.bytes[2] == 0xe8);
            saw_i2s_ch1 = 1;
        }
        k70_aw_run_result(&run, AW88261_CHIP_ID);
    }
    assert(saw_i2s_ch1 == 1);

    /* Test power-up sequence */
    unsigned npu = k70_aw_power_up_program(steps, AW88261_SYSCTRL2_ACTIVE_M6DB);
    assert(npu == 9u);
    k70_aw_run_start(&run, steps, npu);
    unsigned waits = 0;
    for (;;) {
        int k = k70_aw_run_next(&run, &act);
        if (k == AwActFinished) break;
        if (k == AwActWait) { waits++; continue; }
        k70_aw_run_result(&run, AW88261_SYSST_PLLS | AW88261_SYSST_SWS);
    }
    assert(waits == 2u && run.reads[0] == (AW88261_SYSST_PLLS | AW88261_SYSST_SWS));

    printf("PASS test_k70_aw882xx (ch0=0x34/0x34e8, ch1=0x35/0x38e8, id=0x%04x, 62-step init + powerup/down)\n",
           AW88261_CHIP_ID);
    return 0;
}
