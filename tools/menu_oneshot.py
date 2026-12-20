"""Build an isolated, host-only K70 one-attempt diagnostic. No device transport."""
import difflib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import display_trace as display
from diagnostic_kernel import replace_once
from menu_idle import inputs, compile_and_test, RESULT as IDLE_RECEIPT
from vermeer_map import LAB, PORT, ROOT, REPORT, atomic, digest, load, require, save, sha

BASE = LAB / 'loader-oneshot'
HEADER = PORT / 'K70OneShot.h'
CHECK = PORT / 'host-oneshot-check.c'
RESULT = REPORT / 'recovery-oneshot-20261215.json'


def isolated():
    """Use the existing display builder with all its output roots relocated."""
    spec = importlib.util.spec_from_file_location('isolated_k70_build', display.__file__)
    d = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d)
    for key, value in vars(d).copy().items():
        if isinstance(value, Path) and value.is_relative_to(display.BASE):
            setattr(d, key, BASE / value.relative_to(display.BASE))
    d.OFFLINE = d.OUT / 'vermeer-oneshot-offline.img'
    d.RESULT = RESULT
    require(not BASE.is_symlink() and BASE.resolve().parent == LAB.resolve(), 'bad build path')
    for dest in [d.BASE, d.EFI, d.SHADOW, d.UI, d.DRIVER, d.MODFD, d.OUT, d.OFFLINE]:
        require(not dest.is_symlink() and dest.resolve().is_relative_to(BASE.resolve()),
                'invalid isolated output path')
    return d


def main_source(src):
    require(src.count('  Countdown = TRUE;') == 1 and src.endswith('  }\n}\n'), 'unexpected main loop')
    src = replace_once(src, '#include "Internal.h"', '#include "Internal.h"\n#include "K70OneShot.h"')
    src = replace_once(src, '  EFI_STATUS       Status;\n', '')
    src = src[:src.index('  UINTN            Index;')] + src[src.index('  //\n  // A boot manager'):]
    return src[:src.index('  Countdown = TRUE;')] + '  return K70RunOnce (ImageHandle, &Config, &Ui);\n}\n'


def menu_source(src):
    start = src.index('  Status = gBS->CreateEvent (EVT_TIMER')
    end = src.index('//\n// The Tools submenu', start)
    loop = replace_once(src[start:end], 'return Config->DefaultIndex;', 'return MAX_UINTN;')
    timer = 'gBS->SetTimer (Timer, TimerPeriodic, EFI_TIMER_PERIOD_MILLISECONDS (TICK_MS));'
    loop = replace_once(loop, timer, 'Status = ' + timer + '''
  if (EFI_ERROR (Status)) {
    gBS->CloseEvent (Timer);
    return MAX_UINTN;
  }''')
    loop = replace_once(loop, 'if (EFI_ERROR (Status)) {\n      break;',
                        'if (EFI_ERROR (Status) || (Signaled >= EventCount)) {\n      Selected = MAX_UINTN;\n      break;')
    return src[:start] + loop + src[end:]


def overlay(d, write=False):
    receipts = load(IDLE_RECEIPT)['menu_library']
    diff = ''
    for name, patch in [('Main.c', main_source), ('Menu.c', menu_source)]:
        original = d.LIB / name
        dest = d.UI / name
        require(sha(original) == receipts[name] and not dest.is_symlink(), 'different menu source')
        before = original.read_text()
        after = patch(before)
        if write:
            require(dest.read_text() in (before, after), 'unrecognized shadow copy')
            atomic(dest, after.encode())
        require(dest.read_text() == after, 'wrong one-shot code')
        diff += ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                            'a/' + name, 'b/' + name))
    if write:
        atomic(d.UI / HEADER.name, HEADER.read_bytes())
        atomic(BASE / 'oneshot.patch', diff.encode())
    require(sha(d.UI / HEADER.name) == sha(HEADER) and
            sha(BASE / 'oneshot.patch') == digest(diff.encode()), 'different one-shot policy')
    require((d.UI / 'Boot.c').read_text() == d.ui_patch((d.LIB / 'Boot.c').read_text())
            and (d.DRIVER / 'DarwinBoot.c').read_text() == d.loader_patch((d.CODE / 'DarwinBoot.c').read_text())
            and sha(d.UI / 'K70Progress.h') == sha(d.DRIVER / 'K70Progress.h') == sha(d.PROGRESS),
            'unexpected diagnostic code')


def build(d):
    require(not RESULT.exists(), 'sealed offline build exists')
    d.sync_sources()
    d.stage()
    overlay(d, write=True)
    d.build()


def rebuild(d):
    overlay(d)
    first = BASE / 'first-build'
    target = d.EFI / 'Build'
    require(not RESULT.exists() and not target.is_symlink() and not first.exists()
            and d.MODFD.is_file() and len(list((d.MODFD.parent.parent / 'AARCH64').glob('*.efi'))) == 56,
            'expected one unreleased, completed build')
    target.rename(first)
    d.build()


