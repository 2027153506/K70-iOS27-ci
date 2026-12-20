"""K70 Full Bring-Up: Clean Isolated 8 GiB RAM SILICIUM_UEFI.fd Builder.

Builds an isolated UEFI firmware volume in build/vermeer-v57ap/full-bringup/uefi/
without touching src/*, private/*, day-bringup, or any sealed historical artifact:
  - Identical clean UniXNU + DarwinBoot PoC dc cvac + 64-descriptor GetMap headroom as day-bringup.
  - Expands MemoryMapLib.c "DRAM bank 2" at 0xA00000000 from 0x40000000 (1 GiB) to 0x100000000 (4 GiB),
    exposing contiguous [0x8C0000000, 0xB00000000) = 9 GiB inside K70's real 13 GiB high DRAM
    ([0x8C0000000, 0xC00000000) verified from live DTB) so iOS 27 can use 8 GiB owned_memory_size.
"""
import difflib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

import day_build_uefi as day
import display_trace as display
import handoff
from diagnostic_kernel import replace_once
from vermeer_firmware import BOARD, clang_bin
from vermeer_map import (DSC, DXE, FD, FW, LAB, MEM, REPORT, ROOT, UPSTREAM,
                         atomic, descriptors, digest, load, require, save, sha, toml)
from vermeer_menu import ESSENTIAL, inspect_fd

BASE = LAB / 'full-bringup/uefi'
EFI = BASE / 'firmware'
SHADOW = BASE / 'tree'
MODFD = EFI / FD.relative_to(FW)
DRIVER = SHADOW / 'drivers/DarwinBoot/DarwinBootPkg/Driver'
RESULT = REPORT / 'full-uefi-8gib-build.json'

OLD_BANK2 = '{"DRAM bank 2", 0xA00000000, 0x40000000, AddMem, SYS_MEM, SYS_MEM_CAP, Conv, WRITE_BACK_XN},'
NEW_BANK2 = '{"DRAM bank 2", 0xA00000000, 0x100000000, AddMem, SYS_MEM, SYS_MEM_CAP, Conv, WRITE_BACK_XN},'


def sync_and_stage():
    require(not BASE.is_symlink(), 'unsafe build dir')
    BASE.mkdir(parents=True, exist_ok=True)
    for src, dest in [
        (FW, EFI),
        (display.MENU_PKG, SHADOW / 'package/UniXNUPkg'),
        (handoff.CODE.parent.parent, SHADOW / 'drivers/DarwinBoot'),
    ]:
        require(not dest.is_symlink(), 'unsafe shadow dir')
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # APFS copy-on-write clone completes in ~1-2s vs ~5min for rsync over 50k EDK2 files.
        subprocess.run(['/bin/cp', '-cR', str(src.resolve()), str(dest)], check=True)
        for drop in (dest / 'Build', dest / '.git'):
            if drop.is_symlink() or drop.is_file():
                drop.unlink()
            elif drop.is_dir():
                shutil.rmtree(drop)
    require(sha(FD) == load(REPORT / 'vermeer-firmware.json')['fd_sha256'], 'baseline FD mismatch')
    require(all(sha(EFI / p) == sha(FW / p) for p in (MEM, DSC, DXE)), 'baseline board source mismatch')

    # Patch MemoryMapLib.c to widen DRAM bank 2 from 1 GiB to 4 GiB (total 9 GiB high DRAM window).
    mem_path = EFI / MEM
    mem_before = mem_path.read_text()
    mem_after = replace_once(mem_before, OLD_BANK2, NEW_BANK2)
    atomic(mem_path, mem_after.encode())

    diff = ''.join(difflib.unified_diff(mem_before.splitlines(True), mem_after.splitlines(True),
                                        'a/MemoryMapLib.c', 'b/MemoryMapLib.c'))
    for name, fn in (('DarwinBoot.c', day.darwinboot_patch), ('Entry.S', day.entry_s_patch)):
        before = (handoff.CODE / name).read_text()
        after = fn(before)
        atomic(DRIVER / name, after.encode())
        diff += ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), 'a/' + name, 'b/' + name))
    atomic(BASE / 'full-uefi-8gib.patch', diff.encode())
    print('PASS staged isolated 8 GiB UEFI sources (DRAM bank 2 = 4 GiB, window = 9 GiB)', flush=True)


def verify_8gib_fd():
    require(MODFD.is_file() and MODFD.stat().st_size == FD.stat().st_size and sha(MODFD) != sha(FD), 'unexpected FD output')
    efi_path = MODFD.parent.parent / 'AARCH64/DarwinBoot.efi'
    dis = subprocess.check_output(['llvm-objdump', '-d', str(efi_path)], text=True)
    lines = dis.splitlines()
    hits = [i for i, l in enumerate(lines) if l.rstrip().endswith('\tbr\tx1')]
    require(len(hits) == 1, 'expected unique br x1 in DarwinBoot.efi')
    window = '\n'.join(lines[max(0, hits[0] - 55):hits[0] + 1]).lower()
    require('dc\tcivac' in window and 'ic\tiallu' in window and 'dc\tcvac' in window
            and 'tlbi\tvmalle1' in window and window.index('ic\tiallu') < window.index('dc\tcvac') < window.index('msr\tsctlr_el1'),
            'DarwinEnter PoC verification failed')

    ux_bytes = (MODFD.parent.parent / 'AARCH64/UniXNU.efi').read_bytes()
    require(b'K70: end of RAM trial' not in ux_bytes, 'K70OneShot unexpectedly present in UniXNU.efi')

    # Verify binary descriptor table inside new FD matches patched EFI/MEM (with DRAM bank 2 = 4 GiB)
    raw = MODFD.read_bytes()
    desc = descriptors(EFI / MEM)
    bank2 = [area for name, area, _ in desc if name == 'DRAM bank 2']
    require(bank2 == [(0xA00000000, 0x100000000)], f'unexpected DRAM bank 2: {bank2}')
    marker = desc[0][0].encode()
    require(raw.count(marker) == 1, 'memory table marker missing in 8 GiB FD')
    pos = raw.index(marker)
    for i, (name, area, _) in enumerate(desc):
        label, addr, length = struct.unpack_from('<32sQQ', raw, pos + 72 * i)
        require(label.rstrip(b'\0') == name.encode() and (addr, length) == area, 'firmware memory range ' + name)

    rep = dict(
        fd_file=str(MODFD.relative_to(ROOT)),
        fd_bytes=MODFD.stat().st_size,
        fd_sha256=sha(MODFD),
        darwinboot_sha256=sha(efi_path),
        unixnu_sha256=sha(MODFD.parent.parent / 'AARCH64/UniXNU.efi'),
        dram_window=['0x8c0000000', '0x240000000'],
        owned_memory_target='0x200000000',
        memory_table_sha256=digest(raw[pos:pos + 72 * len(desc)]),
        poc_clean_verified=True,
        oneshot_removed=True,
        initrd_supported=True,
    )
    save(RESULT, rep)
    print(f'PASS built & verified isolated 8 GiB SILICIUM_UEFI.fd: {rep["fd_sha256"]}', flush=True)
    return rep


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
    return verify_8gib_fd()


if __name__ == '__main__':
    os.umask(0o077)
    if '--verify-only' in sys.argv:
        verify_8gib_fd()
    else:
        sync_and_stage()
        build_fd()
