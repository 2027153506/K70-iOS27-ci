"""Simulate the actual event loop with the recorded T45 FAT configuration. No USB."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

import menu_dispatch as menu
from vermeer_map import FW, REPORT, ROOT, PORT, LAB, load, save, require, sha, digest, atomic

CHECK = PORT / 'host-idle-check.c'
RESULT = REPORT / 'recovery-menu-idle-20261215.json'


def compile_and_test(library, harness, fixture, blobs, extra_flags=()):
    edk = FW / 'Mu_Basecore/MdePkg/Include'
    with tempfile.TemporaryDirectory(dir=LAB) as folder:
        tmp = Path(folder)
        src = tmp / 'host.c'
        atomic(src, harness)
        exe = tmp / 'idle'
        obj = tmp / 'sparse.o'
        subprocess.run(['clang++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-I', menu.LONG.stage / 'drivers/RamBlock', '-c', PORT / 'host-ramdisk.cpp',
                        '-o', obj], check=True)
        args = ['clang', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror', '-DMDEPKG_NDEBUG',
                '-fshort-wchar', '-ffunction-sections', '-fdata-sections', '-Wl,-dead_strip',
                *extra_flags]
        for d in (edk, edk / 'AArch64', menu.LONG.stage / '.cache/xnu-work/pexpert',
                  menu.CODE, PORT, menu.PKG / 'Include', library):
            args.extend(['-I', d])
        subprocess.run([*args, src, fixture, library / 'Toml.c', library / 'Volume.c',
                        library / 'Kext.c', obj, '-o', exe], check=True)
        for name, blob in blobs.items():
            atomic(tmp / Path(name).name, blob)
        return subprocess.check_output([exe], cwd=tmp, text=True, timeout=35)


def inputs():
    ref = load(menu.LONG.evidence)
    require(sha(menu.LONG_IMAGE) == ref['sha256'] == load(REPORT / 'migration-45-boot.json')['sha256']
            and sha(menu.LONG_FAT) == ref['fat_sha256'], 'T45 trial mismatch')
    menu.wrapper(menu.LONG_IMAGE.read_bytes(), menu.LONG_FAT.read_bytes(), menu.MENU.read_bytes())
    blobs = menu.readback(menu.LONG_FAT)
    require(blobs[menu.CONFIG] == menu.CONFIG_DATA and
            {k: digest(v) for k, v in blobs.items()} == ref['members'], 'T45 FAT or parser changed')
    harness = menu.source()
    needle = b'K70ReadConfig(&volume);'
    require(harness.count(needle) == 1, 'menu fixture changed')
    return blobs, harness.replace(needle, needle + b' extern void K70IdleAudit(void); K70IdleAudit();')


def verify():
    previous = load(REPORT / 'migration-menu-dispatch.json')
    files = dict(previous['firmware_library'])
    for filename in ['Menu.c', 'Main.c']:
        files[filename] = sha(menu.LIB / filename)
    original = ROOT / 'src/UniXNU/package/UniXNUPkg/Library/UniXNULib'
    require(all(sha(menu.LIB / f) == sha(original / f) == h for f, h in files.items()),
            'upstream library drift')
    main = (menu.LIB / 'Main.c').read_text()
    require(main.count('Index  = UniXNUMenuRun (&Ui, &Config, Countdown);') == 1 and
            main.index('Status = UniXNUBootEntry (ImageHandle, &Config, &BootCopy);') <
            main.rindex('Countdown = FALSE;'), 'menu retry path differs')
    blobs, harness = inputs()
    output = compile_and_test(menu.LIB, harness, CHECK, blobs)
    require(all(s in output for s in ['40 ticks', '100 ticks', 'explicit keys',
            'injected WaitForEvent', 'stopped at DarwinEnter, no guest executed']), 'missing case')
    print(output, end='')
    return dict(host_only=True, hardware_cause_known=False, usb_used=False, guest_executed=False,
                fixture_sha256=sha(CHECK), harness_sha256=digest(harness),
                menu_library=files, image_sha256=sha(menu.LONG_IMAGE),
                config_sha256=digest(blobs[menu.CONFIG]), tick_ms=100,
                first_idle_choice='xnu', first_countdown_ticks=40,
                retry_without_physical_input_ticks=100, retry_without_physical_input_choice='xnu',
                manual_restart_after_wait_ticks=127, simulated_error_tick=25,
                simulated_error_without_input_choice='reset',
                simulated_error_with_physical_input_choice='xnu', output=output.strip().splitlines())


if __name__ == '__main__':
    os.umask(0o077)
    require(sys.argv[1:] in ([], ['--record']), 'usage: menu_idle.py [--record]')
    result = verify()
    if sys.argv[1:] == ['--record']:
        require(not RESULT.exists(), 'receipt exists')
        save(RESULT, result)
    else:
        require(load(RESULT) == result, 'idle replay differs')
