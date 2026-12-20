"""Daytime K70 Bring-Up Step 4: Full Native iOS 27.0.1 (24A446 / V57AP) Builder & Packer.

Isolated in build/vermeer-v57ap/day-bringup/ios27-build/ — never modifies src/*, private/*,
or any of the 6 sealed SHA-256 manifests.
"""
import copy
import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import diagnostic_kernel as base
import handoff
from iphone import ARGS, DRIVER, PHONE, POLICY, PROFILE, check_policies, link
from prelink_phone import build as prelink
from ram_trial import CONFIG, MACHO, wrapper
from unixnu.devicetree import generate
from unixnu.payload import check_args, check_native_root, write_volume
from vermeer_map import (FDT, HW, LAB, REPORT, ROOT, TREE, WINDOW,
                         atomic, digest, load, require, save, sha)
from vermeer_menu import bootimg, verify_image
from vermeer_payload import parse_adt, policies, readback, trust_bundle

FUXI = ROOT / 'src/UniXNU-fuxi'
DAY_SRC = ROOT / 'ports/vermeer-v57ap-day'
AREA = LAB / 'day-bringup/ios27-build'
DEV = AREA / 'vermeer'
OUT = AREA / 'out/vermeer' / PHONE / 'vermeer'
STAGE = OUT / 'tree'
KERNEL = OUT / 'kernel/kernel.macho'
PACK_OUT = AREA / 'pack'
# 本机适配：种子容量由 tools/local_machine.py 定值，文件名随之变化，
# 不再用上游写死的 30 GiB。
import local_machine as _lm
DATA_GIB = _lm.data_capacity_gib()
DATA_SEED = LAB / 'day-bringup/ios27' / f'vermeer-data-{DATA_GIB}gib.dbr'
DATA_REPORT = LAB / 'day-bringup/ios27' / f'vermeer-data-{DATA_GIB}gib.json'

DAY_EFI_ROOT = LAB / 'day-bringup/uefi/firmware'
DAY_FD = DAY_EFI_ROOT / 'Build/vermeerPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd'
DAY_UEFI_REPORT = REPORT / 'day-uefi-build.json'

import local_machine as _lm
# 本机适配：沿用旧 iOS 26 工程已实测的 8 GiB 方案（交接.md + build-early10.py）。
OWNED_MEMORY_SIZE = _lm.OWNED_MEMORY_SIZE
SYNTHETIC_CHIP_ID = '4b37305635374150'  # Non-zero synthetic 64-bit platform seed for AKS wrapping

ARGS_IOS27 = [
    '-D', str(DEV), '--os', PHONE, '--out', str(AREA / 'out'), *ARGS[6:],
    '--local-module', 'driver:ShengUfs=' + str(DEV / 'drivers/ShengUfs'),
]

FUXI_CORE_PATCHES = (
    'armcpu-platform-sleep-hook.patch',
    'prelinked-corecrypto-start.patch',
    'fuxi-jetsam-thread-wake-guard.patch',
    'fuxi-shared-region-size.patch',
    'fuxi-ios27-bringup.patch',
    'fuxi-dyld-pager-source-release.patch',
    'fuxi-watchdog-policy.patch',
    'fuxi-cpu-idle.patch',
    'fuxi-staged-apps-union.patch',
    'fuxi-8gib-bootstrap-tables.patch',
    'fuxi-jetsam-floor.patch',
    'fuxi-dataprotect-create.patch',
    'fuxi-vmm-present-proc-filter.patch',
    'fuxi-virtual-timebase-24m.patch',
    'fuxi-union-root-fsid.patch',
)

V57AP_TEXT_FIXUPS = [
    # QuartzCore -[CASecureIndicatorLayer _copyRenderLayer:layerFlags:commitFlags:]: skip Exclave/SIL check
    'dyld_shared_cache_arm64e.01,416f058,21020054,11000014',
    # UIKitCore dictation availability storm / loop fixups
    'dyld_shared_cache_arm64e.01,4c8e65c,17010037,08000014',
    'dyld_shared_cache_arm64e.01,4702038,c0120034,96000014',
    'dyld_shared_cache_arm64e.01,4c191dc,40030037,00130037',
]

IOS27_BASE_ARGS = (
    'debug=0x14e',
    'use_contiguous_hint=0',
    'kt_fixed_zones=120',
    '-no_slto_panic',
    'sched_preemption_disable_debug_mode=0',
    'interrupt-masked-debug-mode=0',
    'sheng-smp=1',
    'armcpu-spi-ipi=1',
    'armcpu-self-ipi=1',
    'jetsam-min-mb=128',
    'native-source-storage=1',
    'native-ufs-root=1',
    'vermeer-root-partition=unixnu',
    'data-persist=2',
    'owner-staged-apps=1',
    '-apfs_shared_datavolume',
    'no-lc=1',
    'owner-dataprotect=1',
    'disable-watchdogd=1',
    'lite=1',
    'disable-jobs=com.apple.cameracaptured',
    'vm_compressor=2',
    'offline-mobile-graphics-load=1',
    'offline-legacy-register=1',
    'offline-legacy-gop=1',
    'offline-legacy-unit-scale=3',
    'offline-legacy-pm=1',
    'offline-legacy-validate=1',
    'offline-legacy-transfer=1',
    'offline-legacy-cpu-present=1',
    'offline-legacy-phase=4',
    'sheng-vsync=60',
    'offline-key-events=1',
    'aks=1',
    'aks-sls=3',
    'vermeer_usb=1',
    # 本机适配：DarwinBoot 需要 window-auto=0 才能落在实测高位 span，
    # memory-outside=1 让内核采用低 2 GiB 之外的已保留段（与旧工程一致）。
    *_lm.EXTRA_KERNEL_ARGS,
)

