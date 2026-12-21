#!/usr/bin/env python3
"""Create the K70 persistent APFS Data seed (DBRDISK1) from local verified OS.raw.

Read-only on build/iphone-volumes/verified/OS.raw (never modifies any sealed file).
Outputs build/vermeer-v57ap/day-bringup/ios27/vermeer-data-30gib.dbr + JSON report.
"""
import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIXNU = ROOT / 'src/UniXNU'
UNIXNU_IOS = ROOT / 'src/UniXNU-ios'
OS_RAW = ROOT / 'build/iphone-volumes/verified/OS.raw'
OUT_DIR = ROOT / 'build/vermeer-v57ap/day-bringup/ios27'


def merge(mount: Path, home: str, name: str, values: dict) -> None:
    path = mount / home / 'Library/Preferences' / (name + '.plist')
    path.parent.mkdir(parents=True, exist_ok=True)
    content = plistlib.loads(path.read_bytes()) if path.is_file() else {}
    content.update(values)
    path.write_bytes(plistlib.dumps(content, fmt=plistlib.FMT_BINARY))
    path.chmod(0o644)


def attach_os_readonly(image: Path, mount: Path) -> tuple[str, Path]:
    attached = plistlib.loads(subprocess.check_output([
        'hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage',
        '-readonly', '-nobrowse', '-noverify', '-noautofsck',
        '-plist', str(image),
    ]))
    entities = attached.get('system-entities', [])
    whole = next((e['dev-entry'] for e in entities if re.fullmatch(r'/dev/disk\d+', e.get('dev-entry', ''))), None)
    if not whole and entities:
        whole = entities[0]['dev-entry']
    if not whole:
        raise SystemExit(f'{image}: hdiutil attach returned no device: {entities}')
    actual_mount = None
    for entry in entities:
        mp = entry.get('mount-point')
        if mp and (Path(mp) / 'sbin/launchd').is_file():
            actual_mount = Path(mp)
            break
    if not actual_mount or not (actual_mount / 'private/var').is_dir():
        subprocess.run(['hdiutil', 'detach', whole, '-force'], capture_output=True)
        raise SystemExit(f'{image}: mounted volume at {actual_mount} is not an IPSW OS volume: {entities}')
    return whole, actual_mount


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    # 本机适配：上游默认 30 GiB 是给 48 GiB unixnu 的；本机只有 32 GiB，
    # 必须由 local_machine.data_capacity_gib() 给出定值，不接受默认值。
    parser.add_argument('--gib', type=int, default=None,
                        help='Logical APFS Data volume size in GiB; must come from tools/local_machine.py on this host')
    parser.add_argument('--skip-setup', action='store_true', default=True)
    parser.add_argument('--reuse', action='store_true')
    args = parser.parse_args()
    if args.gib is None:
        import local_machine
        args.gib = local_machine.data_capacity_gib()
    import local_machine
    # 按 NativeUfs.cpp:1491-1499 + PersistOverlay.h:45-46 的真实公式校验。
    # 之前拿 DATA_REGION_BLOCKS（17.87 GiB 的旧区间）比较是错的：那没算
    # log-reserve 1024 MiB、根卷后 1024 块、位图与头块开销，16 GiB 会被放行
    # 然后在设备上被驱动拒绝。
    local_machine.require_data_fits(args.gib * (1024 ** 3))

    sys.path.insert(0, str(UNIXNU_IOS / 'scripts'))
    sys.path.insert(0, str(UNIXNU / 'drivers/DarwinBoot/Test'))
    from unixnu.runtime import seed_uuid
    import packed_ramdisk

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_dbr = OUT_DIR / f'vermeer-data-{args.gib}gib.dbr'
    out_json = OUT_DIR / f'vermeer-data-{args.gib}gib.json'
    build = '24A446'

    if args.reuse and out_dbr.is_file():
        blob = out_dbr.read_bytes()
        logical, _ = packed_ramdisk.regions(blob)
        assert logical == args.gib * (1024 ** 3), f'unexpected logical size {logical}'
        meta = {'bytes': logical, 'encoded_bytes': len(blob), 'encoded_sha256': hashlib.sha256(blob).hexdigest()}
        reused = True
    else:
        assert OS_RAW.is_file(), f'missing verified OS.raw: {OS_RAW}'
        with tempfile.TemporaryDirectory(prefix='k70-data-seed-', dir=OUT_DIR) as td:
            work = Path(td)
            os_dev, os_mount = attach_os_readonly(OS_RAW, work / 'os-mount')
            try:
                raw = work / 'seed.cdr'
                subprocess.run([
                    'hdiutil', 'create', '-size', '64m', '-layout', 'NONE',
                    '-fs', 'APFS', '-volname', 'Data', '-type', 'UDTO', str(raw),
                ], check=True)
                attached = plistlib.loads(subprocess.check_output([
                    'hdiutil', 'attach', '-nobrowse', '-owners', 'on',
                    '-plist', str(raw),
                ]))
                data_dev = attached['system-entities'][0]['dev-entry']
                data_mount = Path(next(e['mount-point'] for e in attached['system-entities'] if e.get('mount-point')))
                # 0o077 umask (needed for the host output files) must not leak into the
                # APFS seed: unprivileged daemons (installcoordinationd etc.) need to
                # traverse /private/var/containers and friends.
                prior_umask = os.umask(0o022)
                try:
                    var_src = os_mount / 'private/var'
                    for current, dirs, files in os.walk(var_src, followlinks=False):
                        dirs[:] = [name for name in dirs if name != 'staged_system_apps']
                        dest = data_mount / Path(current).relative_to(var_src)
                        dest.mkdir(exist_ok=True)
                        dest.chmod(stat.S_IMODE(Path(current).stat().st_mode))
                        for name in list(dirs) + files:
                            src, dst = Path(current) / name, dest / name
                            if src.is_symlink():
                                dst.symlink_to(os.readlink(src))
                                if name in dirs:
                                    dirs.remove(name)
                            elif src.is_file():
                                shutil.copy2(src, dst)
                    for name in (
                        'keybags', 'keybags/backup', 'mobile/tmp', 'tmp', 'run',
                        'containers', 'containers/Bundle', 'containers/Data',
                        'containers/Data/System', 'containers/Shared',
                        'containers/Shared/SystemGroup', 'containers/Temp',
                        'root/Library', 'root/Library/Preferences',
                    ):
                        (data_mount / name).mkdir(parents=True, exist_ok=True)
                    for name in (
                        'keybags', 'keybags/backup', 'run',
                        'containers', 'containers/Bundle', 'containers/Data',
                        'containers/Data/System', 'containers/Shared',
                        'containers/Shared/SystemGroup', 'containers/Temp',
                        'root/Library', 'root/Library/Preferences',
                    ):
                        (data_mount / name).chmod(0o755)
                    (data_mount / 'tmp').chmod(0o1777)
                    if args.skip_setup:
                        merge(data_mount, 'mobile', 'com.apple.purplebuddy', dict(
                            SetupDone=True, SetupFinishedAllSteps=True, SetupVersion=11, daemonizeNeedsToRun=False))
                        merge(data_mount, 'mobile', 'com.apple.purplebuddy.notbackedup', {name: False for name in (
                            'ShouldRunDiagnosticsMiniBuddy', 'ShouldRunHSA2MiniBuddy', 'ShouldRunKeychainSyncMiniBuddy',
                            'ShouldRunMesaMiniBuddy', 'ShouldRunPaymentMiniBuddy', 'ShouldRunStandardMiniBuddy',
                            'SilentICDPUpgrade')})
                        merge(data_mount, 'mobile', 'com.apple.managedconfiguration.notbackedup', dict(
                            LockdownActivationIndicatesCloudConfigurationAvailable=False))
                        merge(data_mount, 'mobile', 'com.apple.springboard', dict(
                            BKNoWatchdogs=True, FBLaunchWatchdogExceptions={'com.apple.purplebuddy': 100.0},
                            MCForceShowCloudConfigurationUI=False,
                            SBDisableAutoDim=True, SBDontDimOrLockOnAC=True, SBDisableIdleSleep=True))
                        merge(data_mount, 'mobile', 'com.apple.migration', dict(
                            LastSystemVersion=build,
                            DMUserDataDisposition=dict(SyntheticDidUpgrade=False, buildVersion=build)))
                    for home in ('root', 'mobile'):
                        for name in ('backboardd', '.GlobalPreferences'):
                            merge(data_mount, home, name, dict(
                                CAEnableDeepFramebuffer=False,
                                CAEnableFramebufferCompression=False,
                                CAEnableIOSurfaceCompression=False))
                    for pref in sorted((data_mount / 'mobile/Library/Preferences').glob('*.plist')):
                        os.chown(pref, 501, 501, follow_symlinks=False)
                        pref.chmod(0o644)
                    # Fresh, disposable seed only. Never repair a mounted phone or reuse host UID.
                    for rel, uid, mode in (
                        ('db/lockdown',213,0o700),('mobile',501,0o711),('mobile/tmp',501,0o700),
                        ('mobile/Library',501,0o711),('mobile/Library/Caches',501,0o700),
                        ('mobile/Library/Preferences',501,0o755),('mobile/Media',501,0o750),
                        ('mobile/Media/PhotoData',501,0o750)):
                        path = data_mount
                        for part in rel.split('/'):
                            path = path / part
                            if path.is_symlink(): raise RuntimeError('symlink in seed: '+rel)
                            path.mkdir(mode=0o700,exist_ok=True)
                        # Assign owner on this new image, never recursively chown existing data.
                        os.chown(path,uid,uid,follow_symlinks=False)
                        path.chmod(mode)
                        st = path.lstat()
                        if (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode)) != (uid,uid,mode):
                            raise RuntimeError('owner-aware seed creation failed: '+rel)

                    # Hard self-check before detach: a seed that cannot be traversed
                    # by unprivileged daemons must never be published.
                    def _mode(path):
                        return stat.S_IMODE(path.lstat().st_mode)
                    for rel in (
                        'keybags', 'keybags/backup', 'run',
                        'containers', 'containers/Bundle', 'containers/Data',
                        'containers/Data/System', 'containers/Shared',
                        'containers/Shared/SystemGroup', 'containers/Temp',
                        'root/Library', 'root/Library/Preferences',
                    ):
                        got = _mode(data_mount / rel)
                        if got != 0o755:
                            raise RuntimeError(f'seed self-check failed: {rel} mode {oct(got)} != 0o755')
                    if _mode(data_mount / 'tmp') != 0o1777:
                        raise RuntimeError(f'seed self-check failed: tmp mode {oct(_mode(data_mount / "tmp"))} != 0o1777')
                    sb = data_mount / 'mobile/Library/Preferences/com.apple.springboard.plist'
                    st = sb.lstat()
                    if (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) != (501, 501, 0o644):
                        raise RuntimeError(
                            f'seed self-check failed: springboard.plist {st.st_uid}:{st.st_gid} '
                            f'{oct(stat.S_IMODE(st.st_mode))} != 501:501 0o644')
                    ld = data_mount / 'db/lockdown'
                    st = ld.lstat()
                    if (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) != (213, 213, 0o700):
                        raise RuntimeError(
                            f'seed self-check failed: db/lockdown {st.st_uid}:{st.st_gid} '
                            f'{oct(stat.S_IMODE(st.st_mode))} != 213:213 0o700')
                finally:
                    os.umask(prior_umask)
                    subprocess.run(['hdiutil', 'detach', data_dev], check=True)
            finally:
                subprocess.run(['hdiutil', 'detach', os_dev], check=True)

            base = work / 'base.dbr'
            packed_ramdisk.pack(raw, base)
            # Grow APFS container to args.gib GiB purely inside OUT_DIR (never touches src/*)
            target_bytes = args.gib * (1024 ** 3)
            base_blob = base.read_bytes()
            _, extents = packed_ramdisk.regions(base_blob)
            grow_raw = work / 'grow.raw'
            with grow_raw.open('wb') as handle:
                handle.truncate(target_bytes)
                for offset, data in extents:
                    handle.seek(offset)
                    handle.write(data)
            attached_str = subprocess.check_output([
                'hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage',
                '-nomount', '-nobrowse', str(grow_raw),
            ], text=True)
            store_dev = re.match(r'(/dev/disk\d+)', attached_str).group(1).split('/')[-1]
            try:
                listing = plistlib.loads(subprocess.check_output(['diskutil', 'apfs', 'list', '-plist']))
                container = None
                for entry in listing['Containers']:
                    if any(s['DeviceIdentifier'] == store_dev for s in entry.get('PhysicalStores', [])):
                        container = entry['ContainerReference']
                if not container:
                    raise SystemExit('No APFS container found on attached seed')
                subprocess.run(['diskutil', 'apfs', 'resizeContainer', container, '0'], check=True)
            finally:
                subprocess.run(['hdiutil', 'detach', store_dev, '-force'], capture_output=True)
            assert grow_raw.open('rb').read(4096)[32:36] == b'NXSB', 'APFS superblock missing after resize'
            candidate = work / 'data.dbr'
            meta = packed_ramdisk.pack(grow_raw, candidate)
            candidate.replace(out_dbr)
        reused = False

    vol_uuid = seed_uuid(UNIXNU, out_dbr)
    result = {
        'output': str(out_dbr.relative_to(ROOT)),
        'reused': reused,
        'logical_bytes': meta['bytes'],
        'encoded_bytes': meta['encoded_bytes'],
        'encoded_sha256': meta['encoded_sha256'],
        'volume_uuid': vol_uuid,
        'build': build,
        'skip_setup': bool(args.skip_setup),
    }
    out_json.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
