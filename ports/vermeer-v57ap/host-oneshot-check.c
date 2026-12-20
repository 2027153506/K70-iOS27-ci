// SPDX-License-Identifier: BSD-3-Clause
// Host only. The real one-shot menu is exercised with an inert boot callback.
#include "host-idle-check.c"

static unsigned attempts, dispatched, resets, close_count;
static EFI_STATUS result;
static EFI_RESET_TYPE requested;
static EFI_RUNTIME_SERVICES runtime;
EFI_RUNTIME_SERVICES *gRT = &runtime;

static void EFIAPI mock_reset(EFI_RESET_TYPE type, EFI_STATUS status, UINTN len, VOID *data) {
    assert((type == EfiResetCold || type == EfiResetShutdown) && status == EFI_SUCCESS);
    assert(len == 0 && !data);
    requested = type;
    assert(++resets == 1);
    // Return deliberately. If the firmware's reset call does not work,
    // the trial must still avoid calling the loader a second time.
}

static EFI_STATUS mock_attempt(EFI_HANDLE handle, UNIXNU_CONFIG *config, UNIXNU_ENTRY *entry) {
    assert(handle == &device && config == &cfg && ++dispatched == 1);
    if (entry->Type == UniXNUEntryAction) return RunAction(entry);
    assert(entry->Type == UniXNUEntryXnu && entry->Path == chosen->Path);
    assert(++attempts == 1);
    return result;
}

#define UniXNUBootEntry mock_attempt
#include "K70OneShot.h"
#undef UniXNUBootEntry

static EFI_STATUS EFIAPI fail_arm(EFI_EVENT event, EFI_TIMER_DELAY delay, UINT64 units) {
    assert(event == &tick_event && delay == TimerPeriodic && units == 1000000);
    return EFI_DEVICE_ERROR;
}

static EFI_STATUS EFIAPI count_close(EFI_EVENT event) {
    ++close_count;
    return timer_close(event);
}

static EFI_STATUS EFIAPI bad_index(UINTN n, EFI_EVENT *events, UINTN *index) {
    assert(active && events[0] == &tick_event);
    *index = n;
    return EFI_SUCCESS;
}

static void trial(int mode, unsigned boot, unsigned calls, unsigned reset, unsigned closed) {
    UNIXNU_UI ui = {0};
    ticks = resets = dispatched = attempts = close_count = 0;
    key_sent = active = FALSE;
    requested = EfiResetWarm;
    gST->ConIn = mode ? &input : NULL;
    physical = mode == 2;
    assert(K70RunOnce(&device, &cfg, &ui) == EFI_ABORTED);
    assert(!active && attempts == boot && calls == dispatched && reset == resets && closed == close_count);
    if (reset) assert(requested == (next_key == L'3' ? EfiResetShutdown : EfiResetCold));
}

void K70SingleAudit(void) {
    EFI_BOOT_SERVICES *saved = gBS;
    EFI_SIMPLE_TEXT_INPUT_PROTOCOL *con = gST->ConIn;
    EFI_BOOT_SERVICES mock = {0};
    mock.LocateHandleBuffer = locate_input;
    mock.HandleProtocol = input_path;
    mock.CreateEvent = timer_create;
    mock.SetTimer = timer_set;
    mock.WaitForEvent = wait_for_event;
    mock.CloseEvent = count_close;
    gBS = &mock;
    input.WaitForKey = &input_event;
    input.ReadKeyStroke = read_key;
    gRT->ResetSystem = mock_reset;
    key_tick = fail_tick = 999;
    EFI_STATUS statuses[] = {EFI_UNSUPPORTED, EFI_LOAD_ERROR, EFI_OUT_OF_RESOURCES,
                             EFI_NOT_FOUND, EFI_DEVICE_ERROR, EFI_COMPROMISED_DATA, EFI_SUCCESS};
    for (int kind = 0; kind < 3; ++kind) {
        for (unsigned i = 0; i < sizeof(statuses)/sizeof(*statuses); ++i) {
            result = statuses[i];
            trial(kind, 1, 1, 1, 1);
            assert(ticks == 40);
        }
        for (unsigned i = 0; i < 40; ++i) {
            fail_tick = i;
            trial(kind, 0, 0, 1, 1);
            assert(ticks == i);
        }
        fail_tick = 999;
    }
    puts("PASS 21 returning boot cases call loader once and request one reset; 120 wait failures skip loader");
    no_timer = TRUE;
    trial(2, 0, 0, 1, 0);
    no_timer = FALSE;
    mock.SetTimer = fail_arm;
    trial(1, 0, 0, 1, 1);
    mock.SetTimer = timer_set;
    mock.WaitForEvent = bad_index;
    trial(0, 0, 0, 1, 1);
    mock.WaitForEvent = wait_for_event;
    puts("PASS create, arm and invalid-event failures skip loader, close opened timer, request one reset");
    key_tick = 15;
    next_key = L'2';
    trial(2, 0, 1, 1, 1);
    next_key = L'3';
    trial(2, 0, 1, 1, 1);
    next_key = CHAR_CARRIAGE_RETURN;
    trial(2, 1, 1, 1, 1);
    next_key = 0;
    key_tick = 999;
    puts("PASS manual restart and shutdown actions preserved, enter attempts xnu once");
    cfg.Timeout = 0;
    trial(2, 0, 0, 1, 0);
    cfg.Timeout = 4;
    cfg.DefaultIndex = 2;
    trial(2, 0, 0, 1, 0);
    cfg.DefaultIndex = 0;
    chosen->VariableCount = 1;
    trial(2, 0, 0, 1, 0);
    chosen->VariableCount = 0;
    CHAR16 *path = chosen->Path;
    chosen->Path = L"bad";
    trial(2, 0, 0, 1, 0);
    chosen->Path = path;
    chosen->ConfirmCount = 1;
    trial(2, 0, 0, 1, 0);
    chosen->ConfirmCount = 0;
    gRT->ResetSystem = NULL;
    trial(0, 1, 1, 0, 1);
    gRT->ResetSystem = mock_reset;
    puts("PASS five changed configuration cases blocked, unavailable reset never repeats boot");
    gST->ConIn = con;
    gBS = saved;
}
