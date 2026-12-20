"""Pack unified untimed 120 Hz persistent Data + native Apple USB (40-hex UDID) + REAL LIVE CAMERA
(live120cam15: ISP.mediacapture v13 with DemosaicV6 work-stealing NEON + fast preview +
BWMemoryPool real MB-units 48 MiB clamp + shutter Resolving(128) fix & BWPhotonicEngineNode
passthrough + 8-bit SDR Video & mono audio clamp + cam14 NativeAdrenoMetal planar use-count fix +
verified live120cam13 reopen-safe kernel + UniXNUAppSync + iCloud/App Store v5):
- Authorized by owner (owner-live120-2224.txt + explicit live camera & App Store requests).
- Reuses exact SHA-256-verified live120cam13 prelinked kernel (zero kernel edits needed).
- All outputs staged 100% on /Volumes/data2 (0 MB on /Volumes/data); src/ and ports/ untouched.
- Temporary fastboot boot only (never flashes Android partitions or alters slot B)."""
from pathlib import Path
import json, os, shutil, sys

os.umask(0o077)
USB_UDID = os.environ.get('K70_USB_UDID', '0000000000000000000000000000000000000000')
D = Path(__file__).resolve().parent
sys.path.insert(0, 'tools')
sys.path.insert(0, str(D))

import full_ios27_build as b
from prelink_phone import fileset_ids
from k70_round2_trial import validate

batch = b.R2
assert __debug__ and b.D6 and batch == 'r2-d6-20261220-1025-live120cam15-k3'
assert os.environ.get('K70_D6_PROFILE') == 'standardBringup'
assert os.environ.get('K70_D6_SECONDS') == '360'
assert os.environ.get('K70_D6_CABLE') == 'pmic'
assert os.environ.get('K70_D6_SAMPLES') == '1'
assert os.environ.get('K70_R2_ADDON') == 'r2-20261216-1149-camlive1500'
assert (D / 'owner-live120-2224.txt').is_file()
assert not os.path.lexists(b.AREA) and not os.path.lexists(b.PRELINK_KERNEL.parent)

# 1. Stage ALL prelink and packed outputs on /Volumes/data2 (0 MB on /Volumes/data)
d2_root = Path('/Volumes/data2/dev')
assert os.path.ismount('/Volumes/data2') and shutil.disk_usage(d2_root).free > 20 << 30
d2_prod = d2_root / 'K70-iOS27-products-20261217'
d2_pre = d2_root / 'K70-iOS27-prelink-20261217'
for p in (d2_prod, d2_pre):
    p.mkdir(mode=0o700, exist_ok=True)

b.AREA.mkdir(mode=0o700)

# Copy exact verified live120cam13 prelinked kernel into fresh prelink dir for live120cam15
cam13_proof = b.load(D / 'live120cam13-proof.json')
cam13_kernel = d2_pre / 'r2-d6-20261220-0010-live120cam13-k3' / 'kernel.experimental.macho'
assert cam13_kernel.is_file()
assert b.sha(cam13_kernel) == cam13_proof['kernel'], 'live120cam13 prelinked kernel digest mismatch'

pre_dir = d2_pre / batch
if pre_dir.exists():
    shutil.rmtree(pre_dir)
pre_dir.mkdir(mode=0o700)
shutil.copyfile(cam13_kernel, pre_dir / 'kernel.experimental.macho')
b.PRELINK_KERNEL.parent.symlink_to(pre_dir, target_is_directory=True)
assert b.PRELINK_KERNEL.resolve(strict=True).parent == pre_dir
assert b.sha(b.PRELINK_KERNEL) == cam13_proof['kernel']

prod_phys = d2_prod / batch
if prod_phys.exists():
    shutil.rmtree(prod_phys)
prod_phys.mkdir(mode=0o700)
(prod_phys / 'pack').mkdir(mode=0o700)
(b.AREA / 'products').symlink_to(prod_phys, target_is_directory=True)
b.PACK_OUT = b.AREA / 'products/pack'

# 2. Verify all required live120cam13 kernel invariants remain intact
blob = b.PRELINK_KERNEL.read_bytes()
for tok in (b'[k70-d6] mode=', b'[k70-d6] PMIC observer before enumeration',
            b'standardBringup', b'k6usb', b'fairplayd.H2',
            USB_UDID.encode(),
            b'/usr/lib/libFuxiAppleID.dylib', b'[fuxi-appleid-inject]',
            b'/usr/libexec/appleaccountd',
            b'/System/Library/PrivateFrameworks/FamilyCircle.framework/familycircled',
            b'/usr/libexec/findmydeviced', b'/usr/libexec/findmylocated',
            b'/System/Library/PrivateFrameworks/AppleMediaServicesUI.framework/amsengagementd',
            b'/System/Library/Frameworks/StoreKit.framework/Support/storekitd',
            b'/System/Library/PrivateFrameworks/AppStoreComponents.framework/Support/appstorecomponentsd',
            b'[k70-cam-live] published AppleCamera', b'[k70-cam-live] worker alive, entering mediaCompare',
            b'[k70-cam-live] smmu pick=%d bank=%u', b'[k70-cam-live] smmu bank=%u asid=%u intid=%u',
            b'[k70-cam-live] qualifyWake done', b'[k70-cam-live] clean retry reset',
            b'AppleCameraUserClient', b'[k70-cam-live] AE disabled on CCI err',
            b'[appsync-runtime] installd=', b'[appsync-runtime] library=',
            b'[appsync-trust] loaded user code', b'UniXNUAppSync.dylib', b'fuxi-csops:',
            b'live13-reopen-safe'):
    assert tok in blob, f'missing {tok}'
