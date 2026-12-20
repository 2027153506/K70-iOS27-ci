"""Daytime K70 Bring-Up: Clean Isolated SILICIUM_UEFI.fd Builder.

Builds an isolated daytime UEFI firmware volume in build/vermeer-v57ap/day-bringup/uefi/
without touching src/*, private/*, or any sealed xnu-bringup/firmware artifact:
  - Upstream clean UniXNU (supports initrd / PackedRAMDisk / arbitrary timeout / full menu;
    removes K70OneShot restriction and K70Mark 10-second diagnostic stalls).
  - DarwinBoot Entry.S SM8550 PoC dc cvac self-clean before disabling caches/MMU.
  - DarwinBoot.c pre-ExitBootServices GetMap refresh with 64-descriptor headroom.
"""
import difflib
import json
import os
from pathlib import Path
import shutil
import subprocess

import display_trace as display
import handoff
from diagnostic_kernel import replace_once
from vermeer_firmware import BOARD, clang_bin
from vermeer_map import (DSC, DXE, FD, FW, LAB, MEM, REPORT, ROOT, UPSTREAM,
                         atomic, digest, load, require, save, sha, toml)
from vermeer_menu import inspect_fd

BASE = LAB / 'day-bringup/uefi'
EFI = BASE / 'firmware'
SHADOW = BASE / 'tree'
MODFD = EFI / FD.relative_to(FW)
DRIVER = SHADOW / 'drivers/DarwinBoot/DarwinBootPkg/Driver'
RESULT = REPORT / 'day-uefi-build.json'


def entry_s_patch(src):
    """Add SM8550 PoC cache-clean of DarwinEnter before disabling caches/MMU."""
    src = replace_once(src, 'ASM_FUNC(DarwinEnter)\n', 'ASM_FUNC(DarwinEnter)\n.Ldarwin_enter_start:\n')
    anchor = '  ic iallu\n  dsb sy\n  isb\n  mrs x4, sctlr_el1\n'
    clean = (
        '  ic iallu\n  dsb sy\n  isb\n'
        '  // Ensure DarwinEnter instructions reach PoC before disabling caches/MMU (SM8550).\n'
        '  adr x7, .Ldarwin_enter_start\n'
        '  adr x8, .Ldarwin_enter_end\n'
        '  sub x9, x6, #1\n'
        '  bic x7, x7, x9\n'
        '5:\n'
        '  dc cvac, x7\n'
        '  add x7, x7, x6\n'
        '  cmp x7, x8\n'
        '  b.lo 5b\n'
        '  dsb sy\n'
        '  mrs x4, sctlr_el1\n'
    )
    src = replace_once(src, anchor, clean)
    require(src.endswith('  br x1\n'), 'unexpected Entry.S tail')
    return src + '.Ldarwin_enter_end:\n'


def darwinboot_patch(src):
    """Add 64-descriptor GetMap headroom and pre-ExitBootServices refresh (no K70Mark stalls)."""
    src = replace_once(
        src,
        '    *Capacity = *Size + 32 * sizeof (EFI_MEMORY_DESCRIPTOR);\n',
        '    *Capacity = *Size + 64 * sizeof (EFI_MEMORY_DESCRIPTOR);\n',
    )
    old_loop = (
        '  for (Attempt = 0; Attempt < 3; Attempt++) {\n'
        '    MapSize = Capacity;\n'
        '    Status = gBS->GetMemoryMap (&MapSize, Map, &Key, &Stride, &Version);\n'
        '    if (EFI_ERROR (Status)) {\n'
        '      if (Attempt == 0) { goto Fail; }\n'
        '      CpuDeadLoop ();\n'
        '    }\n'
    )
    new_loop = (
        '  for (Attempt = 0; Attempt < 3; Attempt++) {\n'
        '    if (Attempt == 0) {\n'
        '      Status = GetMap (&Map, &Capacity, &MapSize, &Key, &Stride);\n'
        '    } else {\n'
        '      MapSize = Capacity;\n'
        '      Status = gBS->GetMemoryMap (&MapSize, Map, &Key, &Stride, &Version);\n'
        '    }\n'
        '    if (EFI_ERROR (Status)) {\n'
        '      if (Attempt == 0) { goto Fail; }\n'
        '      CpuDeadLoop ();\n'
        '    }\n'
    )
    src = replace_once(src, old_loop, new_loop)
    require('DarwinEnter (' in src and 'K70Mark' not in src, 'unexpected DarwinBoot.c state')
    return src


