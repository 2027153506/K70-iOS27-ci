#!/bin/bash
set -euo pipefail
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1
WORK="${CM_BUILD_DIR:-$PWD}/k70-author"
mkdir -p "$WORK"
cd "$WORK"
echo "=== AUTHOR FULL BASELINE BUILD $(date -u +%FT%TZ) ==="
echo "Xcode:"; xcodebuild -version; xcrun --sdk iphoneos --show-sdk-version
echo "Disk:"; df -h /
echo "=== Homebrew deps ==="
for pkg in llvm@22 lld@22 libusb python@3.11; do
  brew list --versions "$pkg" >/dev/null 2>&1 || brew install "$pkg"
done
echo "=== Clone author repo ==="
rm -rf K70-iOS27
git clone --depth 1 https://github.com/stakeswky/K70-iOS27.git K70-iOS27
cd K70-iOS27
git log -1 --oneline
mkdir -p src
clone_pin() {
  local dir="$1" url="$2" sha="$3"
  if [ ! -d "src/$dir/.git" ]; then git clone "$url" "src/$dir"; fi
  git -C "src/$dir" fetch --depth 1 origin "$sha" || git -C "src/$dir" fetch origin
  git -C "src/$dir" checkout "$sha"
}
clone_pin UniXNU https://github.com/UniXNU/UniXNU.git 95ad78129203442c3c14c02336303adbddf8d0a3
clone_pin UniXNU-ios https://github.com/Mrioosts/UniXNU.git 70fdf142c8a435ce7bd01a0d67b6a33bc8cb7276
clone_pin UniXNU-fuxi https://github.com/Mrioosts/UniXNU-fuxi.git fb51eeeb4ab31a9861b2fe5ee432de9ffa4c785b
clone_pin UniXNU-sm8550-common https://github.com/UniXNU/UniXNU-sm8550-common.git a9f45dc60c035084b95463781538380f4c3606c9
clone_pin UniXNU-vermeer https://github.com/qusno1/UniXNU-vermeer.git 54e34f6fd3b12170ff8001e179c6b05048b6d0d9
clone_pin uefi-vermeer https://github.com/qusno1/uefi-vermeer.git 1942071ab62043de5801b6515f94d9e1f22c52dc
clone_pin vermeer-macos-reference https://github.com/yalei16/UniXNU-vermeer.git c485fd40a7a14fdce38b803fb165e7a1cdaf8477
clone_pin ios-vermeer-lab https://github.com/xyyyds0106/ios-vermeer-lab.git d1dcb06ff1d8fa57acc54051ae87d31c97e771db
clone_pin goodix-vermeer https://github.com/Air-Alex/kernel_xiaomi_sm8550-modules.git d92dbc093c08af885d8a808a170a715c1c024312
clone_pin lineage-vermeer-modules https://github.com/LineageOS/android_kernel_xiaomi_sm8550-modules.git 92a9fde479d3262da080cfd28bab0775b0da500a
git -C src/uefi-vermeer submodule update --init --recursive --depth 1 || true
echo "=== Python env and deps ==="
python3.11 -m venv tools/env
./bin/host python -m pip install --upgrade pip
./bin/host python -m pip install -r tools/usb-requirements.txt
./bin/host python -m pip install PyYAML cryptography edk2-pytool-extensions edk2-pytool-library pefile GitPython rich
echo "=== Restore board/CI inputs ==="
curl -fsSL -o /tmp/author-inputs.tar.gz "https://github.com/2027153506/K70-iOS27-ci/releases/download/author-build-inputs/author-inputs.tar.gz"
tar -xzf /tmp/author-inputs.tar.gz -C .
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
echo "=== Inputs ==="
./bin/host python tools/phone_inputs.py
echo "=== UEFI ==="
./bin/host python tools/full_build_uefi.py
echo "=== Data seed ==="
./bin/host python tools/day_make_data_seed.py --gib 30
echo "=== Full peripheral kernel build ==="
./bin/host python tools/full_ios27_build.py build
echo "=== AUTHOR FULL BASELINE BUILD DONE $(date -u +%FT%TZ) ==="