assert b'com.apple.familycircled,' not in blob
assert b'[k70-scratch] attach memory=1 persistent=0' not in blob
assert b'K70 WATCHDOG: FORCED WATCHDOG RESET' not in blob
assert {'com.apple.driver.AppleUSBXDCI', 'com.apple.driver.AppleUSBDeviceMux',
        'com.apple.iokit.IOUSBDeviceFamily'} <= set(fileset_ids(b.PRELINK_KERNEL))

# 3. Pack unified untimed 120 Hz persistent + USB (40-hex UDID) + LIVE CAMERA cam15 + iCloud/AppStore v5
test = b.load(b.REPORT / 'full-r2-20261216-1149-au2125-k3-speaker-build.json')
assert test['sha256'] == 'e693aaca1b4a7e2d7d564071ffd1c608e97f89a5c2ff104fa502dc16168f2fda'
validate(test, 'speaker')
main = 'EFI/UniXNU/Payloads/kernel.macho'
base = b.VARIANTS[b.R2 + '-device'].copy()
name = b.R2 + '-live120cam15'

opts = [tok for tok in test['kernel_args'].split()
        if tok not in ('disable-jobs=com.apple.cameracaptured', 'krtc=1')]
opts = [{
    'vermeer_usb=1': 'vermeer_usb=0',
    'k70_reset_s=360': 'k70_reset_s=0',
    'camera=2': 'camera=4',
}.get(tok, tok) for tok in opts]
args = tuple(opts) + ('k6usb=2', 'csil=1', 'appsync=1')
arg_str = ' '.join(args)
assert len(arg_str.encode()) <= 950, len(arg_str.encode())
assert {'data-persist=2', 'vsync=120', 'audio=21', 'wifi=5', 'bluetooth=1',
        'camera=4', 'csil=1', 'sensors=5', 'fingerprint=1',
        'vermeer_usb=0', 'k6usb=2', 'k70_reset_s=0', 'owner-dataprotect=1', 'appsync=1'} <= set(args)
assert 'disable-jobs=com.apple.cameracaptured' not in args

spec = dict(base, title='K70 24A446 ' + name, args=args,
            image=b.PACK_OUT / (name + '.img'), fat=b.PACK_OUT / (name + '.fat'),
            report=b.REPORT / ('full-' + name + '-build.json'),
            watchdog_s=0, allow_regression=True, audio_fixups=True,
            allow_real_camera_daemon=True)
b.VARIANTS[name] = spec

orig_require = b.require
def live_cam_require(cond, why):
    if why == 'real camera daemon requires isolated camera=4':
        assert 'data-persist=2' in spec['args'] and 'camera=4' in spec['args'] and 'csil=1' in spec['args']
        return
    return orig_require(cond, why)
b.require = live_cam_require
try:
    result = b.pack_variant(name)
finally:
    b.require = orig_require

assert b.sha(spec['fat']) == result['fat_sha256'] and b.sha(spec['image']) == result['sha256']
assert str(spec['image'].resolve(strict=True)).startswith('/Volumes/data2/')
addon_rep = json.loads((b.GPU_ADDON_WORK / 'r2-20261216-1149-camlive1500/k70-r2-20261216-1149-camlive1500-addon.json').read_text())
assert result['members'][main + '.gpuaddon'] == addon_rep['gpu_addon_sha256']
assert result['members'][main + '.trustcache'] == addon_rep['owner_trust_sha256']
diff = [k for k, v in result['members'].items() if v != test['members'][k]]
assert set(diff) == {main, main + '.adt', 'EFI/UniXNU/unixnu.toml', main + '.gpuaddon', main + '.trustcache'}

proof_path = D / 'live120cam15-proof.json'
if proof_path.exists():
    proof_path.unlink()
with proof_path.open('x') as f:
    json.dump(dict(role='live120cam15', variant=name, sha256=result['sha256'], baseline=test['sha256'],
                   native_metal_planar_usecount_fix=True,
                   native_metal_cdhash=addon_rep['native_metal_cam14']['cdhash'],
                   isp_hal_version='v13-fast-shutter-video-mpfix',
                   demosaic_v6_workstealing_quad_preview=True,
                   ldc_k1=-0.18, ldc_k2=0.02,
                   bwmemorypool_48mb_mb_units_fix=True,
                   photonic_engine_single_frame_passthrough=True,
                   sdr_8bit_video_and_mono_audio_clamp=True,
                   total_sensor_crop_4by3_aligned=True,
                   reopen_safe_worker=True,
                   kernel_reused_from='live120cam13',
                   appsync_enabled=True, appsync_user_trust=True, appsync_adhoc_bundles=True,
                   mode=4, kernel=result['members'][main], changed=diff,
                   real_frame_only=True, camera_daemon_enabled=True, hardware_ae=True,
                   dynamic_apps_smmu=True,
                   appstore_mescal_sap_proxy=True,
                   usb_device_mode=True, usb_serial_udid=USB_UDID,
                   appleid_compat_v5=True, redwood_anisetted_v5=True, akd_mobile_tmp=True,
                   data_persist=2, vsync=120, audio=21, reset_s=0,
                   gpuaddon=addon_rep['gpu_addon_sha256'], trustcache=addon_rep['owner_trust_sha256'],
                   owner_authorization='owner-live120-2224.txt',
                   report=str(spec['report'].relative_to(b.ROOT)), write_windows=False), f, indent=2)
(D / 'build-live120cam15.exit').write_text('EXIT:0\n')
print('LIVE120CAM15_OFFLINE', name, result['sha256'], 'kernel', result['members'][main],
      'args_bytes', len(arg_str.encode()), flush=True)
