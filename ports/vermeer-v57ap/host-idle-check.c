// SPDX-License-Identifier: BSD-3-Clause
// macOS simulation only. Real UniXNU menu code, with deterministic events.
#include "menu-dispatch.c"
// Upstream DrawCountdown receives HasInput even though the renderer ignores it.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-parameter"
#include "Menu.c"
#pragma clang diagnostic pop

EFI_GUID gEfiSimpleTextInProtocolGuid, gEfiDevicePathProtocolGuid;
static EFI_SIMPLE_TEXT_INPUT_PROTOCOL input;
static UINTN ticks, fail_tick, key_tick, highlighted;
static BOOLEAN no_timer, physical, active, key_sent;
static UINT8 tick_event, input_event, device;
static CHAR16 next_key;

UINT64 EFIAPI MultU64x32(UINT64 a, UINT32 b) {
    assert(b == 0 || a <= MAX_UINT64 / b);
    return a * b;
}

static EFI_STATUS EFIAPI locate_input(EFI_LOCATE_SEARCH_TYPE type, EFI_GUID *id,
                                     VOID *filter, UINTN *n, EFI_HANDLE **handles) {
    assert(type == ByProtocol && id == &gEfiSimpleTextInProtocolGuid && filter == NULL);
    *handles = malloc(sizeof(EFI_HANDLE));
    assert(*handles);
    (*handles)[0] = &device;
    *n = 1;
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI input_path(EFI_HANDLE h, EFI_GUID *id, VOID **out) {
    assert(h == &device && id == &gEfiDevicePathProtocolGuid);
    if (!physical) return EFI_NOT_FOUND;
    *out = &device;
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI timer_create(UINT32 type, EFI_TPL tpl, EFI_EVENT_NOTIFY notify,
                                      VOID *context, EFI_EVENT *out) {
    assert(type == EVT_TIMER && tpl == TPL_CALLBACK && !notify && !context && !active);
    if (no_timer) return EFI_OUT_OF_RESOURCES;
    *out = &tick_event;
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI timer_set(EFI_EVENT e, EFI_TIMER_DELAY delay, UINT64 interval) {
    assert(e == &tick_event);
    if (delay == TimerCancel) {
        assert(!interval && active);
        active = FALSE;
    } else {
        assert(delay == TimerPeriodic && interval == 1000000 && !active);
        active = TRUE;
    }
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI timer_close(EFI_EVENT e) {
    assert(e == &tick_event && !active);
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI wait_for_event(UINTN n, EFI_EVENT *events, UINTN *selected) {
    assert(active && ticks < 200 && events[0] == &tick_event);
    assert(gST->ConIn ? (n == 2 && events[1] == &input_event) : n == 1);
    if (ticks == fail_tick) return EFI_DEVICE_ERROR;
    if (ticks == key_tick && !key_sent) {
        assert(n == 2);
        *selected = 1;
    } else {
        ticks++;
        *selected = 0;
    }
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI read_key(EFI_SIMPLE_TEXT_INPUT_PROTOCOL *self, EFI_INPUT_KEY *key) {
    assert(self == &input && !key_sent);
    *key = (EFI_INPUT_KEY){.ScanCode = 0, .UnicodeChar = next_key};
    key_sent = TRUE;
    return EFI_SUCCESS;
}

VOID UniXNUUiDrawFrame(UNIXNU_UI *ui, UNIXNU_CONFIG *config) {
    assert(ui && config == &cfg);
}
VOID UniXNUUiDrawEntry(UNIXNU_UI *ui, UNIXNU_CONFIG *config, UINTN index, BOOLEAN selected) {
    assert(ui && config == &cfg && index < cfg.EntryCount);
    if (selected) highlighted = index;
}
VOID UniXNUUiDrawStatus(UNIXNU_UI *ui, UINTN row, CONST CHAR16 *text) {
    assert(ui && row <= 2 && text);
}

// kind 0: no ConIn, 1: ConSplitter only, 2: input with a device path.
static UINTN run_menu(int kind, BOOLEAN first, UINTN error, UINTN at, CHAR16 key) {
    UNIXNU_UI ui = {0};
    ticks = 0;
    fail_tick = error;
    key_tick = at;
    next_key = key;
    key_sent = FALSE;
    highlighted = MAX_UINTN;
    physical = kind == 2;
    gST->ConIn = kind ? &input : NULL;
    UINTN index = UniXNUMenuRun(&ui, &cfg, first);
    assert(!active && index < cfg.EntryCount);
    return index;
}

void K70IdleAudit(void) {
    EFI_BOOT_SERVICES *saved = gBS;
    EFI_SIMPLE_TEXT_INPUT_PROTOCOL *con = gST->ConIn;
    EFI_BOOT_SERVICES mock = {0};
    mock.LocateHandleBuffer = locate_input;
    mock.HandleProtocol = input_path;
    mock.CreateEvent = timer_create;
    mock.SetTimer = timer_set;
    mock.WaitForEvent = wait_for_event;
    mock.CloseEvent = timer_close;
    gBS = &mock;
    input.WaitForKey = &input_event;
    input.ReadKeyStroke = read_key;
    assert(cfg.FallbackTimeout == 10 && cfg.Entries[1].Action == UniXNUActionReset);
    for (int kind = 0; kind < 3; kind++) {
        assert(run_menu(kind, TRUE, 999, 999, 0) == 0 && ticks == 40);
        assert(highlighted == (kind == 2 ? 0 : 1));
    }
    puts("PASS initial countdown selects xnu after 40 ticks in all three input configurations");
    for (int kind = 0; kind < 2; kind++) {
        assert(run_menu(kind, FALSE, 999, 999, 0) == 0 && ticks == 100);
    }
    assert(run_menu(2, FALSE, 999, 127, L'2') == 1 && key_sent && ticks == 127);
    puts("PASS original retry: no physical input selects xnu again after 100 ticks; physical input still waiting at 127");
    assert(run_menu(1, TRUE, 999, 25, CHAR_CARRIAGE_RETURN) == 0 && key_sent && ticks == 25);
    assert(run_menu(2, TRUE, 999, 13, L'2') == 1 && key_sent && ticks == 13);
    assert(run_menu(2, TRUE, 999, 12, L'3') == 2 && key_sent && ticks == 12);
    puts("PASS explicit keys: enter selects default after rotation; 2 selects restart, 3 power off");
    assert(run_menu(0, TRUE, 25, 999, 0) == 1 && ticks == 25);
    assert(run_menu(2, TRUE, 25, 999, 0) == 0 && ticks == 25);
    no_timer = TRUE;
    assert(run_menu(2, TRUE, 999, 999, 0) == 0 && ticks == 0);
    no_timer = FALSE;
    puts("PASS injected WaitForEvent error at tick 25 returns current selection; timer creation failure returns default");
    gST->ConIn = con;
    gBS = saved;
}
