"""Build unified production addon r2-20261216-1149-camlive1200 on /Volumes/data2:
- Preserves 100% of verified camlive1100 addon (GPU + Wi-Fi + BT + Audio + BTAudioHAL +
  ISP.mediacapture v10 ValidBufferRect/TotalSensorCropRect + DemosaicV3 +
  Apple ID / iCloud / App Store runtime v5).
- Adds complete V57AP (iOS 27.0.1 24A446) UniXNUAppSync adapter built from upstream
  src/UniXNU-fuxi/scripts/build-appsync.py + src/UniXNU/scripts/appsync/ (copied privately
  onto /Volumes/data2 so src/ remains 100% untouched):
  * appsync/lib/{UniXNUAppSync.dylib, libunixnu-ldid.dylib}
  * appsync/libexec/{installd, unixnu-appinst, appsync-licenses/}
  * appsync/helper/com.apple.MobileInstallationHelperService (+ bundle resources)
  * appsync/coreservices/SpringBoard.app/SpringBoard (+ bundle resources)
- Recomputes owner trustcache via upstream build-boot-runtime.py addon_hashes() with
  system_bundles=('BTAudioHALPlugin.driver',) and appsync system_executables, then appends
  to Apple's static trustcache via trust-append-module.py.
- Stages 100% on /Volumes/data2 (0 MB on /Volumes/data)."""
from pathlib import Path
import hashlib, importlib.util, json, os, shutil, subprocess, sys, tempfile

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(D))
import build_live120cam4_addon as cam4
from vermeer_payload import trust_bundle