def sync_and_stage():
    require(not BASE.is_symlink(), 'unsafe build dir')
    for src, dest in [
        (FW, EFI),
        (display.MENU_PKG, SHADOW / 'package/UniXNUPkg'),
        (handoff.CODE.parent.parent, SHADOW / 'drivers/DarwinBoot'),
    ]:
        require(not dest.is_symlink(), 'unsafe shadow dir')
        dest.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ['/usr/bin/rsync', '-a', '--delete', '--exclude=.git', '--exclude=__pycache__',
             '--exclude=/Build', str(src.resolve()) + '/', str(dest) + '/'],
            check=True,
        )
    require(sha(FD) == load(REPORT / 'vermeer-firmware.json')['fd_sha256'], 'baseline FD mismatch')
    require(all(sha(EFI / p) == sha(FW / p) for p in (MEM, DSC, DXE)), 'baseline board source mismatch')

    diff = ''
    for name, fn in (('DarwinBoot.c', darwinboot_patch), ('Entry.S', entry_s_patch)):
        before = (handoff.CODE / name).read_text()
        after = fn(before)
        atomic(DRIVER / name, after.encode())
        diff += ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), 'a/' + name, 'b/' + name))
    atomic(BASE / 'day-uefi.patch', diff.encode())
    print('PASS staged clean daytime UEFI sources (clean UniXNU + PoC dc cvac + GetMap)', flush=True)


def build_fd():
    spec = toml(BOARD / 'board.toml')['firmware']
    defs = load(REPORT / 'vermeer-firmware.json')['defines']
    require(defs['MEMORY_PROTECTION'] == 'TRUE' and defs['ENABLE_SECUREBOOT'] == '1', 'firmware flags')
    conf = BASE / 'conf'
    conf.mkdir(exist_ok=True)
    edk = EFI / 'Mu_Basecore'
    tools = edk / 'BaseTools'
    for name in ('target', 'tools_def', 'build_rule'):
        shutil.copyfile(tools / 'Conf' / (name + '.template'), conf / (name + '.txt'))
    packages = ':'.join(item.format(uefi=EFI, edk2=edk, tree=SHADOW) for item in spec['packages'])
    epoch = subprocess.check_output(['git', '-C', UPSTREAM, 'log', '-1', '--format=%ct'], text=True).strip()
    env = dict(
        os.environ,
        WORKSPACE=str(EFI),
        EDK_TOOLS_PATH=str(tools),
        CONF_PATH=str(conf),
        PACKAGES_PATH=packages,
        PYTHON_COMMAND='python3',
        CLANG_BIN=clang_bin(LAB / 'toolchain'),
        SOURCE_DATE_EPOCH=epoch,
        PATH=os.pathsep.join([str(tools / 'Source/C/bin'), str(tools / 'BinWrappers/PosixLike'), os.environ['PATH']]),
    )
    args = ['build', '-p', spec['dsc'], '-a', 'AARCH64', '-b', 'DEBUG', '-t', 'CLANGPDB', '-n', '6']
    for k, v in defs.items():
        args.extend(['-D', k + '=' + v])
    subprocess.run(args, cwd=EFI, env=env, check=True)
    require(MODFD.stat().st_size == FD.stat().st_size and sha(MODFD) != sha(FD), 'unexpected FD output')

    # Disassemble DarwinBoot.efi to prove PoC dc cvac ordering.
    efi_path = MODFD.parent.parent / 'AARCH64/DarwinBoot.efi'
    dis = subprocess.check_output(['llvm-objdump', '-d', str(efi_path)], text=True)
    lines = dis.splitlines()
    hits = [i for i, l in enumerate(lines) if l.rstrip().endswith('\tbr\tx1')]
    require(len(hits) == 1, 'expected unique br x1 in DarwinBoot.efi')
    window = '\n'.join(lines[max(0, hits[0] - 55):hits[0] + 1]).lower()
    require('dc\tcivac' in window and 'ic\tiallu' in window and 'dc\tcvac' in window
            and 'tlbi\tvmalle1' in window and window.index('ic\tiallu') < window.index('dc\tcvac') < window.index('msr\tsctlr_el1'),
            'DarwinEnter PoC verification failed')

    # Verify UniXNU.efi does NOT contain K70OneShot / K70EndTrial strings.
    ux_bytes = (MODFD.parent.parent / 'AARCH64/UniXNU.efi').read_bytes()
    require(b'K70: end of RAM trial' not in ux_bytes, 'K70OneShot unexpectedly present in daytime UniXNU.efi')

    base_mods, base_map = inspect_fd(FD.read_bytes())
    new_mods, new_map = inspect_fd(MODFD.read_bytes())
    require(base_mods.keys() == new_mods.keys() and base_map == new_map, 'UEFI module layout or memory map drifted')

    rep = dict(
        fd_file=str(MODFD.relative_to(ROOT)),
        fd_bytes=MODFD.stat().st_size,
        fd_sha256=sha(MODFD),
        darwinboot_sha256=sha(efi_path),
        unixnu_sha256=sha(MODFD.parent.parent / 'AARCH64/UniXNU.efi'),
        poc_clean_verified=True,
        oneshot_removed=True,
        initrd_supported=True,
    )
    save(RESULT, rep)
    print(f'PASS built clean daytime SILICIUM_UEFI.fd: {rep["fd_sha256"]}', flush=True)
    return rep


if __name__ == '__main__':
    os.umask(0o077)
    sync_and_stage()
    build_fd()
