"""Rebuild ONLY NativeAdrenoMetal inside NativeAdrenoMetal.bundle on /Volumes/data2 with the
cam14 planar-IOSurface per-NBCommandBuffer use-count fix:
- Root cause (proven on live120cam13): QuartzCore (backboardd) caches MTLTexture objects for
  2-plane CAImageQueue IOSurfaces across frames. NBTexture's countUse() incremented
  IOSurfaceUseCount at texture creation and only decremented on NBTexture dealloc, pinning
  every surface in BWPreviewStitcherNode's 10-buffer pool as IOSurfaceIsInUse==true forever
  -> kCVReturnWouldExceedAllocationThreshold (-6689) freeze after exactly 10 displayed frames!
- Fix:
  1. Keep NBTexture countUse() identical for 1-plane/non-planar surfaces (IOSurfaceGetPlaneCount < 2),
     preserving 100% identical behavior for SpringBoard/CAMetalLayer window surfaces.
  2. For >=2-plane surfaces (CAImageQueue camera/video YCbCr surfaces) in backboardd, count
     IOSurfaceIncrementUseCount per NBCommandBuffer execution (trackSurfaceTexture:) and release
     in -[NBCommandBuffer finish] and -[NBCommandBuffer dealloc] (releaseCountedSurfaces).
- Reuses prebuilt V57AP-patched NativeAdrenoMetalPlugin.mm, AdrenoPM4.o, RustPacBoundary.o,
  libadreno_metal_bridge_pac.a, and pinned libvulkan_freedreno.dylib from r2-20261216-1044-c."""
from pathlib import Path
import difflib, hashlib, json, os, plistlib, re, shutil, subprocess, sys

os.umask(0o077)
D = Path(__file__).resolve().parent
ROOT = D.parents[1]
REF_UNIXNU = ROOT / 'build/vermeer-v57ap/full-bringup/gpu-addon-work/r2-20261216-1044-c/UniXNU'
REF_PLUGIN = REF_UNIXNU / 'build/adreno-metal-plugin27'
D2_CACHE = Path('/Volumes/data2/dev/K70-iOS27-build-cache-20261217')
OUT = D2_CACHE / 'adreno-plugin-cam14'
PINNED_TURNIP_SHA = 'c57ecbd4c6d4c24f11386b52d2ddf6db51857a24fb7d3240a2053cf7e08bc9f4'


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def patch_frontend(src: str) -> str:
    nl = '\r\n' if '\r\n' in src else '\n'
    s = src.replace('\r\n', '\n')

    def rep(old: str, new: str):
        nonlocal s
        c = s.count(old)
        assert c == 1, f'Expected 1 occurrence, got {c} for:\n{old}'
        s = s.replace(old, new, 1)

    # 1. Keep NBTexture countUse ONLY for non-planar / 1-plane surfaces (< 2 planes).
    rep(
        '- (void)countUse {if(_surface && !_counted && gCountsSurfaceUse){IOSurfaceIncrementUseCount(_surface);_counted=YES;}}',
        '- (void)countUse {if(_surface && !_counted && gCountsSurfaceUse && IOSurfaceGetPlaneCount(_surface)<2){IOSurfaceIncrementUseCount(_surface);_counted=YES;}}',
    )

    # 2. Add per-NBCommandBuffer planar surface use-count storage & methods.
    rep(
        ' std::vector<WatchedSource> watched;\n}',
        ' std::vector<WatchedSource> watched;\n'
        ' std::mutex countedSurfacesLock;\n'
        ' std::vector<IOSurfaceRef> countedSurfaces;\n'
        '}',
    )
    rep(
        '- (void)watchTexture:(NBTexture *)texture;',
        '- (void)watchTexture:(NBTexture *)texture;\n'
        '- (void)trackSurfaceTexture:(NBTexture *)texture;\n'
        '- (void)releaseCountedSurfaces;',
    )

    # 3. Route all surface texture bindings through trackSurfaceTexture:
    rep(
        ' if(texture && [(NBTexture *)texture surface])[_commandBuffer.surfaces addObject:texture];',
        ' if(texture && [(NBTexture *)texture surface])[_commandBuffer trackSurfaceTexture:(NBTexture *)texture];',
    )
    rep(
        '  if([(NBTexture *)o surface])[self.commandBuffer.surfaces addObject:o];',
        '  if([(NBTexture *)o surface])[self.commandBuffer trackSurfaceTexture:(NBTexture *)o];',
    )
    rep(
        '  NBTexture *texture=(NBTexture *)a.texture;if(texture.surface)[_surfaces addObject:texture];',
        '  NBTexture *texture=(NBTexture *)a.texture;if(texture.surface)[self trackSurfaceTexture:texture];',
    )
    rep(
        '   [_resourceOwners addObject:resolve];if(resolve.surface)[_surfaces addObject:resolve];',
        '   [_resourceOwners addObject:resolve];if(resolve.surface)[self trackSurfaceTexture:resolve];',
    )

    # 4. Implement trackSurfaceTexture:, releaseCountedSurfaces, and call on dealloc & finish.
    rep(
        '- (void)dealloc {DetailSpan timing(17,(uintptr_t)_handle);nmb_command_buffer_release(_handle);}',
        '- (void)trackSurfaceTexture:(NBTexture *)texture {\n'
        ' if(!texture || !texture.surface)return;\n'
        ' [_surfaces addObject:texture];\n'
        ' IOSurfaceRef surface=texture.surface;\n'
        ' if(gCountsSurfaceUse && IOSurfaceGetPlaneCount(surface)>=2) {\n'
        '  static std::atomic<uint64_t> gPlanarUseTracked{0};\n'
        '  if(gPlanarUseTracked.fetch_add(1,std::memory_order_relaxed)==0)\n'
        '   GLOG(@"native-metal: k70-cam14-planar-usecount active (surface=%u planes=%zu)",\n'
        '        IOSurfaceGetID(surface),IOSurfaceGetPlaneCount(surface));\n'
        '  std::lock_guard<std::mutex> lock(countedSurfacesLock);\n'
        '  for(IOSurfaceRef cur:countedSurfaces)if(cur==surface)return;\n'
        '  CFRetain(surface);\n'
        '  IOSurfaceIncrementUseCount(surface);\n'
        '  countedSurfaces.push_back(surface);\n'
        ' }\n'
        '}\n'
        '- (void)releaseCountedSurfaces {\n'
        ' std::vector<IOSurfaceRef> drop;\n'
        ' {std::lock_guard<std::mutex> lock(countedSurfacesLock);drop.swap(countedSurfaces);}\n'
        ' for(IOSurfaceRef surface:drop){IOSurfaceDecrementUseCount(surface);CFRelease(surface);}\n'
        '}\n'
        '- (void)dealloc {[self releaseCountedSurfaces];DetailSpan timing(17,(uintptr_t)_handle);nmb_command_buffer_release(_handle);}',
    )
    rep(
        ' [_surfaces removeAllObjects];[_resourceOwners removeAllObjects];',
        ' [self releaseCountedSurfaces];\n'
        ' [_surfaces removeAllObjects];[_resourceOwners removeAllObjects];',
    )

    if nl != '\n':
        s = s.replace('\n', nl)
    return s


