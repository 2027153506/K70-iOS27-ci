#!/bin/bash
set -euo pipefail
WORK="${CM_BUILD_DIR:-$PWD}/k70-ci-author"
SOURCE="$WORK/source"
rm -rf "$SOURCE"
mkdir -p "$SOURCE"
git init -q "$SOURCE"
git -C "$SOURCE" remote add origin https://github.com/antisali996-dot/K70-iOS27-ci.git
git -C "$SOURCE" fetch -q --depth 1 origin 4b8beabda043634d1d69be017e9e2e60574a1003
git -C "$SOURCE" checkout -q FETCH_HEAD
test "$(git -C "$SOURCE" rev-parse HEAD)" = 4b8beabda043634d1d69be017e9e2e60574a1003
cd "$SOURCE"
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_ENV_HINTS=1
export REF_OS=ipados-27.0.1-24A446 PHONE=ios-27.0.1-24A446-v57ap
export IPSW_TAG=v3.1.761 IPSW_SHA256=5c2b714ac5dbb3f9487402766626a59304aa101d65c4ed1ded908f15bd55f816
export RUNNER_TEMP="$WORK/runner-temp" RUNNER_OS=macOS RUNNER_ARCH=ARM64
export GITHUB_ENV="$WORK/github-env" GITHUB_PATH="$WORK/github-path"
export GITHUB_REPOSITORY=2027153506/K70-iOS27-ci GITHUB_RUN_ID=coda-20261225 GITHUB_RUN_ATTEMPT=1
export GITHUB_ACTIONS=true GITHUB_WORKSPACE="$SOURCE" GITHUB_TOKEN=""
mkdir -p "$RUNNER_TEMP"
: > "$GITHUB_ENV"
: > "$GITHUB_PATH"
load_ci_env() {
  set -a
  if [ -s "$GITHUB_ENV" ]; then . "$GITHUB_ENV"; fi
  set +a
  if [ -s "$GITHUB_PATH" ]; then
    while IFS= read -r p || [ -n "$p" ]; do
      if [ -n "$p" ]; then case ":$PATH:" in *":$p:"*) ;; *) PATH="$p:$PATH";; esac; fi
    done < "$GITHUB_PATH"
    export PATH
  fi
}

echo "################ STEP 1: Clone the 10 pinned dependencies into src/ ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/02-deps.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=02-deps utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
export GIT_TERMINAL_PROMPT=0
mkdir -p src
python3 - <<'PY' > "$RUNNER_TEMP/deps.tsv"
import json
lock = json.load(open('sources.lock.json', encoding='utf-8'))
for d in lock['dependencies']:
    print(d['dir'].split('/')[-1], d['url'], d['commit'], sep='\t')
PY
while IFS=$'\t' read -r dir url sha; do
  echo "=== $dir $sha"
  target="src/$dir"
  if [ ! -d "$target/.git" ]; then
    git clone --no-checkout --filter=blob:none "$url" "$target"
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    if git -C "$target" fetch -q --depth 1 origin "$sha"; then ok=1; break; fi
    echo "  fetch attempt $attempt failed; retry in $((attempt*5))s"
    sleep $((attempt*5))
  done
  test "$ok" = 1 || { echo "fetch failed: $dir"; exit 1; }
  git -C "$target" checkout -q --detach "$sha"
  test "$(git -C "$target" rev-parse HEAD)" = "$sha" || { echo "wrong pin: $dir"; exit 1; }
  subok=0
  for attempt in 1 2 3 4 5; do
    if git -C "$target" submodule update -q --init --recursive --depth 1; then subok=1; break; fi
    echo "  submodule attempt $attempt failed; retry in $((attempt*5))s"
    sleep $((attempt*5))
  done
  test "$subok" = 1 || { echo "submodules failed: $dir"; exit 1; }
done < "$RUNNER_TEMP/deps.tsv"
test "$(git -C src/vermeer-macos-reference rev-parse HEAD)" = c485fd40a7a14fdce38b803fb165e7a1cdaf8477
)

echo "################ STEP 2: Install the host toolchain ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/03-toolchain.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=03-toolchain utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
brew install llvm@22 lld@22 mtools dtc make pkgconf meson ninja bison flex glslang shaderc spirv-tools
# Rust 1.98.0 + rust-src via rustup: build-adreno-metal-bridge.py:144 runs
# `cargo +1.98.0 -Z build-std=std,panic_unwind build --target arm64e-apple-ios`,
# which Homebrew's rust formula cannot serve (no +toolchain, no rust-src).
if ! command -v rustup >/dev/null 2>&1; then
  curl -fsSL --retry 5 -o "$RUNNER_TEMP/rustup-init.sh" https://sh.rustup.rs
  sh "$RUNNER_TEMP/rustup-init.sh" -y --no-modify-path --profile minimal --default-toolchain none
fi
export PATH="$HOME/.cargo/bin:$PATH"
rustup toolchain install 1.98.0 --component rust-src
echo "$HOME/.cargo/bin" >> "$GITHUB_PATH"
python3 -m venv tools/env
# bin/host puts tools/env/bin ahead of /usr/bin; macOS ships GNU Make 3.81,
# which does not understand EDK2 grouped target `&:` and corrupts VfrLexer.cpp.
printf '#!/bin/sh\nexec /opt/homebrew/opt/make/bin/gmake "$@"\n' > tools/env/bin/make
chmod +x tools/env/bin/make
./bin/host python -m pip install --upgrade pip
./bin/host python -m pip install -r tools/usb-requirements.txt
./bin/host python -m pip install PyYAML cryptography edk2-pytool-extensions edk2-pytool-library pefile GitPython rich
if ! ./bin/host python -m pip install uefi-firmware; then
  echo "uefi-firmware failed on $(./bin/host python -V); retrying on a supported python"
  for py in python@3.13 python@3.12 python@3.11; do
    brew install "$py" || continue
    bin="$(brew --prefix "$py")/bin/python3"
    [ -x "$bin" ] || continue
    rm -rf tools/env
    "$bin" -m venv tools/env
    printf '#!/bin/sh\nexec /opt/homebrew/opt/make/bin/gmake "$@"\n' > tools/env/bin/make
    chmod +x tools/env/bin/make
    ./bin/host python -m pip install --upgrade pip
    ./bin/host python -m pip install -r tools/usb-requirements.txt
    ./bin/host python -m pip install PyYAML cryptography edk2-pytool-extensions edk2-pytool-library pefile GitPython rich
    if ./bin/host python -m pip install uefi-firmware; then
      echo "uefi-firmware installed on $("$bin" -V)"
      break
    fi
  done
