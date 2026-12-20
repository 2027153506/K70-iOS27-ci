#!/bin/bash
set -euo pipefail
umask 077
P=ports/vermeer-v57ap-full
F=build/vermeer-v57ap/full-bringup
[[ "$1" =~ ^r2-[a-z0-9-]+$ ]]
A="$F/gpu-addon-work/$1"
mkdir -p "$A"
W="$A/wifi"
test ! -f "$A/k70-$1.gpuaddon"
if [[ ! -d "$W" ]]; then cp -cR "$F/m4-userspace/wifi" "$W"; fi
client=(-DK70_R2_OBSERVER=1)
if [[ "${K70_R2_EARLY:-0}" == 1 ]]; then
    [[ "${K70_R2_CLIENT:-0}" == 1 ]]
    client+=(-DK70_R2_EARLY=1)
fi
if [[ "${K70_R2_READY:-0}" == 1 ]]; then
    [[ "${K70_R2_CLIENT:-0}" == 1 && "${K70_R2_EARLY:-0}" == 1 ]]
    client+=(-DK70_R2_READY=1)
fi
if [[ "${K70_R2_PULL:-0}" == 1 ]]; then
    [[ "${K70_R2_READY:-0}" == 1 ]]
    client+=(-DK70_R2_PULL=1)
fi
if [[ "${K70_R2_FLOW:-0}" == 1 ]]; then
    [[ "${K70_R2_PULL:-0}" == 1 ]]
    client+=(-DK70_R2_FLOW=1)
fi
if [[ "${K70_R2_MATCH:-0}" == 1 ]]; then
    [[ "${K70_R2_FLOW:-0}" == 1 ]]
    client+=(-DK70_R2_MATCH=1)
fi
if [[ "${K70_R2_PHYSICAL:-0}" == 1 ]]; then
    [[ "${K70_R2_MATCH:-0}" == 1 ]]
    client+=(-DK70_R2_PHYSICAL=1)
fi
if [[ "${K70_R2_SINK:-0}" == 1 ]]; then
    [[ "${K70_R2_MATCH:-0}" == 1 && "${K70_R2_PHYSICAL:-0}" == 0 ]]
    client+=(-DK70_R2_SINK=1)
fi
if [[ "${K70_R2_QUEUE_POS:-0}" == 1 ]]; then
    [[ "${K70_R2_SINK:-0}" == 1 ]]
    client+=(-DK70_R2_QUEUE_POS=1)
fi
if [[ "${K70_R2_LINK:-0}" == 1 ]]; then
    client+=(-DK70_R2_LINK=1)
fi
if [[ "${K70_R2_SERVICES:-0}" == 1 ]]; then
    client+=(-DK70_R2_SERVICES=1)
fi
if [[ "${K70_R2_CLIENT:-0}" == 1 ]]; then
    plutil -lint "$P/tools/K70MotionClient.plist"
    client+=(-DK70_R2_CLIENT=1 -framework CoreMotion "-Wl,-sectcreate,__TEXT,__info_plist,$P/tools/K70MotionClient.plist")
fi
xcrun clang "${client[@]}" -target arm64e-apple-ios27.0 -isysroot "$(xcrun --sdk iphoneos --show-sdk-path)" -O2 -g0 -fobjc-arc -framework Foundation -framework Network -framework IOKit "$P/tools/k70-logdump.m" -o "$W/bin/fuxi-logdump"
codesign --force --sign - --pagesize 4096 --identifier org.unixnu.fuxi.logdump --entitlements "$W/logdump-entitlements.plist" "$W/bin/fuxi-logdump"
codesign --verify --strict "$W/bin/fuxi-logdump"
python -B "$P/scripts/build_k70_gpu_addon.py" --tag "$1" --wifi-dir "$W" --bt-dir "$F/m4-userspace/bt" --audio-dir "$F/m5-userspace/audio" --bt-audio-plugin "$F/os-assets/BTAudioHALPlugin.driver" --launchd-plist "$F/os-assets/launchd.plist"