VARIANTS = {
    'ios27-install': dict(
        title='K70 Native iOS 27.0.1 (Install Data 180s)',
        args=(*IOS27_BASE_ARGS, 'sheng-data-reset=1', 'k70_reset_s=180'),
        image=PACK_OUT / 'vermeer-day-ios27-install.img',
        fat=PACK_OUT / 'day-ios27-install.fat',
        report=REPORT / 'day-ios27-install-build.json',
        volume_label='K70IOS27N',
        watchdog_s=180,
        owned_memory_size=OWNED_MEMORY_SIZE,
        panic_screen=False,
    ),
    'ios27-timed': dict(
        title='K70 Native iOS 27.0.1 (Timed 180s)',
        args=(*IOS27_BASE_ARGS, 'k70_reset_s=180'),
        image=PACK_OUT / 'vermeer-day-ios27-timed.img',
        fat=PACK_OUT / 'day-ios27-timed.fat',
        report=REPORT / 'day-ios27-timed-build.json',
        volume_label='K70IOS27T',
        watchdog_s=180,
        owned_memory_size=OWNED_MEMORY_SIZE,
        panic_screen=False,
    ),
    'ios27-interactive': dict(
        title='K70 Native iOS 27.0.1 (Interactive)',
        args=(*IOS27_BASE_ARGS, 'k70_reset_s=0'),
        image=PACK_OUT / 'vermeer-day-ios27-interactive.img',
        fat=PACK_OUT / 'day-ios27-interactive.fat',
        report=REPORT / 'day-ios27-interactive-build.json',
        volume_label='K70IOS27I',
        watchdog_s=0,
        owned_memory_size=OWNED_MEMORY_SIZE,
        panic_screen=False,
    ),
    'ios27-diag-1g': dict(
        title='K70 Native iOS 27.0.1 (Diag 1GiB)',
        args=(*IOS27_BASE_ARGS, 'k70_reset_s=90'),
        image=PACK_OUT / 'vermeer-day-ios27-diag-1g.img',
        fat=PACK_OUT / 'day-ios27-diag-1g.fat',
        report=REPORT / 'day-ios27-diag-1g-build.json',
        volume_label='K70IOS27D',
        watchdog_s=90,
        owned_memory_size=0x40000000,
        panic_screen=False,
    ),
    'ios27-diag-2g': dict(
        title='K70 Native iOS 27.0.1 (Diag 2GiB)',
        args=(*IOS27_BASE_ARGS, 'k70_reset_s=180'),
        image=PACK_OUT / 'vermeer-day-ios27-diag-2g.img',
        fat=PACK_OUT / 'day-ios27-diag-2g.fat',
        report=REPORT / 'day-ios27-diag-2g-build.json',
        volume_label='K70IOS272',
        watchdog_s=180,
        owned_memory_size=0x80000000,
        panic_screen=False,
    ),
    'ios27-min': dict(
        title='K70 Native iOS 27.0.1 (Min Binary Search)',
        args=(
            '-v', 'serial=3', 'debug=0x14e', 'use_contiguous_hint=0',
            'kt_fixed_zones=120', '-no_slto_panic',
            'sched_preemption_disable_debug_mode=0', 'interrupt-masked-debug-mode=0',
            'vermeer_usb=1', 'k70_reset_s=45', 'sheng-smp=1',
            'armcpu-spi-ipi=1', 'armcpu-self-ipi=1',
            'timebase-hz=0', 'timebase-user=0',
        ),
        image=PACK_OUT / 'vermeer-day-ios27-min.img',
        fat=PACK_OUT / 'day-ios27-min.fat',
        report=REPORT / 'day-ios27-min-build.json',
        volume_label='K70IOS27M',
        watchdog_s=45,
        owned_memory_size=0x40000000,
        panic_screen=True,
        minimal_adt=True,
    ),
    'ios27-oracle': dict(
        title='K70 Native iOS 27.0.1 (4-Stage Timing Oracle)',
        args=(
            '-v', 'serial=3', 'debug=0x14e', 'use_contiguous_hint=0',
            'kt_fixed_zones=120', '-no_slto_panic',
            'sched_preemption_disable_debug_mode=0', 'interrupt-masked-debug-mode=0',
            'vermeer_usb=1', 'k70_reset_s=45', 'sheng-smp=1',
            'armcpu-spi-ipi=1', 'armcpu-self-ipi=1',
            'timebase-hz=0', 'timebase-user=0',
        ),
        image=PACK_OUT / 'vermeer-day-ios27-oracle.img',
        fat=PACK_OUT / 'day-ios27-oracle.fat',
        report=REPORT / 'day-ios27-oracle-build.json',
        volume_label='K70IOS27O',
        watchdog_s=45,
        owned_memory_size=0x40000000,
        panic_screen=True,
        minimal_adt=True,
        stage_oracle=True,
    ),
}