fi
./bin/host python -c "import uefi_firmware.uefi, yaml, cryptography, pefile, git; print('py deps ok')"
# bin/host resets PATH to a fixed list without ~/.cargo/bin or
# /opt/homebrew/opt/rustup/bin (the keg-only Homebrew rustup on the
# runner), so the GPU addon's build-adreno-metal-bridge.py cannot find
# `cargo`. Expose the rustup proxies through tools/env/bin, which
# bin/host puts early on PATH. Done after any venv rebuild above.
for tool in cargo rustc rustup rustdoc; do
  tool_path="$(command -v "$tool" 2>/dev/null || true)"
  if [ -z "$tool_path" ] && [ -x "/opt/homebrew/opt/rustup/bin/$tool" ]; then
    tool_path="/opt/homebrew/opt/rustup/bin/$tool"
  fi
  [ -n "$tool_path" ] || { echo "MISSING TOOL after rustup setup: $tool"; exit 1; }
  ln -sf "$tool_path" "tools/env/bin/$tool"
done
ls -l tools/env/bin/cargo tools/env/bin/rustc tools/env/bin/rustup
./bin/host sh -c 'command -v cargo && cargo +1.98.0 --version && rustc --version'
)

echo "################ STEP 3: Create cache and stage-log directories ################"
load_ci_env
(
mkdir -p cache logs/stages
)