TAG = 'r2-20261216-1149-camlive1200'
BASE_TAG = 'r2-20261216-1149-camlive1100'
BASE_ADDON_SHA = '8fa3a9fe5727dadf87d58390ad14dd1d9dc84ad06552a7f0ac4ae604b1d821df'
ABSINTHE_RELAY = os.environ.get('K70_ABSINTHE_RELAY', '127.0.0.1:16969')


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    d2_cache = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30

    os_assets = d2_cache / 'os-appsync-24A446'
    for rel in (
        'usr/libexec/installd',
        'System/Library/PrivateFrameworks/MobileInstallation.framework/XPCServices/'
        'com.apple.MobileInstallationHelperService.xpc/com.apple.MobileInstallationHelperService',
        'System/Library/CoreServices/SpringBoard.app/SpringBoard',
    ):
        assert (os_assets / rel).is_file(), f'missing extracted V57AP OS asset: {os_assets / rel}'

    # 1. Stage private UniXNU scripts/appsync copy on /Volumes/data2 (keeps src/UniXNU 100% read-only;
    #    signer.py writes .cache/appsync-signer under unixnu_stage/.cache/appsync-signer on /Volumes/data2).
    unixnu_stage = d2_cache / 'unixnu-appsync-stage'
    appsync_scripts = unixnu_stage / 'scripts/appsync'
    if appsync_scripts.exists():
        shutil.rmtree(appsync_scripts)
    appsync_scripts.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / 'src/UniXNU/scripts/appsync', appsync_scripts,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))

    # 2. Build V57AP UniXNUAppSync adapter + static arm64e libunixnu-ldid.dylib on /Volumes/data2
    appsync_out = d2_cache / 'appsync-1200'
    if appsync_out.exists():
        shutil.rmtree(appsync_out)
    appsync_out.mkdir(parents=True, mode=0o700)
    subprocess.run([
        sys.executable, '-B', str(ROOT / 'src/UniXNU-fuxi/scripts/build-appsync.py'),
        '--unixnu', str(unixnu_stage),
        '--os-root', str(os_assets),
        '--output', str(appsync_out),
    ], check=True)
    as_rep = json.loads((appsync_out / 'report.json').read_text())
    assert as_rep['target'] == 'ios27' and as_rep['build'] == '24A446'
    assert as_rep['scope'] == 'all-user-bundles' and as_rep['dynamic_user_trust'] and as_rep['signature_repair']
    print(f"BUILT UniXNUAppSync 24A446: {len(as_rep['files'])} signed files, "
          f"{len(as_rep['system_executables'])} unchanged system Mach-Os", flush=True)

    # 3. Verify & load camlive1100 base addon
    F = ROOT / 'build/vermeer-v57ap/full-bringup'
    base_dir = F / 'gpu-addon-work' / BASE_TAG
    base_addon = base_dir / f'k70-{BASE_TAG}.gpuaddon'
    base_rep = json.loads((base_dir / f'k70-{BASE_TAG}-addon.json').read_text())
    assert base_addon.is_file() and sha256_file(base_addon) == BASE_ADDON_SHA
    assert base_rep['gpu_addon_sha256'] == BASE_ADDON_SHA

    # 4. Stage camlive1200 addon directory on /Volumes/data2 symlinked under gpu-addon-work/<TAG>
    addon_phys = d2_cache / ('addon-' + TAG)
    if addon_phys.exists():
        shutil.rmtree(addon_phys)
    addon_phys.mkdir(mode=0o700)
    A = F / 'gpu-addon-work' / TAG
    if A.is_symlink():
        A.unlink()
    elif A.exists():
        raise SystemExit(f'Refusing to overwrite existing dir {A}')
    A.symlink_to(addon_phys, target_is_directory=True)

    out_addon = A / f'k70-{TAG}.gpuaddon'
    out_trust = A / f'k70-{TAG}-owner.trustcache'

    # Load upstream build-boot-runtime.py helper (read-only) for addon_hashes()
    unixnu_ro = ROOT / 'src/UniXNU'
    spec = importlib.util.spec_from_file_location('k70_build_boot_runtime', unixnu_ro / 'scripts/build-boot-runtime.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    with tempfile.TemporaryDirectory(prefix='k70-addon12-', dir=addon_phys) as td:
        tmp = Path(td)
        (tmp / 'trust-scratch').mkdir(parents=True, exist_ok=True)
        trust_bytes, trust_entries = trust_bundle(tmp / 'trust-scratch')
        apple_trust = tmp / 'apple-static.trustcache'
        apple_trust.write_bytes(trust_bytes)
        print(f'Apple base trustcache ready ({len(trust_bytes)} B, entries={trust_entries})', flush=True)

        extra_pairs = []
        for prefix, rel in as_rep['directories'].items():
            extra_pairs += [prefix, str(appsync_out / rel)]
        cand_addon = tmp / 'gpuaddon-final.bin'
        subprocess.run([
            sys.executable, '-B', str(unixnu_ro / 'scripts/addon-add-dir.py'),
            str(base_addon), str(cand_addon), *extra_pairs,
        ], cwd=unixnu_ro, check=True)
        assert cand_addon.stat().st_size <= 64 * 1024 * 1024, f'addon oversized: {cand_addon.stat().st_size}'

        hashes = mod.addon_hashes(
            cand_addon, tmp / 'addon-verify',
            system_bundles=('BTAudioHALPlugin.driver',),
            system_executables=as_rep['system_executables'],
        )
        assert hashes, 'No verified executable CDHashes extracted!'

        cand_trust = tmp / 'owner-trust.bundle'
        subprocess.run([
            sys.executable, '-B', str(unixnu_ro / 'scripts/trust-append-module.py'),
            str(apple_trust), str(cand_trust), *hashes,
        ], cwd=unixnu_ro, check=True)

        shutil.copy2(cand_addon, out_addon)
        shutil.copy2(cand_trust, out_trust)

    hash_set = set(hashes)
    # Every camlive1100 CDHash MUST remain present
    for h in base_rep['cdhashes']:
        assert h in hash_set, f'base camlive1100 CDHash {h} missing!'
    # Every newly signed AppSync executable/dylib CDHash MUST be present
    for rel, meta in as_rep['files'].items():
        assert meta['cdhash'] in hash_set, f'AppSync {rel} CDHash {meta["cdhash"]} missing from trustcache!'

    # Verify NGPUADD2 members (both camera/appleid v10 and appsync!)
    cam4.verify_ngpuadd2_member(out_addon, 'etc/absinthe-relay.txt', ABSINTHE_RELAY.encode())
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'BWGraph commitConfig v10-scheme5 ACTIVE')
    cam4.verify_ngpuadd2_member(out_addon, 'camera/MediaCapture/ISP.mediacapture', b'render#%u fmt=%c%c%c%c')
    cam4.verify_ngpuadd2_member(out_addon, 'wifi-bin/fuxi-anisetted', b'sapd Mescal proxy listening on 127.0.0.1:8099')
    cam4.verify_ngpuadd2_member(out_addon, 'bluetooth-lib/libFuxiAppleID.dylib', b'amsengagementd')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/lib/UniXNUAppSync.dylib', b'UniXNUAppSync')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/lib/libunixnu-ldid.dylib', b'unixnu_ldid_sign_bundle')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/libexec/unixnu-appinst', b'LSApplicationWorkspace')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/coreservices/SpringBoard.app/UniXNUAppSync.runtime', b'24A446')
    cam4.verify_ngpuadd2_member(out_addon, 'appsync/helper/UniXNUAppSync.runtime', b'24A446')

    rep = dict(
        tag=TAG,
        plugin_dir=base_rep['plugin_dir'],
        gpu_addon=str(out_addon.relative_to(ROOT)),
        gpu_addon_bytes=out_addon.stat().st_size,
        gpu_addon_sha256=sha256_file(out_addon),
        owner_trust=str(out_trust.relative_to(ROOT)),
        owner_trust_bytes=out_trust.stat().st_size,
        owner_trust_sha256=sha256_file(out_trust),
        cdhashes=hashes,
        include_vpu=True,
        appsync=as_rep,
    )
    (A / f'k70-{TAG}-addon.json').write_text(json.dumps(rep, indent=2) + '\n')
    print(f"DONE unified addon {TAG} bytes={rep['gpu_addon_bytes']} ({rep['gpu_addon_bytes']/(1024*1024):.2f} MiB) "
          f"addon_sha={rep['gpu_addon_sha256']} trust_sha={rep['owner_trust_sha256']} cdhashes={len(hashes)}", flush=True)


if __name__ == '__main__':
    main()