def generate_usb_patch():
    xnu_base = base.STAGE / '.cache/xnu-work'
    parts = []
    for fname, dest_name in (
        ('k70_log_ring.h', 'k70_log_ring.h'),
        ('k70_usb_protocol.h', 'k70_usb_protocol.h'),
        ('k70_day_debug.c', 'k70_night_debug.c'),
        ('k70_ios27_usb.c', 'k70_night_usb.c'),
    ):
        content = (DAY_SRC / fname).read_text()
        rel = 'bsd/dev/' + dest_name
        parts.append(''.join(difflib.unified_diff([], content.splitlines(True), '/dev/null', 'b/' + rel)))

    rel = 'bsd/conf/files'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        'bsd/dev/memdev.c\t\t\tstandard\n',
        'bsd/dev/k70_night_debug.c\t\tstandard\n'
        'bsd/dev/k70_night_usb.c\t\t\tstandard\n'
        'bsd/dev/memdev.c\t\t\tstandard\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    rel = 'osfmk/console/serial_console.c'
    orig = (xnu_base / rel).read_text()
    # Capture console_write & console_write_unbuffered BEFORE `if (disableConsoleOutput) return;`
    # so graphics mode (v_display=1) streams 100% of kernel printf/IOLog/panic live over USB CDC ACM!
    mod = base.replace_once(
        orig,
        'console_write(char *str, int size)\n{\n\tif (disableConsoleOutput) {\n',
        'console_write(char *str, int size)\n{\n'
        '\textern void k70_debug_append(const char *, int);\n'
        '\tif (str != NULL && size > 0) {\n'
        '\t\tk70_debug_append(str, size);\n'
        '\t}\n'
        '\tif (disableConsoleOutput) {\n',
    )
    mod = base.replace_once(
        mod,
        'console_write_unbuffered(char c)\n{\n\tif (disableConsoleOutput) {\n',
        'console_write_unbuffered(char c)\n{\n'
        '\textern void k70_debug_append(const char *, int);\n'
        '\tk70_debug_append(&c, 1);\n'
        '\tif (disableConsoleOutput) {\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    rel = 'osfmk/kern/debug.c'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        'panic_spin_forever(void)\n{\n\tfor (;;) {\n',
        'panic_spin_forever(void)\n{\n'
        '#if DEVELOPMENT\n'
        '\textern void k70_panic_drain_and_reset(void);\n'
        '\tk70_panic_drain_and_reset();\n'
        '#endif\n'
        '\tfor (;;) {\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    rel = 'pexpert/arm/pe_kprintf.c'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        'serial_putc_crlf(char c)\n{\n\tif (c == \'\\n\') {\n',
        'serial_putc_crlf(char c)\n{\n'
        '\textern void k70_debug_append(const char *, int);\n'
        '\tk70_debug_append(&c, 1);\n'
        '\tif (c == \'\\n\') {\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    # Fix AB-BA deadlock between OSKext::sKextLock and OSMetaClass::sStalledClassesLock:
    # OSKext::start() takes sKextLock -> preModLoad(sStalledClassesLock), whereas deferred
    # probes (NetworkStackProbe, SoftwareAesProbe, KeyStoreProbe, SourceStorage, LegacyDisplay)
    # call preModLoad(sStalledClassesLock) -> postModLoad -> lookupKextWithIdentifier(sKextLock).
    # Enforce global lock order sKextLock -> sStalledClassesLock in DEVELOPMENT || DEBUG builds.
    rel = 'libkern/c++/OSKext.cpp'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        'static IORecursiveLock    * sKextLock                  = NULL;',
        'static IORecursiveLock    * sKextLock                  = NULL;\n'
        '#if DEVELOPMENT || DEBUG\n'
        'extern "C" bool k70_oskext_lock_if_ready(void);\n'
        'extern "C" void k70_oskext_unlock(void);\n'
        'extern "C" bool k70_oskext_lock_if_ready(void) {\n'
        '\tif (sKextLock != NULL) { IORecursiveLockLock(sKextLock); return true; }\n'
        '\treturn false;\n'
        '}\n'
        'extern "C" void k70_oskext_unlock(void) {\n'
        '\tif (sKextLock != NULL) { IORecursiveLockUnlock(sKextLock); }\n'
        '}\n'
        '#endif',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    rel = 'libkern/c++/OSMetaClass.cpp'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        'void *\nOSMetaClass::preModLoad(const char * kextIdentifier)\n{\n\tIOLockLock(sStalledClassesLock);',
        '#if DEVELOPMENT || DEBUG\n'
        'static bool sStalledTookKextLock = false;\n'
        'extern "C" bool k70_oskext_lock_if_ready(void);\n'
        'extern "C" void k70_oskext_unlock(void);\n'
        '#endif\n'
        'void *\nOSMetaClass::preModLoad(const char * kextIdentifier)\n{\n'
        '#if DEVELOPMENT || DEBUG\n'
        '\tbool tookKextLock = k70_oskext_lock_if_ready();\n'
        '#endif\n'
        '\tIOLockLock(sStalledClassesLock);\n'
        '#if DEVELOPMENT || DEBUG\n'
        '\tsStalledTookKextLock = tookKextLock;\n'
        '#endif',
    )
    mod = base.replace_once(
        mod,
        '\tIOLockUnlock(sStalledClassesLock);\n\n\treturn result;\n}',
        '#if DEVELOPMENT || DEBUG\n'
        '\tbool releaseKextLock = sStalledTookKextLock;\n'
        '\tsStalledTookKextLock = false;\n'
        '#endif\n'
        '\tIOLockUnlock(sStalledClassesLock);\n'
        '#if DEVELOPMENT || DEBUG\n'
        '\tif (releaseKextLock) { k70_oskext_unlock(); }\n'
        '#endif\n\n\treturn result;\n}',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    # Hook k70_night_boot_hook() right after kPEAcquireScreen WITHOUT switching to kPETextScreen,
    # preserving DarwinBoot's v_display=1 graphics mode for NativeLegacyDisplay!
    parts.append(
        '--- a/osfmk/kern/startup.c\n'
        '+++ b/osfmk/kern/startup.c\n'
        '@@ -826,6 +826,11 @@\n'
        ' \tinitialize_screen(NULL, kPEAcquireScreen);\n'
        ' \n'
        '+#if DEVELOPMENT\n'
        '+\textern void k70_night_boot_hook(void);\n'
        '+\tk70_night_boot_hook();\n'
        '+#endif\n'
        '+\n'
        ' \t/*\n'
        ' \t *\tInitialize the shared region module.\n'
        ' \t */\n'
        ' \tvm_commpage_init();\n'
    )
    return ''.join(parts)


def prepare():
    check_policies()
    require(DATA_SEED.is_file() and DATA_REPORT.is_file(), 'missing 30 GiB persistent Data seed')
    data_meta = load(DATA_REPORT)
    data_uuid = data_meta['volume_uuid']
    require(not AREA.is_symlink() and not DEV.is_symlink(), 'unsafe build path')
    DEV.mkdir(parents=True, exist_ok=True)
    link(AREA / 'driver', DRIVER)
    link(AREA / 'out/feeds', DRIVER.parent / 'out/feeds')
    link(STAGE / 'build/verified-root-24A446', POLICY)
    for path in ('dts', 'feeds.toml', 'scripts/package.sh', 'scripts/policies'):
        link(DEV / path, base.DEV / path)

    # Fresh board.toml enabling SoftwareAES, GopFramebuffer, AppleKeyStoreState, ShengUfs, RamBlock
    bt = (base.DEV / 'board.toml').read_text()
    bt = base.replace_once(
        bt,
        'include = ["ArmDTPlatform", "ArmCpu", "XnuPrelink", "DarwinBoot", "GopFramebuffer", "AppleKeyStoreState", "ShengUfs", "RamBlock"]',
        'include = ["ArmDTPlatform", "ArmCpu", "SoftwareAES", "XnuPrelink", "DarwinBoot", "GopFramebuffer", "AppleKeyStoreState", "ShengUfs", "RamBlock"]',
    )
    bt = base.replace_once(
        bt,
        'archives = ["build-corecrypto-14.py", "build-corecrypto-14.py --namespace", "component:ArmDTPlatform", "component:ArmCpu", "build-libpthread-kernel.py", "component:AppleKeyStoreState", "component:ShengUfs", "component:RamBlock", "build-fileset-release-reference.py --tree . --lto"]',
        'archives = ["build-corecrypto-14.py", "build-corecrypto-14.py --namespace", "component:ArmDTPlatform", "component:ArmCpu", "component:SoftwareAES", "build-libpthread-kernel.py", "component:AppleKeyStoreState", "component:ShengUfs", "component:RamBlock", "build_k70_legacy_display_27.py"]',
    )
    atomic(DEV / 'board.toml', bt.encode())

    # Fresh isolated configs/
    cfg_dir = DEV / 'configs'
    if cfg_dir.is_symlink():
        cfg_dir.unlink()
    elif cfg_dir.exists():
        shutil.rmtree(cfg_dir)
    cfg_dir.mkdir(parents=True)
    defconfig = f'''# Redmi K70 (vermeer) full native iOS 27.0.1 (24A446 / V57AP) kernel configuration.
CONFIG_XNU_ARMVIRT_PLATFORM=n
CONFIG_XNU_CRYPTO_BOOTSTRAP="source"
CONFIG_XNU_KERNEL_CHAINED_FIXUPS=y
# CONFIG_XNU_NATIVE_ADRENO is not set
CONFIG_XNU_SOURCE_STORAGE=y
CONFIG_XNU_SOURCE_STORAGE_TABLES="userdata"
CONFIG_XNU_EXTRA_LD_ARCHIVES="-Wl,-force_load,{{tree}}/build/sheng-source-storage/libShengSourceStorage.a"
CONFIG_XNU_OWNER_ROOT_AUDIT=y
CONFIG_XNU_OWNER_ROOT_TRUST=y
CONFIG_XNU_OWNER_CACHE_MOUNT=y
CONFIG_XNU_OWNER_CACHE_STARTUP=y
CONFIG_XNU_OWNER_BOOT_MANIFEST=y
CONFIG_XNU_OWNER_UNION_SYSTEMOS=y
CONFIG_XNU_OWNER_DATA_MOUNT=y
CONFIG_XNU_NATIVE_RAM_BLOCK=y
CONFIG_XNU_OWNER_DATA_VOLUME_UUID="{data_uuid}"
CONFIG_XNU_NATIVE_LEGACY_DISPLAY=y
'''
    atomic(cfg_dir / 'vermeer_defconfig', defconfig.encode())

    # Scripts: clean upstream vermeer build-sheng-source-storage.py, prepare-xnu-source.py, build_k70_legacy_display_27.py + V57AP ABI fixtures
    atomic(DEV / 'scripts/prepare-xnu-source.py', (base.DEV / 'scripts/prepare-xnu-source.py').read_bytes())
    atomic(DEV / 'scripts/build-sheng-source-storage.py', (base.BOARD / 'scripts/build-sheng-source-storage.py').read_bytes())
    atomic(DEV / 'scripts/build_k70_legacy_display_27.py', (DAY_SRC / 'build_k70_legacy_display_27.py').read_bytes())
    for fix in ('legacy-display-24A446-v57ap.json', 'software-aes-24A446-v57ap.json'):
        atomic(DEV / 'scripts' / fix, (FUXI / 'scripts' / fix).read_bytes())

    # Package: base vermeer package + fuxi iOS 27 SourceStorage/BootWatchdogPolicy/KeyStore/AES/NetStack + K70 LegacyDisplayProbe
    pkg_dir = DEV / 'package'
    if pkg_dir.is_symlink():
        pkg_dir.unlink()
    elif pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    shutil.copytree(base.BOARD / 'package', pkg_dir, ignore=shutil.ignore_patterns('.git', '__pycache__'))
    for name in ('SourceStorage.cpp', 'BootWatchdogPolicy.c', 'KeyStoreProbe.cpp', 'SoftwareAesProbe.cpp', 'NetworkStackProbe.cpp'):
        atomic(pkg_dir / name, (FUXI / 'package' / name).read_bytes())
    atomic(pkg_dir / 'LegacyDisplayProbe.cpp', (DAY_SRC / 'k70_legacy_display_probe.cpp').read_bytes())

    # Drivers: upstream unmodified vermeer ShengUfs (supports vermeer-root-partition=unixnu + persistent data-persist=2)
    drv_dir = DEV / 'drivers'
    if drv_dir.exists():
        shutil.rmtree(drv_dir)
    shutil.copytree(base.BOARD / 'drivers', drv_dir, ignore=shutil.ignore_patterns('.git', '__pycache__'))

    # Patches: clean V57AP iOS 27 series + vermeer-source-storage + K70 live USB console (no text-console hijack!)
    pdir = DEV / 'patches/xnu'
    if pdir.exists():
        shutil.rmtree(pdir)
    pdir.mkdir(parents=True)
    series = []
    # 1. armcpu & corecrypto from fuxi
    for name in ('armcpu-platform-sleep-hook.patch', 'prelinked-corecrypto-start.patch'):
        atomic(pdir / name, (FUXI / 'patches/xnu' / name).read_bytes())
        series.append(name)
    # 2. vermeer source-storage hook
    atomic(pdir / 'vermeer-source-storage.patch', (base.BOARD / 'patches/xnu/vermeer-source-storage.patch').read_bytes())
    series.append('vermeer-source-storage.patch')
    # 3. Core iOS 27 userspace/runtime/SMP/Edge/Jetsam/DataProtect/StagedApps patches from fuxi
    for name in FUXI_CORE_PATCHES[2:]:
        atomic(pdir / name, (FUXI / 'patches/xnu' / name).read_bytes())
        series.append(name)
    # 4. K70 live USB CDC ACM console (pure graphics mode v_display=1 preserved!)
    usb_diff = generate_usb_patch()
    atomic(pdir / 'k70-ios27-usb-debug.patch', usb_diff.encode())
    series.append('k70-ios27-usb-debug.patch')
    atomic(pdir / 'series', ('\n'.join(series) + '\n').encode())

    shutil.copytree(base.STAGE / '.cache/sources', STAGE / '.cache/sources', dirs_exist_ok=True)
    subprocess.run([sys.executable, DRIVER / 'unixnu', 'defconfig', 'vermeer_defconfig', *ARGS_IOS27], check=True)
    print(f'PASS staged K70 full iOS 27.0.1 tree (Data UUID={data_uuid}, {len(series)} XNU patches)', flush=True)


def compile_and_prelink():
    prepare()
    subprocess.run([sys.executable, DRIVER / 'unixnu', 'build', 'kernel', '--skip-prelink', *ARGS_IOS27, '-j', '6'], check=True)
    require(KERNEL.is_file(), 'missing compiled native iOS 27 kernel')
    syms = subprocess.check_output(['nm', '-n', str(KERNEL)], text=True)
    for sym in (
        '_k70_night_boot_hook', '_k70_night_usb_start', '_k70_debug_append',
        '_native_legacy_display_probe', '_native_legacy_display_late_probe',
        '_native_source_storage_start', '_sheng_boot_watchdog_policy',
        '_unixnu_kernel_stack_shift', '_sheng_software_aes_probe',
    ):
        require(f' {sym}\n' in syms, f'missing expected symbol {sym}')
    pre = prelink(native=KERNEL, reference=base.CLT_REF, tag='day-ios27-full', board_symbols=True)
    print(f"Prelink summary: missing={pre['missing']} stubbed={pre['stubbed']} policy_pass={pre['policy_pass']}", flush=True)
    require(pre['policy_pass'], 'prelink regression: ' + str(pre))
    final = ROOT / pre['candidate']
    subprocess.run([sys.executable, ROOT / 'src/UniXNU/drivers/DarwinBoot/Test/test-kernel-parser.py', final], check=True)
    save(REPORT / 'day-ios27-full-kernel.json', dict(
        native_sha256=sha(KERNEL),
        fileset_sha256=sha(final),
        candidate=pre['candidate'],
        prelink_report='reports/iphone-prelink-day-ios27-full.json',
        missing=pre['missing'],
        stubbed=pre['stubbed'],
        policy_pass=pre['policy_pass'],
        data_seed=load(DATA_REPORT),
    ))
    print(f'PASS built & prelinked K70 full native iOS 27.0.1 kernel: {final}', flush=True)
    return final


def assemble_ios27_adt(owned_memory_size=OWNED_MEMORY_SIZE):
    cfg = copy.deepcopy(PROFILE)
    cfg['payload']['adt']['owned_memory_size'] = hex(owned_memory_size)
    cfg['payload']['adt']['packed_data_ramdisk'] = True
    cfg['payload']['adt']['persistent_data'] = True
    # 本机适配：excluded / outside 表，DarwinBoot 据此走 AllocateSpan + window-auto。
    cfg['payload']['adt']['owned_memory_excluded_ranges'] = _lm.ADT_EXCLUDED_RANGES
    cfg['payload']['adt']['owned_memory_outside_ranges'] = _lm.ADT_OUTSIDE_RANGES
    cfg['payload']['adt']['owned_memory_outside_reserved'] = list(_lm.ADT_OUTSIDE_RESERVED)
    cfg['payload']['adt']['loader_inputs'] = _lm.ADT_LOADER_INPUTS
    cfg['payload']['text_fixups'] = list(V57AP_TEXT_FIXUPS)

    # /defaults
    d32 = cfg.setdefault('adt', {}).setdefault('defaults', {}).setdefault('u32', {})
    d32['vmm-present'] = 1
    d32['sleep-disabled'] = 1
    d32['kern.maxvnodes'] = 66560

    # /chosen: SM8550 has no Apple CTRR. Do NOT pre-populate boot-manifest-hash —
    # CONFIG_XNU_OWNER_BOOT_MANIFEST computes and publishes SHA-384(OS + SystemOS) at boot
    # and refuses (EAUTH) if boot-manifest-hash already exists in /chosen.
    c32 = cfg['adt'].setdefault('chosen', {}).setdefault('u32', {})
    c32['kernel-ctrr-to-be-enabled'] = 0

    # /product (V57AP geometry & traits for Redmi K70 1440x3200 OLED)
    ps = cfg['adt'].setdefault('product', {}).setdefault('string', {})
    ps['model'] = 'V57AP'
    ps['artwork-display-gamut'] = 'sRGB'
    p32 = cfg['adt']['product'].setdefault('u32', {})
    p32['thin-bezel'] = 1
    p32['artwork-device-subtype'] = 2622
    p32['artwork-scale-factor'] = 3
    p32['ui-reachability'] = 1
    p32['ui-pip'] = 1
    pb = cfg['adt']['product'].setdefault('bytes', {})
    pb['display-corner-radius'] = '1800000001000000'  # 24/1 = 24 pt

    # /buttons (gesture home-bar device)
    bs = cfg['adt'].setdefault('buttons', {}).setdefault('string', {})
    bs['compatible'] = 'buttons'
    bs['device_type'] = 'buttons'
    bss = cfg['adt']['buttons'].setdefault('strings', {})
    bss['button-names'] = ['hold', 'voldown', 'volup']
    b32 = cfg['adt']['buttons'].setdefault('u32', {})
    b32['home-button-type'] = 2

    # Synthetic identity strings for MobileGestalt
    rs = cfg['adt'].setdefault('root', {}).setdefault('string', {})
    rs['serial-number'] = 'K70V57AP01'
    rs['mlb-serial-number'] = 'HPX244600QXVMRK70'
    rs['model-number'] = 'MG484'
    rs['region-info'] = 'LL/A'
    rs['regulatory-model-number'] = 'A3258'

    require(sha(HW) == load(REPORT / 'vermeer-board.json')['xnu_dtb_sha256'], 'hardware DTB changed')
    data = generate(HW, cfg, unique_chip_id=SYNTHETIC_CHIP_ID, trust=True, root_policies=True, data=True)
    d = parse_adt(data)
    read = lambda p, k: int.from_bytes(d[p][k], 'little')
    require(read('/defaults', 'vmm-present') == 1 and read('/defaults', 'kern.maxvnodes') == 66560
            and read('/chosen', 'kernel-ctrr-to-be-enabled') == 0
            and 'boot-manifest-hash' not in d['/chosen']
            and 'text-fixups' in d['/chosen']
            and 'PackedRAMDisk' in d['/chosen/memory-map']
            and (read('/chosen', 'dram-base'), read('/chosen', 'dram-size')) == WINDOW, 'ADT check failed')
    return data, dict(
        adt_nodes=len(d),
        owned_memory_size=hex(owned_memory_size),
        dram_base=hex(WINDOW[0]),
        dram_size=hex(WINDOW[1]),
        text_fixups=len(V57AP_TEXT_FIXUPS),
        packed_data_ramdisk=True,
        persistent_data=True,
        vmm_present=1,
        kern_maxvnodes=66560,
    )


def patch_panic_only(src_kernel, dst_kernel, stage_oracle=False):
    raw = bytearray(src_kernel.read_bytes())
    sys.path.insert(0, str(ROOT / 'src/UniXNU-ios/scripts'))
    spec = importlib.util.spec_from_file_location('xnu_probe_ios27', ROOT / 'src/UniXNU-ios/scripts/patch-xnu-entry-probe.py')
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    probe.load_segments(raw)
    names = probe.rebase(src_kernel, raw)

    entry_va = probe.ENTRY_VA
    panic_va = probe.PANIC_VA
    common_va = names.get('_panic_trap_to_debugger')
    require(common_va is not None, 'missing _panic_trap_to_debugger')

    cave_start = entry_va + 8
    panic_cave = entry_va + 0xa8 if stage_oracle else cave_start
    cave_end = probe.PANIC_CAVE_END
    pad_slice = raw[probe.file_offset(cave_start):probe.file_offset(cave_end)]
    require(len(pad_slice) % 4 == 0 and all(w == 0xD503201F for (w,) in struct.iter_unpack('<I', pad_slice)),
            'expected pure NOP padding in entry cave')

    if stage_oracle:
        # 4 cumulative binary-weighted cntvct_el0 checkpoints (+5s, +10s, +20s, +40s @ 19.2 MHz)
        # Uses only caller-saved x9/x10/x11; executes displaced non-PC-relative insn and jumps back.
        def emit_delay_stub(stub_va, seconds, displaced_insn, resume_va):
            ticks = seconds * 19200000
            lo = ticks & 0xFFFF
            hi = (ticks >> 16) & 0xFFFF
            insns = [
                0xD53BE049,                               # mrs  x9, cntvct_el0
                0xD280000A | (lo << 5),                   # movz x10, #lo
                0xF2A0000A | (hi << 5),                   # movk x10, #hi, lsl #16
                0x8B0A012A,                               # add  x10, x9, x10
                0xD53BE04B,                               # mrs  x11, cntvct_el0
                0xEB0A017F,                               # cmp  x11, x10
                0x54FFFFC3,                               # b.lo -8 (back to mrs x11)
            ]
            if displaced_insn is not None:
                insns.append(displaced_insn)
            b_va = stub_va + 4 * len(insns)
            insns.append(probe.branch(b_va, resume_va))
            return b''.join(struct.pack('<I', w) for w in insns)

        # Checkpoint 0 (+5s): entry_va -> _start_first_cpu (MMU OFF)
        # Checkpoint 1 (+10s): _arm_init (MMU ON, before set_tcr)
        # Checkpoint 2 (+20s): _arm_vm_init (after set_tcr + arm_slide_rebase + PE_init_platform)
        # Checkpoint 3 (+40s): _kernel_bootstrap (after arm_vm_init + pmap_bootstrap + pe_identify_machine)
        targets = [
            ('entry', entry_va, 5, None, probe.START_FIRST_CPU),
            ('_arm_init', names['_arm_init'], 10, 0xD503237F, names['_arm_init'] + 4),
            ('_arm_vm_init', names['_arm_vm_init'], 20, 0xD503237F, names['_arm_vm_init'] + 4),
            ('_kernel_bootstrap', names['_kernel_bootstrap'], 40, 0xD503237F, names['_kernel_bootstrap'] + 4),
        ]
        cursor = cave_start
        for label, hook_va, secs, disp, resume_va in targets:
            if disp is not None:
                actual = struct.unpack_from('<I', raw, probe.file_offset(hook_va))[0]
                require(actual == disp, f'{label} unexpected first insn {actual:#x} != {disp:#x}')
            stub = emit_delay_stub(cursor, secs, disp, resume_va)
            require(cursor + len(stub) <= panic_cave, 'oracle stub overflows')
            raw[probe.file_offset(cursor):probe.file_offset(cursor) + len(stub)] = stub
            struct.pack_into('<I', raw, probe.file_offset(hook_va), probe.branch(hook_va, cursor))
            print(f'  oracle {label:18s} (+{secs:2d}s) @ {hook_va:#x} -> stub {cursor:#x}', flush=True)
            cursor += len(stub)

    day_panic_src = DAY_SRC / 'k70-day-panic-screen.c'
    require(day_panic_src.is_file(), f'missing {day_panic_src}')
    with tempfile.TemporaryDirectory(dir=PACK_OUT) as tmpdir:
        tmp = Path(tmpdir)
        old_uefi = os.environ.get('UNIXNU_UEFI')
        os.environ['UNIXNU_UEFI'] = str(LAB / 'firmware')
        try:
            sub_addr = names.get('_k70_usb_substep')
            panic_src = tmp / 'k70-day-panic-screen.c'
            prefix = f'#define K70_SUBSTEP_ADDR {sub_addr:#x}UL\n' if sub_addr else ''
            panic_src.write_text(prefix + day_panic_src.read_text())
            pcode, pload, pentry = probe.assemble_c(panic_src, panic_cave, tmp, names)
            pcommon = probe.panic_common_entry(tmp, pcode, pload)
        finally:
            if old_uefi is None:
                os.environ.pop('UNIXNU_UEFI', None)
            else:
                os.environ['UNIXNU_UEFI'] = old_uefi

    require(pload >= panic_cave and pload + len(pcode) <= cave_end, 'panic screen overflows cave')
    raw[probe.file_offset(pload):probe.file_offset(pload) + len(pcode)] = pcode
    struct.pack_into('<I', raw, probe.file_offset(panic_va), probe.branch(panic_va, pentry))
    struct.pack_into('<I', raw, probe.file_offset(common_va), probe.branch(common_va, pcommon))
    atomic(dst_kernel, bytes(raw))
    return dict(panic_screen_va=hex(pentry), panic_common_va=hex(pcommon), panic_screen_bytes=len(pcode))


def make_ios27_config(title, args_line, with_initrd=True):
    initrd_line = 'initrd = "Payloads/scratch-data.img"\n' if with_initrd else ''
    return (
        'version = 1\n'
        '[boot]\n'
        'timeout = 2\n'
        'default = "xnu"\n'
        '[kits]\n'
        'autoload = false\n'
        '[[entry]]\n'
        'id = "xnu"\n'
        f'title = "{title}"\n'
        'type = "xnu"\n'
        'path = "Payloads/kernel.macho"\n'
        f'{initrd_line}'
        f'args = "{args_line}"\n'
        '[[entry]]\n'
        'id = "reset"\n'
        'title = "Restart"\n'
        'type = "action"\n'
        'action = "reset"\n'
        '[[entry]]\n'
        'id = "shutdown"\n'
        'title = "Power off"\n'
        'type = "action"\n'
        'action = "shutdown"\n'
    ).encode()


def pack_variant(vname):
    require(DAY_FD.is_file() and DAY_UEFI_REPORT.is_file(), 'missing clean daytime SILICIUM_UEFI.fd — run day_build_uefi.py first')
    uefi_meta = load(DAY_UEFI_REPORT)
    day_fd_sha = sha(DAY_FD)
    require(day_fd_sha == uefi_meta['fd_sha256'], 'daytime UEFI FD digest mismatch')
    PACK_OUT.mkdir(parents=True, exist_ok=True)
    spec = VARIANTS[vname]
    src_kernel = ROOT / 'build/iphone-prelink/day-ios27-full/kernel.experimental.macho'
    require(src_kernel.is_file(), f'missing prelinked kernel: {src_kernel}')
    require(DATA_SEED.is_file(), f'missing Data seed: {DATA_SEED}')

    minimal_adt = spec.get('minimal_adt', False)
    line = check_args(spec['args'])
    check_native_root(src_kernel, spec['args'], vmm_present=True)
    cfg_data = make_ios27_config(spec['title'], line, with_initrd=(not minimal_adt))

    with tempfile.TemporaryDirectory(dir=PACK_OUT) as scratch:
        tmp = Path(scratch)
        kcopy = tmp / 'kernel.macho'
        panic_info = None
        if spec.get('panic_screen', False):
            panic_info = patch_panic_only(src_kernel, kcopy, stage_oracle=spec.get('stage_oracle', False))
        else:
            shutil.copyfile(src_kernel, kcopy)
        subprocess.run([sys.executable, ROOT / 'src/UniXNU/drivers/DarwinBoot/Test/test-kernel-parser.py', kcopy], check=True)
        kbytes = kcopy.read_bytes()

        trust, trust_entries = trust_bundle(tmp)
        vroot = policies()
        if minimal_adt:
            cfg = copy.deepcopy(PROFILE)
            cfg['payload']['adt']['owned_memory_size'] = hex(spec['owned_memory_size'])
            cfg.setdefault('adt', {}).setdefault('defaults', {}).setdefault('u32', {})
            cfg['adt']['defaults']['u32']['vmm-present'] = 1
            cfg['adt']['defaults']['u32']['sleep-disabled'] = 1
            cfg['adt']['defaults']['u32']['kern.maxvnodes'] = 66560
            cfg['adt'].setdefault('chosen', {}).setdefault('u32', {})
            cfg['adt']['chosen']['u32']['kernel-ctrr-to-be-enabled'] = 0
            cfg['adt'].setdefault('chosen', {}).setdefault('bytes', {})
            cfg['adt']['chosen']['bytes']['boot-manifest-hash'] = hashlib.sha384(b'VermeerBringup.BootSet.v1\0').hexdigest()
            adt = generate(HW, cfg, trust=True, root_policies=True, data=False)
            adt_info = dict(minimal=True, owned_memory_size=hex(spec['owned_memory_size']))
        else:
            adt, adt_info = assemble_ios27_adt(spec.get('owned_memory_size', OWNED_MEMORY_SIZE))
        intended = {
            CONFIG: cfg_data,
            MACHO: kbytes,
            MACHO + '.adt': adt,
            MACHO + '.vroot': vroot,
            MACHO + '.trustcache': trust,
        }
        if not minimal_adt:
            intended['EFI/UniXNU/Payloads/scratch-data.img'] = DATA_SEED.read_bytes()
        stage = tmp / 'in'
        for name, blob in intended.items():
            atomic(stage / name, blob)
        for item in [stage, *stage.rglob('*')]:
            os.utime(item, (1704067200, 1704067200))
        volume = tmp / 'day-ios27.fat'
        write_volume(stage, volume, spec['volume_label'][:11], 96)
        data = readback(volume)
        require(data == intended, 'FAT readback differs')

        ctx = SimpleNamespace(board={'firmware': {'config': 'vermeer'}}, tree=TREE, work=tmp)
        menu_img = tmp / 'menu/menu.img'
        bootimg.build(ctx, DAY_EFI_ROOT, DAY_FD, FDT, output=menu_img)
        verify_image(menu_img.read_bytes(), DAY_FD.read_bytes(), FDT.read_bytes())

        first = tmp / 'first/boot.img'
        second = tmp / 'second/boot.img'
        for target_img in (first, second):
            bootimg.build(ctx, DAY_EFI_ROOT, DAY_FD, FDT, ramdisk=volume, output=target_img)
        require(first.read_bytes() == second.read_bytes(), 'double-pack mismatch')
        raw_img = first.read_bytes()
        wrapper(raw_img, volume.read_bytes(), menu_img.read_bytes())
        atomic(spec['fat'], volume.read_bytes())
        atomic(spec['image'], raw_img)

        rep = dict(
            variant=vname,
            file=str(spec['image'].relative_to(ROOT)),
            bytes=len(raw_img),
            sha256=sha(spec['image']),
            fat_file=str(spec['fat'].relative_to(ROOT)),
            fat_sha256=sha(spec['fat']),
            fd_sha256=day_fd_sha,
            dtb_sha256=sha(FDT),
            menu_title=spec['title'],
            kernel_args=line,
            kernel_args_bytes=len(line),
            watchdog_reset_seconds=spec['watchdog_s'],
            trust_entries=trust_entries,
            data_seed=load(DATA_REPORT),
            members={k: digest(v) for k, v in sorted(data.items())},
            adt=adt_info,
            double_pack_identical=True,
            allow_flash=False,
            internal_storage_enabled=True,
            userspace_supported=True,
            host_verified=True,
        )
        save(spec['report'], rep)
        print(f"PASS packed & double-verified {vname}: {rep['bytes']} bytes, {rep['sha256']} (args={len(line)} B)", flush=True)
        return rep


if __name__ == '__main__':
    os.umask(0o077)
    cmd = sys.argv[1:]
    if cmd == ['build']:
        compile_and_prelink()
        pack_variant('ios27-timed')
        pack_variant('ios27-interactive')
    elif len(cmd) == 2 and cmd[0] == 'pack' and cmd[1] in VARIANTS:
        pack_variant(cmd[1])
    else:
        raise SystemExit('usage: day_ios27_full.py build | pack <variant>')