def simulate(d):
    overlay(d)
    blobs, harness = inputs()
    require(harness.count(b'K70IdleAudit') == 2, 'unexpected host harness')
    harness = harness.replace(b'K70IdleAudit', b'K70SingleAudit')
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        # Use the modified timer loop with the existing non-graphical host
        # dispatch fixture. The actual display build is checked separately.
        atomic(Path(tmp) / 'Menu.c', (d.UI / 'Menu.c').read_bytes())
        text = compile_and_test(d.LIB, harness, CHECK, blobs, ('-I', tmp))
    require(all(s in text for s in ['21 returning boot cases', '120 wait failures',
            'invalid-event failures', 'manual restart and shutdown', 'five changed configuration',
            'stopped at DarwinEnter, no guest executed']), 'missing test case')
    print(text, end='')
    return dict(host_only=True, physical_reset_tested=False, guest_executed=False,
                real_time_waits=False, event_loop_cases=153, harness_sha256=digest(harness),
                check_sha256=sha(CHECK), output=text.strip().splitlines())


def firmware_check(d):
    sealed = load(display.RESULT)
    require(sha(display.MODFD) == sealed['fd_sha256'] and sha(d.FDT) == sealed['dtb_sha256']
            and sha(d.LONG_FAT) == sealed['ramdisk_sha256']
            and all(sha(d.EFI / p) == sha(d.FW / p) for p in (d.MEM, d.DXE, d.DSC)),
            'unexpected baseline or board settings')
    prev, old_map = d.inspect_fd(display.MODFD.read_bytes())
    now, new_map = d.inspect_fd(d.MODFD.read_bytes())
    require(prev.keys() == now.keys() and len(now) == 7 and old_map == new_map,
            'changed UEFI layout or embedded modules')
    a, b = [p.parent.parent / 'AARCH64' for p in [display.MODFD, d.MODFD]]
    for name in now:
        require(sha(a / (name + '.efi')) == prev[name]['sha256'] and
                sha(b / (name + '.efi')) == now[name]['sha256'], 'embedded module mismatch')
    modules = lambda folder: {p.name: digest(d.text_section(p.read_bytes())) for p in folder.glob('*.efi')}
    left, right = modules(a), modules(b)
    require(len(left) == 56 and left.keys() == right.keys(), 'missing EFI executables')
    changed = sorted(k for k in left if left[k] != right[k])
    require(changed == ['UniXNU.efi'], 'changes outside the menu executable: ' + str(changed))
    require(sha(d.DRIVER / 'DarwinBoot.c') == sha(display.DRIVER / 'DarwinBoot.c')
            and sha(d.UI / 'Boot.c') == sha(display.UI / 'Boot.c')
            and sha(d.UI / 'K70Progress.h') == sha(display.UI / 'K70Progress.h'),
            'different loader code')
    clean = d.clean_build_comparison()
    clean['byte_identical_images'] = sum(
        sha(b / k) == sha(d.BASE / 'first-build/vermeerPkg/DEBUG_CLANGPDB/AARCH64' / k) for k in right)
    return dict(changed_text_since_display=changed, modules=now, memory_map_sha256=new_map,
                text_sha256=right, clean_rebuild=clean)


def pack(d, record):
    overlay(d)
    require(not record or (not d.OFFLINE.exists() and not RESULT.exists()), 'already recorded')
    simulation = simulate(d)
    checked = firmware_check(d)
    d.OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=d.OUT) as temp:
        tmp = Path(temp)
        ctx = SimpleNamespace(board={'firmware': {'config': 'vermeer'}}, tree=d.TREE, work=tmp)
        menu = tmp / 'empty/menu.img'
        d.bootimg.build(ctx, d.EFI, d.MODFD, d.FDT, output=menu)
        d.verify_image(menu.read_bytes(), d.MODFD.read_bytes(), d.FDT.read_bytes())
        first = tmp / 'a/image.img' if record else d.OFFLINE
        second = tmp / 'b/image.img'
        for target in ([first, second] if record else [second]):
            d.bootimg.build(ctx, d.EFI, d.MODFD, d.FDT, ramdisk=d.LONG_FAT, output=target)
        require(sha(first) == sha(second) and sha(first) not in
                {sha(display.OFFLINE), sha(d.LONG_IMAGE)}, 'stale or non-repeatable package')
        d.wrapper(first.read_bytes(), d.LONG_FAT.read_bytes(), menu.read_bytes())
        result = dict(file=str(d.OFFLINE.relative_to(ROOT)), bytes=first.stat().st_size,
                      sha256=sha(first), fd_sha256=sha(d.MODFD), dtb_sha256=sha(d.FDT),
                      ramdisk_sha256=sha(d.LONG_FAT), menu_patch_sha256=sha(BASE / 'oneshot.patch'),
                      header_sha256=sha(HEADER), display_patch_sha256=sha(BASE / 'visible-stages.patch'),
                      firmware=checked, menu=simulation, stages=d.LABELS, double_pack_equal=True,
                      attempted_on_device=False, hardware_verified=False, allow_flash=False,
                      internal_storage_driver=False, host_only=True, implicit_retries_on_return=0)
        if record:
            first.chmod(0o400)
            first.rename(d.OFFLINE)
            save(RESULT, result)
        else:
            require(result == load(RESULT), 'recorded proof changed')
        print('PASS offline-only single attempt image, 56 EFI code sections compared, original FAT and DTB')
        print('SHA-256', result['sha256'])


if __name__ == '__main__':
    os.umask(0o077)
    job = isolated()
    if sys.argv[1:] == ['build']:
        build(job)
    elif sys.argv[1:] == ['rebuild']:
        rebuild(job)
    elif sys.argv[1:] == ['simulate']:
        simulate(job)
    elif sys.argv[1:] in (['pack'], ['verify']):
        pack(job, sys.argv[1:] == ['pack'])
    else:
        raise SystemExit('usage: menu_oneshot.py build|rebuild|simulate|pack|verify')
