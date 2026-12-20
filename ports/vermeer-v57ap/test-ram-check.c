// SPDX-License-Identifier: BSD-3-Clause
// Host-only console sink. No actual wait or reset from this harness.
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static char output[2048];
static size_t index_out;
static bool waited;
extern void k70_xnu_console_checkpoint(void);
void vcputc(char c) {
    assert(!waited && index_out + 1 < sizeof(output));
    output[index_out++] = c;
}
void k70_wait(void) {
    assert(!waited);
    assert(strstr(output, "XNU CONSOLE REACHED   [K70-C12]\r\n"));
    assert(strstr(output, "INTERNAL STORAGE OFF   |   RESET IN 12s\r\n"));
    waited = true;
}
void k70_reset(void) {
    assert(waited);
    puts(output);
    puts("PASS checkpoint display, one wait and one simulated reset");
    exit(0);
}
int main(void) {
    k70_xnu_console_checkpoint();
    return 1;
}