def main():
    assert os.path.ismount('/Volumes/data2') and shutil.disk_usage('/Volumes/data2/dev').free > 20 << 30
    assert (REF_PLUGIN / 'libadreno_metal_bridge_pac.a').is_file()
    assert (REF_PLUGIN / 'AdrenoPM4.o').is_file()
    assert (REF_PLUGIN / 'RustPacBoundary.o').is_file()

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(mode=0o700, parents=True)
    bundle = OUT / 'NativeAdrenoMetal.bundle'
    bundle.mkdir(mode=0o700)

    # Copy & verify pinned libvulkan_freedreno.dylib untouched
    ref_turnip = REF_PLUGIN / 'NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib'
    assert sha256_file(ref_turnip) == PINNED_TURNIP_SHA, 'pinned turnip mismatch'
    turnip_dst = bundle / 'libvulkan_freedreno.dylib'
    shutil.copyfile(ref_turnip, turnip_dst)
    os.chmod(turnip_dst, 0o755)
    subprocess.run(['codesign', '--verify', '--strict', str(turnip_dst)], check=True)
    t_detail = subprocess.run(['codesign', '--display', '--verbose=4', str(turnip_dst)],
                              capture_output=True, text=True, check=True).stderr
    turnip_cdhash = re.search(r'^CDHash=([a-f0-9]{40})$', t_detail, re.M).group(1)
    assert re.search(r'^Page size=4096$', t_detail, re.M)

    # Stage patched NativeBridgeMetalFrontend.mm in OUT/src/
    src_dir = OUT / 'src'
    src_dir.mkdir(mode=0o700)
    ref_frontend = REF_UNIXNU / 'drivers/AdrenoMetal/NativeBridgeMetalFrontend.mm'
    ref_plugin_mm = REF_UNIXNU / 'drivers/AdrenoMetal/NativeAdrenoMetalPlugin.mm'
    orig_text = ref_frontend.read_text()
    patched_text = patch_frontend(orig_text)
    patched_mm = src_dir / 'NativeBridgeMetalFrontend.mm'
    patched_mm.write_text(patched_text)
    diff_text = ''.join(difflib.unified_diff(
        orig_text.splitlines(True), patched_text.splitlines(True),
        'a/NativeBridgeMetalFrontend.mm', 'b/NativeBridgeMetalFrontend.mm',
    ))
    (OUT / 'NativeBridgeMetalFrontend.cam14.patch').write_text(diff_text)

    # Compute updated build ID and gpu-build.json
    gpu_build = json.loads((REF_PLUGIN / 'NativeAdrenoMetal.bundle/gpu-build.json').read_text())
    metal_build_id = hashlib.sha256(patched_text.encode()).hexdigest()
    gpu_build['metal_source_sha256'] = metal_build_id
    gpu_build['cam14_planar_usecount_fix'] = True
    (bundle / 'gpu-build.json').write_text(json.dumps(gpu_build, indent=2) + '\n')

    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    exe = bundle / 'NativeAdrenoMetal'
    link_map = OUT / 'NativeAdrenoMetal.map'
    cmd = [
        'xcrun', 'clang++',
        '-target', 'arm64e-apple-ios27.0',
        '-isysroot', sdk,
        '-O2', '-g', '-Wall', '-Wextra', '-Werror', '-fstack-protector-strong',
        f'-DNATIVE_METAL_BUILD_ID="{metal_build_id}"',
        '-std=c++17', '-fobjc-arc', '-Wno-deprecated-declarations', '-bundle',
        '-I', str(REF_UNIXNU / 'drivers/AdrenoMetal'),
        '-I', str(REF_UNIXNU / 'drivers/Adreno740'),
        '-I', str(REF_UNIXNU / 'kits/AdrenoPM4'),
        '-I', str(REF_UNIXNU / '.cache/mesa-work/include'),
        '-I', str(REF_UNIXNU / 'build/turnip-smoke'),
        '-x', 'objective-c++',
        str(ref_plugin_mm),
        str(patched_mm),
        '-x', 'none',
        str(REF_PLUGIN / 'AdrenoPM4.o'),
        str(REF_PLUGIN / 'libadreno_metal_bridge_pac.a'),
        str(REF_PLUGIN / 'RustPacBoundary.o'),
        f'-Wl,-map,{link_map}',
        '-Wl,-dead_strip',
        '-lobjc', '-framework', 'Foundation', '-framework', 'Metal', '-framework', 'IOSurface',
        '-o', str(exe),
    ]
    print('Compiling & linking patched NativeAdrenoMetal...', flush=True)
    subprocess.run(cmd, check=True)

    # Apply arm64e Rust PAC rewrite + strip
    subprocess.run([
        sys.executable, str(ROOT / 'src/UniXNU/scripts/rust-pac-rewrite.py'),
        str(exe), str(link_map), 'libadreno_metal_bridge_pac.a',
    ], check=True)
    subprocess.run(['strip', '-x', str(exe)], check=True)
    if (bundle / 'NativeAdrenoMetal.dSYM').exists():
        shutil.move(bundle / 'NativeAdrenoMetal.dSYM', OUT / 'NativeAdrenoMetal.dSYM')
    os.chmod(exe, 0o755)

    # Write Info.plist and 4K-page ad-hoc sign bundle (covers final libvulkan_freedreno.dylib + NativeAdrenoMetal)
    (bundle / 'Info.plist').write_bytes(plistlib.dumps(dict(
        CFBundleIdentifier='org.blu-sharky.NativeAdrenoMetal',
        CFBundleExecutable='NativeAdrenoMetal',
        CFBundlePackageType='BNDL',
        CFBundleVersion='1',
        CFBundleShortVersionString='1',
        NSPrincipalClass='NativeAdrenoMetalDevice',
        MinimumOSVersion='27.0',
    ), fmt=plistlib.FMT_XML))
    subprocess.run([
        'codesign', '--force', '--sign', '-', '--pagesize', '4096',
        '--identifier', 'org.blu-sharky.NativeAdrenoMetal', str(bundle),
    ], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(bundle)], check=True)
    detail = subprocess.run(['codesign', '--display', '--verbose=4', str(bundle)],
                            capture_output=True, text=True, check=True).stderr
    cdhash = re.search(r'^CDHash=([a-f0-9]{40})$', detail, re.M).group(1)
    assert re.search(r'^Page size=4096$', detail, re.M), 'must be 4K page signed'

    header = exe.read_bytes()[:16]
    magic, cputype, subtype = (int.from_bytes(header[0:4], 'little'),
                               int.from_bytes(header[4:8], 'little'),
                               int.from_bytes(header[8:12], 'little'))
    assert (magic, cputype, subtype & 0xffffff) == (0xfeedfacf, 0x100000c, 2), 'must be arm64e Mach-O'

    blob = exe.read_bytes()
    for need in (b'k70-cam14-planar-usecount active', b'ImageIO HDR Metal disabled on AdrenoMetal',
                 b'trackSurfaceTexture:', b'releaseCountedSurfaces'):
        assert need in blob, f'missing expected marker {need!r}'

    report = dict(
        bundle='NativeAdrenoMetal.bundle',
        cdhash=cdhash,
        turnip_cdhash=turnip_cdhash,
        turnip_sha256=PINNED_TURNIP_SHA,
        executable_sha256=sha256_file(exe),
        executable_bytes=exe.stat().st_size,
        metal_source_sha256=metal_build_id,
        cam14_planar_usecount_fix=True,
    )
    (OUT / 'trust.json').write_text(json.dumps(report, indent=2) + '\n')
    print(f"PASS NativeAdrenoMetal cam14 built ({exe.stat().st_size} B, cdhash={cdhash}, "
          f"turnip={turnip_cdhash}, sha256={report['executable_sha256'][:12]})", flush=True)


if __name__ == '__main__':
    main()