echo "=== RESTORE board/ci-inputs from release (Codemagic substitution for GitHub artifact step) ==="
curl -fsSL -o "$RUNNER_TEMP/author-inputs.tar.gz" "https://github.com/2027153506/K70-iOS27-ci/releases/download/author-build-inputs/author-inputs.tar.gz"
tar -xzf "$RUNNER_TEMP/author-inputs.tar.gz" -C .
mkdir -p logs reports cache/dt build/reference
mkdir -p build/vermeer-v57ap/payload
mkdir -p build/vermeer-v57ap/day-bringup/ios27
mkdir -p private/android/stock private/android/board-assets cache/stock-vermeer/RawFiles
mkdir -p build/vermeer-v57ap/full-bringup/feeds build/vermeer-v57ap/full-bringup/fw/gpu
mkdir -p build/vermeer-v57ap/full-bringup/os-assets build/vermeer-v57ap/full-bringup/m4-userspace build/vermeer-v57ap/full-bringup/m5-userspace
mkdir -p build/vermeer-v57ap/full-bringup/gpu-addon-work
cp art/board/build_vermeer-v57ap_vermeer-cn-firmware.dtb build/vermeer-v57ap/vermeer-cn-firmware.dtb
cp art/board/build_vermeer-v57ap_vermeer-cn-hardware.dtb build/vermeer-v57ap/vermeer-cn-hardware.dtb
cp art/board/reports_vermeer-board.json reports/vermeer-board.json
cp art/board/reports_vermeer-uefi-memory.json reports/vermeer-uefi-memory.json
cp art/board/reports_day-uefi-build.json reports/day-uefi-build.json
cp art/board/ci-inputs_stock_merged.dtb private/android/stock/merged.dtb
cp art/board/ci-inputs_stock-verification.json reports/stock-verification.json
cp ci-inputs/live.dtb private/android/live.dtb
cp ci-inputs/readback.json private/android/readback.json
cp ci-inputs/stock-components.json reports/stock-components.json
cp ci-inputs/board-assets/capture.json private/android/board-assets/capture.json
cp ci-inputs/board-assets/host-verified.json private/android/board-assets/host-verified.json
cp ci-inputs/RawFiles/* cache/stock-vermeer/RawFiles/
DAYFV=build/vermeer-v57ap/day-bringup/uefi/firmware/Build/vermeerPkg/DEBUG_CLANGPDB/FV
mkdir -p "$DAYFV"
cp art/board/build_vermeer-v57ap_day-bringup_uefi_firmware_Build_vermeerPkg_DEBUG_CLANGPDB_FV_SILICIUM_UEFI.fd "$DAYFV/SILICIUM_UEFI.fd"
EFI=build/vermeer-v57ap/day-bringup/uefi/firmware
mkdir -p "$EFI"
rsync -a --exclude=.git --exclude=__pycache__ src/uefi-vermeer/BootShim "$EFI/"
rsync -a --exclude=.git --exclude=__pycache__ src/uefi-vermeer/Resources "$EFI/"
cp art/addon/k70-fix-d4.gpuaddon art/addon/k70-fix-d4-owner.trustcache art/addon/k70-fix-d4-addon.json build/vermeer-v57ap/full-bringup/gpu-addon-work/
echo "=== RESTORE done ==="

echo "################ STEP 6: Prepare the full-chain inputs ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/06-prepare-inputs.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=06-prepare-inputs utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
F="$PWD/build/vermeer-v57ap/full-bringup"
export GIT_TERMINAL_PROMPT=0

clone_pin () {  # dir url sha
  local dir="$1" url="$2" sha="$3"
  if [ ! -d "$dir/.git" ]; then
    git clone --no-checkout --filter=blob:none "$url" "$dir"
  fi
  local ok=0
  for attempt in 1 2 3 4 5; do
    if git -C "$dir" fetch -q --depth 1 origin "$sha"; then ok=1; break; fi
    echo "  fetch $dir attempt $attempt failed"; sleep $((attempt*5))
  done
  test "$ok" = 1 || { echo "cannot fetch $dir $sha"; exit 1; }
  git -C "$dir" checkout -q --detach FETCH_HEAD
  test "$(git -C "$dir" rev-parse HEAD)" = "$sha" || { echo "wrong pin $dir"; exit 1; }
}

echo "===== feeds ====="
SM8550_COMMIT=$(python3 - <<'PY'
import tomllib
d = tomllib.load(open('src/UniXNU-fuxi/feeds.toml', 'rb'))
print([s for s in d['source'] if s.get('name') == 'sm8550'][0]['commit'])
PY
)
echo "UniXNU-sm8550-common feed pin: $SM8550_COMMIT"
clone_pin "$F/feeds/UniXNU-sm8550-common" "https://github.com/UniXNU/UniXNU-sm8550-common.git" "$SM8550_COMMIT"
test -f "$F/feeds/UniXNU-sm8550-common/kits/Sm8550Platform/Sm8550VideoCc.c"
test -f "$F/feeds/UniXNU-sm8550-common/kits/Sm8550Platform/Sm8550AppsSmmu.c"

rm -rf "$F/feeds/QcomIris"
cp -R src/UniXNU-fuxi/drivers/QcomIris "$F/feeds/QcomIris"
./bin/host python "$F/feeds/QcomIris/tools/fetch-sources.py"
test -f "$F/feeds/QcomIris/deps/linux/drivers/media/platform/qcom/iris/iris_vpu_buffer.c"

./bin/host python - <<'PY' > "$RUNNER_TEMP/component-pins.tsv"
import tomllib
# The iOS 27 profile's components.toml pins QcaBluetooth a4740937 (with the --os userspace option);
# the core components.toml pin 22ff97f predates it and build-bluetooth-userspace.py passes --os.
d = tomllib.load(open('src/UniXNU-ios/components.toml', 'rb'))
want = {'Ath12kWifi', 'QcaBluetooth'}
for c in d['component']:
    if c['id'] in want:
        print(c['id'], c['repository'], c['revision'], sep='\t')
PY
while IFS=$'\t' read -r name repo rev; do
  echo "component $name pin: $rev"
  clone_pin "$F/feeds/$name" "$repo" "$rev"
done < "$RUNNER_TEMP/component-pins.tsv"
test -f "$F/feeds/Ath12kWifi/include/nw_abi.h"
test -f "$F/feeds/Ath12kWifi/tools/build-supplicant.py"
test -f "$F/feeds/QcaBluetooth/include/qbt.h"
# Ath12kWifi's fetch-sources.py clones the moving releng/15.1 tip (3eb35a58...)
# and then demands the locked commit 95719d8a...; pre-seed deps/freebsd at the
# locked commit so its "preserve existing checkout" branch verifies and proceeds.
# Done here (right after the feed clone) because build_k70_ath12k_wifi.py also
# invokes Ath12kWifi/tools/fetch-sources.sh during the full kernel build, even
# when the userspace/addon steps are skipped via addon_run reuse.
FB="$F/feeds/Ath12kWifi/deps/freebsd"
if [ ! -d "$FB/.git" ]; then
  git init -q "$FB"
  git -C "$FB" remote add origin https://github.com/freebsd/freebsd-src.git
  fok=0
  for attempt in 1 2 3 4 5; do
    if git -C "$FB" fetch -q --depth 1 --filter=blob:none origin 95719d8a895bf8170851e9844d9b4092b1d2b6fe; then fok=1; break; fi
    echo "freebsd fetch attempt $attempt failed"; sleep $((attempt*5))
  done
  test "$fok" = 1 || { echo "cannot fetch locked freebsd commit"; exit 1; }
  git -C "$FB" sparse-checkout init --cone
  git -C "$FB" checkout -q --detach FETCH_HEAD
fi
test "$(git -C "$FB" rev-parse HEAD)" = 95719d8a895bf8170851e9844d9b4092b1d2b6fe

clone_pin "$F/feeds/IOHIDFamily" "https://github.com/apple-oss-distributions/IOHIDFamily.git" "e31e90a24c27ad6cbe981650d12a1a4124065b03"
test -f "$F/feeds/IOHIDFamily/IOHIDFamily/IOHIDDevice.h"
echo "K70_IOHID_DIR=$F/feeds/IOHIDFamily" >> "$GITHUB_ENV"

echo "===== GPU/VPU firmware ====="
need () { [ -f "$1" ] || { echo "MISSING $1"; exit 1; }; }
need ci-inputs/fw/gpu/gmu_gen70200.bin
need ci-inputs/fw/gpu/a740_sqe.fw
need ci-inputs/fw/gpu/a740_zap.mbn
need ci-inputs/fw/vpu/vpu30_4v.mbn
cp ci-inputs/fw/gpu/gmu_gen70200.bin ci-inputs/fw/gpu/a740_sqe.fw ci-inputs/fw/gpu/a740_zap.mbn "$F/fw/gpu/"
test "$(stat -f%z "$F/fw/gpu/gmu_gen70200.bin")" = 66844
test "$(shasum -a 256 "$F/fw/gpu/gmu_gen70200.bin" | cut -d' ' -f1)" = 1a2a419c39046d3141fc5fed5aa7f971de2db40cc7a1d89693c3e26fad64dd98
test "$(stat -f%z "$F/fw/gpu/a740_sqe.fw")" = 76724
test "$(shasum -a 256 "$F/fw/gpu/a740_sqe.fw" | cut -d' ' -f1)" = 96fee336424b139100fc60b5b45a907360e4b3936d7e1d00406b9bd80ca48473
test "$(stat -f%z "$F/fw/gpu/a740_zap.mbn")" = 12088
test "$(shasum -a 256 "$F/fw/gpu/a740_zap.mbn" | cut -d' ' -f1)" = e657da0d1ac47025caefef1c52e802e51491613476692975008616aaf9e2b4ec
# Official OEM-signed /odm/firmware VPU firmware (Xiaomi attestation); enables video decode.
mkdir -p "$F/fw/vpu"
cp ci-inputs/fw/vpu/vpu30_4v.mbn "$F/fw/vpu/vpu30_4v.mbn"
test "$(stat -f%z "$F/fw/vpu/vpu30_4v.mbn")" = 2306664
test "$(shasum -a 256 "$F/fw/vpu/vpu30_4v.mbn" | cut -d' ' -f1)" = 6f108aec761938fab73de940d3f41280cdfcd7ac5d08a195cae79278f9ba23cc

echo "===== 24A446 volumes for OS assets ====="
archive="cache/ipsw_${IPSW_TAG#v}_macOS_arm64.tar.gz"
url="https://github.com/blacktop/ipsw/releases/download/${IPSW_TAG}/ipsw_${IPSW_TAG#v}_macOS_arm64.tar.gz"
if [ ! -f "$archive" ]; then
  curl -fsSL --retry 5 --max-time 600 -o "$archive" "$url"
fi
got=$(shasum -a 256 "$archive" | cut -d' ' -f1)
echo "ipsw cli sha256 $got"
test "$got" = "$IPSW_SHA256" || { echo "FAILED: ipsw archive digest"; exit 1; }
mkdir -p tools/env/ios-tools
tar -xzf "$archive" -C tools/env/ios-tools ipsw
chmod +x tools/env/ios-tools/ipsw
./bin/host python tools/phone_inputs.py 2>&1 | tail -10
# The seed always needs OS.raw. Fetch only OS (not SystemOS) even when
# reusing the unchanged addon, so no old seed artifact can sneak in.
./bin/host python tools/iphone_volumes.py OS 2>&1 | tail -20
./bin/host python tools/verify_volumes.py OS 2>&1 | tail -20
test -f build/iphone-volumes/verified/OS.raw
if [ -n "50966327106" ]; then
  echo "addon_run=50966327106: skipping OS asset extraction; OS.raw retained for fresh Data seed"
else
echo "===== extract OS assets for Bluetooth / audio HAL / launchd ====="
./bin/host python - <<'PY'
import hashlib, plistlib, shutil, subprocess, sys
from pathlib import Path
raw = Path('build/iphone-volumes/verified/OS.raw')
out = Path('build/vermeer-v57ap/full-bringup/os-assets')
out.mkdir(parents=True, exist_ok=True)
att = plistlib.loads(subprocess.check_output([
    'hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage',
    '-readonly', '-nobrowse', '-noverify', '-noautofsck', '-plist', str(raw)]))
ents = att.get('system-entities', [])
mount = next(Path(e['mount-point']) for e in ents
             if e.get('mount-point') and (Path(e['mount-point']) / 'sbin/launchd').is_file())
whole = next(e['dev-entry'] for e in ents
             if e.get('dev-entry', '').startswith('/dev/disk') and e['dev-entry'].count('s') == 1)
try:
    src = mount / 'usr/sbin/bluetoothd'
    assert src.is_file(), f'missing {src}'
    shutil.copy2(src, out / 'bluetoothd'); (out / 'bluetoothd').chmod(0o755)
    src = mount / 'System/Library/Audio/Plug-Ins/HAL/BTAudioHALPlugin.driver'
    assert src.is_dir(), f'missing {src}'
    dst = out / 'BTAudioHALPlugin.driver'
    if dst.exists(): shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True)
    src = mount / 'System/Library/xpc/launchd.plist'
    assert src.is_file(), f'missing {src}'
    shutil.copy2(src, out / 'launchd.plist')
finally:
    subprocess.run(['hdiutil', 'detach', whole, '-force'], check=False)
for p in sorted(out.rglob('*')):
    if p.is_file():
        print('asset', p.relative_to(out), p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()[:16])
PY
test -f "$F/os-assets/bluetoothd"
test -f "$F/os-assets/launchd.plist"
test -d "$F/os-assets/BTAudioHALPlugin.driver"
fi
)

echo "################ STEP 7: Generate and APFS-verify the fresh 15 GiB Data seed ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/07-data-seed.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=07-data-seed utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
test -f build/iphone-volumes/verified/OS.raw
mkdir -p build/vermeer-v57ap/day-bringup/ios27
sudo ./bin/host python tools/day_make_data_seed.py --gib 15
sudo chown -R "$(id -u):$(id -g)" build/vermeer-v57ap/day-bringup
./bin/host python - <<'PY'
import hashlib, json, re, sys
from pathlib import Path
d = Path('build/vermeer-v57ap/day-bringup/ios27')
report = json.loads((d / 'vermeer-data-15gib.json').read_text(encoding='utf-8'))
raw = d / 'vermeer-data-15gib.dbr'
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(8 << 20), b''):
            h.update(c)
    return h.hexdigest()
final = report.get('metadata_final', {})
checks = {
    'fresh seed (reused is False)': report.get('reused') is False,
    'logical 15 GiB': report.get('logical_bytes') == 16106127360,
    'seed sha matches actual file': raw.is_file() and report.get('encoded_sha256') == sha(raw),
    'volume UUID format': bool(re.fullmatch(r'[0-9A-F-]{36}', str(report.get('volume_uuid')))),
    'metadata verification passes': report.get('metadata_verified') is True and final.get('status') == 'pass',
    'all metadata rows pass': final.get('metadata_mismatches') == 0 and final.get('failures') == [],
    'factory baseline 178 rows pass': final.get('baseline_rows') == 178 and final.get('baseline_mismatches') == 0,
    'logical file contents match': final.get('content_mismatches') == 0 and final.get('content_checked_files') == final.get('expected_content_files') and final.get('merged_content_checked', 0) > 0,
    'actual APFS re-read table exists': Path(final.get('table', '')).is_file() and Path(final.get('diff_table', '')).is_file(),
}
for k, v in checks.items():
    print(('  OK   ' if v else '  FAIL '), k)
if not all(checks.values()):
    sys.exit(1)
diff = Path(final['diff_table']).read_text(encoding='utf-8').splitlines()[1:]
bad = [line for line in diff if '\tFAIL\t' in line]
if bad:
    print('FAIL metadata diff rows:', bad[:5])
    sys.exit(1)
print('SEED VERIFIED uuid=%s sha256=%s rows=%d baseline_rows=%d' % (
    report['volume_uuid'], report['encoded_sha256'], final['rows'], final['baseline_rows']))
PY
rm -rf build/iphone-volumes
df -h / | tail -1
)

echo "################ STEP 8: Preflight - assert everything before compiling anything ################"
load_ci_env
(
export ADDON_RUN='50966327106'
set -euo pipefail
echo "===== tools ====="
for t in clang llvm-objcopy llvm-nm llvm-objdump llvm-as mformat mcopy dtc fdtput fdtget cargo rustup glslc spirv-val meson ninja bison flex glslangValidator git; do
  p=$(command -v "$t" 2>/dev/null || true)
  if [ -z "$p" ]; then
    p=$(ls /opt/homebrew/opt/llvm@22/bin/"$t" 2>/dev/null || true)
  fi
  [ -n "$p" ] || { echo "MISSING TOOL: $t"; exit 1; }
  printf '  %-16s %s\n' "$t" "$p"
done
./bin/host sh -c 'command -v make; make --version | head -1'
./bin/host sh -c 'make --version | head -1' | grep -qE 'GNU Make ([4-9]|[1-9][0-9])' \
  || { echo "make via bin/host is not 4.x+; EDK2 grouped targets need it"; exit 1; }

echo "===== Rust 1.98.0 + rust-src ====="
cargo +1.98.0 --version
rustup component list --toolchain 1.98.0 --installed | grep -q '^rust-src' \
  || { echo "MISSING rust-src for toolchain 1.98.0"; exit 1; }
rustc --version
# The addon step runs under ./bin/host, whose PATH is a fixed list;
# assert cargo/rustc/rust-src resolve in that environment too.
./bin/host sh -c 'command -v cargo; command -v rustc; cargo +1.98.0 --version; rustc +1.98.0 --version'
./bin/host sh -c 'rustup component list --toolchain 1.98.0 --installed' | grep -q '^rust-src' \
  || { echo "MISSING rust-src for toolchain 1.98.0 via bin/host"; exit 1; }

echo "===== python packages ====="
./bin/host python - <<'PY'
import sys
need = ['uefi_firmware.uefi', 'yaml', 'cryptography', 'pefile', 'git']
bad = 0
for m in need:
    try:
        __import__(m)
        print('  OK  ', m)
    except Exception as exc:
        print('  MISSING', m, exc)
        bad += 1
sys.exit(1 if bad else 0)
PY

echo "===== Apple clang warning-flag compatibility (build_live120cam13.py) ====="
remove=""
for flag in -Wno-unnecessary-virtual-specifier -Wno-ms-bitfield-padding; do
  if ! ./bin/host clang++ -fsyntax-only -x c++ -Werror "$flag" /dev/null 2>/dev/null; then
    remove="$remove x$flag"
  fi
done
if [ -n "$remove" ]; then
  echo "CCC_OVERRIDE_OPTIONS=#$remove" >> "$GITHUB_ENV"
  echo "CCC_OVERRIDE_OPTIONS=#$remove"
else
  echo "  current clang supports all known -Wno-* flags"
fi

echo "===== directories ====="
for d in build/vermeer-v57ap/payload \
         build/vermeer-v57ap/day-bringup/ios27 \
         build/vermeer-v57ap/day-bringup/uefi/firmware/BootShim \
         build/vermeer-v57ap/day-bringup/uefi/firmware/Resources/Configs \
         build/vermeer-v57ap/day-bringup/uefi/firmware/Resources/Scripts \
         build/vermeer-v57ap/full-bringup/feeds/UniXNU-sm8550-common \
         build/vermeer-v57ap/full-bringup/feeds/QcomIris \
         build/vermeer-v57ap/full-bringup/feeds/Ath12kWifi \
         build/vermeer-v57ap/full-bringup/feeds/QcaBluetooth \
         build/vermeer-v57ap/full-bringup/feeds/IOHIDFamily \
         build/vermeer-v57ap/full-bringup/fw/gpu \
         build/vermeer-v57ap/full-bringup/fw/vpu \
         build/vermeer-v57ap/full-bringup/os-assets \
         build/vermeer-v57ap/full-bringup/m4-userspace \
         build/vermeer-v57ap/full-bringup/m5-userspace \
         private/android/stock \
         private/android/board-assets \
         cache/stock-vermeer/RawFiles; do
  [ -d "$d" ] || { echo "MISSING DIR: $d"; exit 1; }
  printf '  %-72s OK\n' "$d"
done
[ -n "${K70_IOHID_DIR:-}" ] && [ -f "$K70_IOHID_DIR/IOHIDFamily/IOHIDDevice.h" ] \
  || { echo "MISSING K70_IOHID_DIR/IOHIDFamily/IOHIDDevice.h"; exit 1; }

echo "===== restored / prepared files and digests ====="
./bin/host python - <<'PY'
import hashlib, json, os, sys
from pathlib import Path
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(8 << 20), b''):
            h.update(c)
    return h.hexdigest()
F = 'build/vermeer-v57ap/full-bringup'
addon_run = os.environ.get('ADDON_RUN', '')
files = {
    'DATA_SEED': 'build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.dbr',
    'DATA_REPORT': 'build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.json',
    'FDT': 'build/vermeer-v57ap/vermeer-cn-firmware.dtb',
    'HW': 'build/vermeer-v57ap/vermeer-cn-hardware.dtb',
    'DAY_FD': 'build/vermeer-v57ap/day-bringup/uefi/firmware/Build/vermeerPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd',
    'DAY_UEFI_REPORT': 'reports/day-uefi-build.json',
    'BOARD_REPORT': 'reports/vermeer-board.json',
    'STOCK_MERGED': 'private/android/stock/merged.dtb',
    'GPU_GMU': F + '/fw/gpu/gmu_gen70200.bin',
    'GPU_SQE': F + '/fw/gpu/a740_sqe.fw',
    'GPU_ZAP': F + '/fw/gpu/a740_zap.mbn',
    'GPU_VPU': F + '/fw/vpu/vpu30_4v.mbn',
    'OS_BLUETOOTH': F + '/os-assets/bluetoothd',
    'OS_LAUNCHD_PLIST': F + '/os-assets/launchd.plist',
    'HID_DEVICE_H': F + '/feeds/IOHIDFamily/IOHIDFamily/IOHIDDevice.h',
    'SM8550_VIDEO': F + '/feeds/UniXNU-sm8550-common/kits/Sm8550Platform/Sm8550VideoCc.c',
    'SM8550_APPS_SMMU': F + '/feeds/UniXNU-sm8550-common/kits/Sm8550Platform/Sm8550AppsSmmu.c',
    'IRIS_VPU_BUFFER': F + '/feeds/QcomIris/deps/linux/drivers/media/platform/qcom/iris/iris_vpu_buffer.c',
    'ATH12K_ABI': F + '/feeds/Ath12kWifi/include/nw_abi.h',
    'ATH12K_BUILD': F + '/feeds/Ath12kWifi/tools/build-supplicant.py',
    'QBT_H': F + '/feeds/QcaBluetooth/include/qbt.h',
    'WIFI_SCRIPT': 'src/UniXNU-fuxi/scripts/build-wifi-userspace.py',
    'BT_SCRIPT': 'src/UniXNU-fuxi/scripts/build-bluetooth-userspace.py',
    'AUDIO_SCRIPT': 'src/UniXNU-fuxi/scripts/build-audio-hal.py',
    'AUDIO_HAL_SRC': 'src/UniXNU-fuxi/hal/ShengAudioPlugIn.c',
    'SHENG_HID': 'src/vermeer-macos-reference/drivers/ShengHidInput/NativeHidInput.cpp',
    'GENI_SPI': 'src/UniXNU/drivers/QcomGeniSpi/GeniSpi.c',
}
if addon_run:
    files.pop('OS_BLUETOOTH', None)
    files.pop('OS_LAUNCHD_PLIST', None)
    files['ADDON_GPU'] = F + '/gpu-addon-work/k70-fix-d4.gpuaddon'
    files['ADDON_TRUST'] = F + '/gpu-addon-work/k70-fix-d4-owner.trustcache'
    files['ADDON_REPORT'] = F + '/gpu-addon-work/k70-fix-d4-addon.json'
bad = 0
for label, p in files.items():
    f = Path(p)
    if not f.is_file():
        print(f'  MISSING {label}: {p}')
        bad += 1
        continue
    print(f'  OK      {label:18s} {f.stat().st_size:>13,} B  {sha(f)[:16]}')
pinned = {
    'GPU_GMU': (66844, '1a2a419c39046d3141fc5fed5aa7f971de2db40cc7a1d89693c3e26fad64dd98'),
    'GPU_SQE': (76724, '96fee336424b139100fc60b5b45a907360e4b3936d7e1d00406b9bd80ca48473'),
    'GPU_ZAP': (12088, 'e657da0d1ac47025caefef1c52e802e51491613476692975008616aaf9e2b4ec'),
    'GPU_VPU': (2306664, '6f108aec761938fab73de940d3f41280cdfcd7ac5d08a195cae79278f9ba23cc'),
}
for label, (size, digest) in pinned.items():
    f = Path(files[label])
    if not f.is_file():
        continue  # missing already counted above
    if f.stat().st_size != size or sha(f) != digest:
        print(f'  FAIL    {label} expected {size} B {digest}, got {f.stat().st_size} B {sha(f)}')
        bad += 1
if addon_run:
    ad = json.loads(Path(files['ADDON_REPORT']).read_text(encoding='utf-8'))
    g = Path(files['ADDON_GPU'])
    t = Path(files['ADDON_TRUST'])
    def lead8(p):
        with open(p, 'rb') as fh:
            return fh.read(8)
    achecks = {
        'include_vpu is True': ad.get('include_vpu') is True,
        'no_vpu is False': ad.get('no_vpu') is False,
        'gpuaddon magic NGPUADD2': g.is_file() and lead8(g) == b'NGPUADD2',
        'gpuaddon sha256 matches report': g.is_file() and sha(g) == ad.get('gpu_addon_sha256'),
        'owner trust sha256 matches report': t.is_file() and sha(t) == ad.get('owner_trust_sha256'),
    }
    for k, v in achecks.items():
        print(('  OK   ' if v else '  FAIL ') + 'reused addon: ' + k)
        bad += 0 if v else 1
d = json.loads(Path(files['DATA_REPORT']).read_text(encoding='utf-8'))
md = d.get('metadata_final', {})
if (d.get('logical_bytes') != 16106127360 or d.get('encoded_sha256') != sha(files['DATA_SEED'])
        or d.get('metadata_verified') is not True or md.get('status') != 'pass'
        or md.get('baseline_rows') != 178 or md.get('baseline_mismatches') != 0
        or md.get('metadata_mismatches') != 0 or md.get('content_mismatches') != 0
        or md.get('content_checked_files') != md.get('expected_content_files')):
    print('  FAIL Data seed verification/report mismatch', d.get('logical_bytes'), md.get('status'))
    bad += 1
else:
    print('  OK      Data seed: 15 GiB logical, fresh APFS metadata verified, encoded sha matches, uuid', d.get('volume_uuid'))
try:
    r = json.loads(Path('reports/vermeer-board.json').read_text(encoding='utf-8'))
    for label, key, p in (('HW', 'xnu_dtb_sha256', files['HW']),
                          ('FDT', 'firmware_dtb_sha256', files['FDT'])):
        if r.get(key) != sha(p):
            print(f'  DIGEST MISMATCH {label}: report {r.get(key)} != file {sha(p)}')
            bad += 1
    if r.get('dtb_index') != 2 or r.get('dtbo_index') != 53:
        print('  FAIL board indices', r.get('dtb_index'), r.get('dtbo_index'))
        bad += 1
    d2 = json.loads(Path('reports/day-uefi-build.json').read_text(encoding='utf-8'))
    if d2.get('fd_sha256') != sha(files['DAY_FD']):
        print('  DIGEST MISMATCH DAY_FD vs day-uefi-build.json')
        bad += 1
except Exception as exc:
    print('  report check failed:', exc)
    bad += 1
sys.exit(1 if bad else 0)
PY
echo "PREFLIGHT PASSED"
)

echo "################ STEP 11: Build the reference inputs and validate ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/10-reference.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=10-reference utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
mkdir -p logs build/dt build/reference
edk="$PWD/src/uefi-vermeer/Mu_Basecore"
./bin/host python src/UniXNU/unixnu release --no-deps --check \
  -D src/UniXNU-vermeer --os "$REF_OS" \
  --uefi src/uefi-vermeer --edk2 "$edk" \
  --local-module "refer:edk2=$edk" \
  > logs/k70-preflight.log 2>&1
tail -1 logs/k70-preflight.log
tail -1 logs/k70-preflight.log | grep -q '78 patches'
VFR=src/uefi-vermeer/Mu_Basecore/BaseTools/Source/C/VfrCompile
rc=1
for attempt in 1 2 3; do
  echo "===== base-build attempt $attempt ====="
  ./bin/base-build > "$RUNNER_TEMP/base-build.log" 2>&1 && rc=0
  tail -20 "$RUNNER_TEMP/base-build.log"
  [ "$rc" = 0 ] && break
  rm -f "$VFR"/VfrLexer.cpp "$VFR"/VfrLexer.h "$VFR"/VfrParser.dlg \
        "$VFR"/VfrSyntax.cpp "$VFR"/EfiVfrParser.cpp "$VFR"/EfiVfrParser.h \
        "$VFR"/VfrTokens.h "$VFR"/*.o
done
cp "$RUNNER_TEMP/base-build.log" base-build.log 2>/dev/null || true
test "$rc" = 0 || { echo "FAILED: base-build"; exit 1; }
./bin/source-build 2>&1 | tail -20
dtc -I dts -O dtb -i src/UniXNU-sm8550-common/dts \
  -o build/dt/vermeer.dtb src/UniXNU-vermeer/dts/vermeer.dts
./bin/host python - <<'PY'
import sys
from pathlib import Path
from types import SimpleNamespace
ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / 'src/UniXNU/scripts'))
from unixnu import bootimg
uefi = ROOT / 'src/uefi-vermeer'
fd = uefi / 'Build/vermeerPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd'
stock = ROOT / 'src/UniXNU-vermeer/firmware/dtb/vermeer.dtb'
ctx = SimpleNamespace(board={'firmware': {'config': 'vermeer'}},
                      tree=ROOT / 'src/UniXNU/out/vermeer/ipados-27.0.1-24A446/vermeer',
                      work=ROOT / 'build/reference')
bootimg.build(ctx, uefi, fd, stock, ramdisk=None,
              output=ROOT / 'build/reference/vermeer-menu-only.reference.img')
PY
./bin/host python tools/phone_inputs.py 2>&1 | tail -10
./bin/host python tools/target.py 2>&1 | tail -10
./bin/host python tools/validate.py 2>&1 | tail -10
)

echo "################ STEP 12: Build the v57ap native kernel (iphone-config tree) ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/11-iphone-kernel.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=11-iphone-kernel utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
./bin/iphone-build native 2>&1 | tail -20
T="build/iphone-config/out/vermeer/$PHONE/vermeer/tree"
test -d "$T/.cache/xnu-work" || { echo "MISSING $T/.cache/xnu-work"; exit 1; }
test -d "$T/.cache/sources" || { echo "MISSING $T/.cache/sources"; exit 1; }
test -f "$T/build/sheng-source-storage/root-policies.bin" \
  || { echo "MISSING $T/build/sheng-source-storage/root-policies.bin"; exit 1; }
ls -l "build/iphone-config/out/vermeer/$PHONE/vermeer/kernel/"
)

echo "################ STEP 13: Build the CLT LTO reference kernel and its prelink map ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/12-clt-kernel.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=12-clt-kernel utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
./bin/host python tools/reference_trial.py 2>&1 | tail -30
CLT=build/iphone-release-clt/build/xnu/fileset-reference
test -f "$CLT/mach.release.bcm2837.unstripped.noctf" || { echo "MISSING CLT_REF"; exit 1; }
test -f "$CLT/mach.release.bcm2837.unstripped.json" || { echo "MISSING CLT_REF json"; exit 1; }
test -f build/iphone-prelink/clt/kernel.experimental.map.json \
  || { echo "MISSING clt prelink map"; exit 1; }
cat build/iphone-release-clt/toolchain.json
ls -l "$CLT" build/iphone-prelink/clt/
)

echo "################ STEP 14: Stage the diagnostic tree without compiling a kernel ################"
load_ci_env
(
set -euo pipefail
./bin/host python - <<'PY'
import sys
sys.path.insert(0, 'tools')
import diagnostic_kernel as dk
dk.prepare()
print('diagnostic prepare() done')
PY
DST="build/vermeer-v57ap/xnu/out/vermeer/$PHONE/vermeer/tree"
SRC="build/iphone-config/out/vermeer/$PHONE/vermeer/tree"
mkdir -p "$DST/.cache"
# diagnostic_kernel.prepare() does not create xnu-work; full_ios27_build.prepare()
# reads base.STAGE/.cache/xnu-work while generating the K70 USB patch.
if [ ! -e "$DST/.cache/xnu-work" ]; then
  ln -s "$(cd "$SRC/.cache" && pwd)/xnu-work" "$DST/.cache/xnu-work"
fi
test -f "$DST/.cache/xnu-work/bsd/conf/files" \
  || { echo "MISSING $DST/.cache/xnu-work/bsd/conf/files"; exit 1; }
test -f "$DST/.cache/xnu-work/osfmk/console/serial_console.c" \
  || { echo "MISSING $DST/.cache/xnu-work/osfmk/console/serial_console.c"; exit 1; }
test -f "$SRC/build/sheng-source-storage/root-policies.bin" \
  || { echo "MISSING $SRC/build/sheng-source-storage/root-policies.bin"; exit 1; }
ls -l build/vermeer-v57ap/xnu/vermeer
ls -l "$DST/.cache"
)

echo "################ STEP 15: Build the base firmware and the 9 GiB full UEFI firmware ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/14-uefi.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=14-uefi utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
# 1) Base UEFI firmware (6 GiB free-region staging) from pinned src/uefi-vermeer.
./bin/host python tools/vermeer_firmware.py 2>&1 | tail -20
test -f reports/vermeer-firmware.json
# 2) Full UEFI: widen DRAM bank 2 0x980000000 0x0C0000000 -> 0x180000000 so the
#    memory map exposes contiguous [0x8C0000000, 0xB00000000) = 9 GiB.
./bin/host python tools/full_build_uefi.py 2>&1 | tail -40
test -f reports/full-uefi-8gib-build.json
cat reports/full-uefi-8gib-build.json
./bin/host python - <<'PY'
import hashlib, json, sys
from pathlib import Path
d = json.loads(Path('reports/full-uefi-8gib-build.json').read_text(encoding='utf-8'))
fd = Path(d['fd_file'])
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(8 << 20), b''):
            h.update(c)
    return h.hexdigest()
checks = {
    'fd exists and digest matches': fd.is_file() and sha(fd) == d['fd_sha256'],
    'dram_window == [0x8c0000000, 0x240000000]': d.get('dram_window') == ['0x8c0000000', '0x240000000'],
    'owned_memory_target == 0x200000000': d.get('owned_memory_target') == '0x200000000',
    'poc_clean_verified': d.get('poc_clean_verified') is True,
    'oneshot_removed': d.get('oneshot_removed') is True,
    'initrd_supported': d.get('initrd_supported') is True,
}
bad = 0
for k, v in checks.items():
    print(('  OK   ' if v else '  FAIL '), k)
    bad += 0 if v else 1
sys.exit(1 if bad else 0)
PY
)

echo "################ STEP 16: Final gate before the full build ################"
load_ci_env
(
export ADDON_RUN='50966327106'
set -euo pipefail
./bin/host python - <<'PY'
import hashlib, json, os, sys
from pathlib import Path
addon_run = os.environ.get('ADDON_RUN', '')
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(8 << 20), b''):
            h.update(c)
    return h.hexdigest()
bad = 0
clt = Path('build/iphone-release-clt/build/xnu/fileset-reference/mach.release.bcm2837.unstripped.noctf')
meta = json.loads(clt.with_suffix('.json').read_text(encoding='utf-8'))
if meta.get('inputs', {}).get('mode') != 'lto' or meta.get('sha256') != sha(clt):
    print('  FAIL CLT_REF lto provenance/digest'); bad += 1
else:
    print('  OK   CLT_REF lto provenance and digest')
paths = [
    'build/iphone-prelink/clt/kernel.experimental.map.json',
    'build/vermeer-v57ap/xnu/vermeer/board.toml',
    'build/vermeer-v57ap/xnu/vermeer/configs/vermeer_defconfig',
    'build/vermeer-v57ap/xnu/out/vermeer/ios-27.0.1-24A446-v57ap/vermeer/tree/.cache/xnu-work/bsd/conf/files',
    'build/vermeer-v57ap/full-bringup/fw/gpu/a740_zap.mbn',
    'build/vermeer-v57ap/full-bringup/gpu-addon-work/k70-fix-d4.gpuaddon',
    'build/vermeer-v57ap/full-bringup/gpu-addon-work/k70-fix-d4-owner.trustcache',
]
if not addon_run:
    paths += [
        'build/vermeer-v57ap/full-bringup/os-assets/bluetoothd',
        'build/vermeer-v57ap/full-bringup/os-assets/BTAudioHALPlugin.driver',
        'build/vermeer-v57ap/full-bringup/os-assets/launchd.plist',
    ]
for p in paths:
    if not Path(p).exists():
        print('  FAIL missing', p); bad += 1
    else:
        print('  OK  ', p)
sys.exit(1 if bad else 0)
PY
echo "FINAL GATE PASSED"
)

echo "################ STEP 17: Build the full peripheral kernel and prelink it ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/16-full-kernel.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=16-full-kernel utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
df -h / | tail -1
./bin/host python tools/full_ios27_build.py build 2>&1 | tail -80
test -f reports/full-ios27-kernel.json
cat reports/full-ios27-kernel.json
)

echo "################ STEP 18: Pack the final full install and interactive images ################"
load_ci_env
(
set -euo pipefail
mkdir -p logs/stages
exec > >(tee -a logs/stages/17-pack.log) 2>&1
( while sleep 30; do echo "[heartbeat] step=17-pack utc=$(date -u +%FT%TZ)"; done ) &
HB_PID=$!
trap 'kill "$HB_PID" 2>/dev/null || true' EXIT
./bin/host python tools/full_ios27_build.py pack final-install final-interactive 2>&1 | tail -40
P=build/vermeer-v57ap/full-bringup/ios27-build/pack
ls -l "$P"
./bin/host python - <<'PY'
import hashlib, json, sys
from pathlib import Path
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(8 << 20), b''):
            h.update(c)
    return h.hexdigest()
bad = 0
for name, reset_expect in (('full-final-install-build.json', True),
                           ('full-final-interactive-build.json', False)):
    r = json.loads(Path('reports', name).read_text(encoding='utf-8'))
    img = Path(r['file']); fat = Path(r['fat_file']); args = r.get('kernel_args', '')
    checks = {
        'double_pack_identical': r.get('double_pack_identical') is True,
        'args<=950': r.get('kernel_args_bytes', 9999) <= 950,
        'dram_base 0x8c0000000': r.get('adt', {}).get('dram_base') == '0x8c0000000',
        'dram_size 0x240000000': r.get('adt', {}).get('dram_size') == '0x240000000',
        'owned_memory_size 0x200000000': r.get('adt', {}).get('owned_memory_size') == '0x200000000',
        'wireless_adt': r.get('adt', {}).get('wireless_adt') is True,
        'audio_fixups': r.get('adt', {}).get('audio_fixups') is True,
        'gpu_addon member': 'EFI/UniXNU/Payloads/kernel.macho.gpuaddon' in r.get('members', {}),
        'gpu_addon in args': 'gpu-addon=1' in args,
        'fairplayd.H2 disabled': 'disable-jobs=com.apple.cameracaptured,com.apple.fairplayd.H2' in args,
        'unixnu root partition': 'vermeer-root-partition=unixnu' in args,
        'data persist 2': 'data-persist=2' in args,
        'unixnu_only_guard': r.get('unixnu_only_guard') is True,
        'host_verified': r.get('host_verified') is True,
        'allow_flash false': r.get('allow_flash') is False,
        'image sha matches': img.is_file() and sha(img) == r['sha256'],
        'fat sha matches': fat.is_file() and sha(fat) == r['fat_sha256'],
        'sheng-data-reset' + (' present' if reset_expect else ' absent'):
            ('sheng-data-reset=1' in args) is reset_expect,
    }
    if not reset_expect:
        checks['k70_reset_s=0'] = 'k70_reset_s=0' in args
    seed_only = json.loads(Path('build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.json').read_text(encoding='utf-8'))
    if (r.get('data_seed', {}).get('volume_uuid') != seed_only.get('volume_uuid')
            or r.get('data_seed', {}).get('encoded_sha256') != seed_only.get('encoded_sha256')
            or r.get('members', {}).get('EFI/UniXNU/Payloads/scratch-data.img') != seed_only.get('encoded_sha256')):
        print('  FAIL ', name, 'seed UUID/SHA/image member mismatch')
        bad += 1
    for k, v in checks.items():
        print(('  OK   ' if v else '  FAIL '), name, k)
        bad += 0 if v else 1
cfg = Path('build/vermeer-v57ap/full-bringup/ios27-build/vermeer/configs/vermeer_defconfig').read_text(encoding='utf-8')
seed_only = json.loads(Path('build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.json').read_text(encoding='utf-8'))
if f'CONFIG_XNU_OWNER_DATA_VOLUME_UUID="{seed_only["volume_uuid"]}"' not in cfg:
    print('  FAIL kernel config Data UUID differs from fresh seed')
    bad += 1
else:
    print('  OK   kernel config Data UUID equals fresh seed UUID')
sys.exit(1 if bad else 0)
PY
echo "PACK VERIFIED"
)

echo "################ STEP 19: Collect the full images and all build reports ################"
load_ci_env
(
export JOB_STATUS='success'
export OUT_TAG='diag-coda-20261225'
set +e
mkdir -p full-out reports-out logs/stages
P=build/vermeer-v57ap/full-bringup/ios27-build/pack
RUN_IMG_INSTALL="k70-ios27-${OUT_TAG}-install.img"
RUN_IMG_INTERACTIVE="k70-ios27-${OUT_TAG}-interactive.img"
RUN_FAT_INSTALL="k70-ios27-${OUT_TAG}-install.fat"
RUN_FAT_INTERACTIVE="k70-ios27-${OUT_TAG}-interactive.fat"
for pair in \
  "$P/vermeer-full-ios27-install.img:$RUN_IMG_INSTALL" \
  "$P/vermeer-full-ios27-interactive.img:$RUN_IMG_INTERACTIVE" \
  "$P/full-ios27-install.fat:$RUN_FAT_INSTALL" \
  "$P/full-ios27-interactive.fat:$RUN_FAT_INTERACTIVE"; do
  src="${pair%%:*}"; dst="${pair##*:}"
  if [ -f "$src" ]; then cp "$src" "full-out/$dst"; echo "collected $src -> full-out/$dst"
  else echo "MISSING $src"; fi
done
for f in reports/full-final-install-build.json reports/full-final-interactive-build.json \
         reports/full-ios27-kernel.json reports/full-uefi-8gib-build.json \
         reports/iphone-prelink-full-ios27.json reports/vermeer-firmware.json \
         build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.json \
         build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.metadata.final.json \
         build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.metadata.final.tsv \
         build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.metadata.final.diff.tsv \
         build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.metadata.json \
         build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.metadata.tsv \
         build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.metadata.diff.tsv \
         build/vermeer-v57ap/full-bringup/ios27-build/vermeer/configs/vermeer_defconfig \
         build/vermeer-v57ap/full-bringup/ios27-build/vermeer/patches/xnu/k70-full-usb-debug.patch \
         ports/vermeer-v57ap-full/k70_crash_diag.inc \
         build/vermeer-v57ap/full-bringup/gpu-addon-work/k70-fix-d4-addon.json \
         build/vermeer-v57ap/full-bringup/gpu-addon-work/k70-fix-d4.gpuaddon \
         build/vermeer-v57ap/full-bringup/gpu-addon-work/k70-fix-d4-owner.trustcache; do
  if [ -f "$f" ]; then cp "$f" "reports-out/$(basename "$f")"; echo "collected $f"
  else echo "MISSING $f"; fi
done
mkdir -p reports-out/stage-logs
cp -a logs/stages/. reports-out/stage-logs/ 2>/dev/null || true
cp -a logs reports-out/raw-logs 2>/dev/null || true
{
  echo "# full_ios27_build integrated diagnostic assembly"
  echo
  echo "run: coda-20261225 attempt 1"
  echo "job_status: $JOB_STATUS"
  echo "ref: main  stop_after: pack"
  echo "board_run: 50966327106  addon_run: 50966327106"
  echo "seed: generated fresh in this run (old seed_run input removed)"
  echo "date: $(date -u +%FT%TZ)"
  echo
  echo "## files"
  echo '```'
  ls -l full-out/ 2>/dev/null
  echo '```'
  echo
  echo "## digests"
  echo '```'
  shasum -a 256 full-out/* 2>/dev/null
  echo '```'
  echo
  echo "## disk"
  echo '```'
  df -h / | tail -1
  echo '```'
} > full-out/REPORT.md
cp full-out/REPORT.md reports-out/DELIVERY-REPORT.md 2>/dev/null || true
cat reports-out/DELIVERY-REPORT.md
{
  echo "# k70-ios27 integrated build status"
  echo
  echo "run_id=coda-20261225"
  echo "run_attempt=1"
  echo "job_status=$JOB_STATUS"
  echo "ref=main"
  echo "board_run=50966327106"
  echo "addon_run=50966327106"
  echo "seed_generated_fresh=true"
  echo "full_image_sha256=$(shasum -a 256 full-out/${RUN_IMG_INSTALL} 2>/dev/null | cut -d' ' -f1)"
  echo "full_interactive_sha256=$(shasum -a 256 full-out/${RUN_IMG_INTERACTIVE} 2>/dev/null | cut -d' ' -f1)"
  echo "reports_uploaded=true"
  echo "images_uploaded=$([ "$JOB_STATUS" = success ] && echo true || echo false)"
} > reports-out/BUILD-STATUS.txt
cat reports-out/BUILD-STATUS.txt
)

echo "################ CI REPLAY DONE ################"
echo "--- collected outputs ---"
ls -l full-out reports-out 2>/dev/null || true
