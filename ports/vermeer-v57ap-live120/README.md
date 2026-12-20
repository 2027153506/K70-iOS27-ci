# `vermeer-v57ap-live120` — 最新 120 Hz 统一实机栈源码（`live120cam13`–`live120cam15`）

本目录整理自 2026 年 12 月 17 日至 12 月 20 日的 `live120` 迭代代码，对应截至 **2026-12-20 `live120cam15`** 的最新成果，并与本机私有配置完成脱敏解耦。

## 目录内容

- **实时相机解马赛克与客户端（V2–V6）**
  - `K70CameraDemosaicV6.h` / `K70CameraClientV6.h`（最新）：4 核大核 work-stealing NEON、2×2 quad-Bayer 快速预览（`<1.5×`）、全分辨率双线性（`≥1.5×` 与静态照片）、LDC 畸变校正（`k1=-0.18, k2=0.02`）、微秒级分阶段耗时统计。
  - `K70CameraDemosaicV2.h`–`V5.h`、`K70CameraClientV2.h`–`V5.h`、`test_demosaic_v2.c`：各版本演进与主机测试。
- **GPU / Metal 修复**
  - `build_adreno_plugin_cam14.py`：修补 `NativeAdrenoMetal`（`NBTexture::countUse` 与 `NBCommandBuffer` 多平面 `IOSurfaceUseCount` 追踪/释放），解决 QuartzCore `CAImageQueue` 缓存导致相机预览 10 帧 `-6689` 冻结的问题。
- **统一 Addon 构建链（ISP HAL / iCloud & App Store / AppSync）**
  - `build_live120cam15_addon.py`（最新）：`ISP.mediacapture` v13（DemosaicV6、`BWMemoryPool` MB 单位 48 MiB 限制、快门 `Resolving(128)` 修复、`BWPhotonicEngineNode` 单帧直通、8-bit SDR 录像与单声道音频钳制）。
  - `build_live120cam14_addon.py`、`build_live120cam13_addon.py`、`build_live120cam11_addon.py`、`build_live120cam{1,3,4,5,6,7,8,9}_addon.py`：演进与共用构建模块。
  - `build_live120cam10_addon.py`：arm64e `fuxi-anisetted` v5（`127.0.0.1:6969` Absinthe + `127.0.0.1:8099` FairPlay Mescal SAP 代理）与 `libFuxiAppleID.dylib` v5。
  - `build_live120cam12_addon.py`：iOS 27.0.1 (`24A446`) `UniXNUAppSync` 与 owner trustcache 打包。
- **内核与镜像打包 / 引导脚本**
  - `build_live120cam13.py`：完整预链接内核构建（动态 `APPS_SMMU` + 重进安全相机 worker + 原生 USB 40-hex UDID + AppSync + AppleID 守护进程注入）。
  - `build_live120cam14.py`、`build_live120cam15.py`：复用已验证的 `live120cam13` 预链接内核快速打包最新 Addon。
  - `boot_live120cam13.py`、`boot_live120cam14.py`、`boot_live120cam15.py`、`temporary.py`、`controlled.py`、`follow_safe.py`、`iris_window.py`：Fastboot 临时内存引导与分区基线校验脚本（0 分区写入）。
- **macOS 原生签名中继**
  - `k70_absinthe_relay.m`（v1：Absinthe NAC）
  - `k70_absinthe_relay_v2.m`（v2：Absinthe NAC + `AMSMescalSession` FairPlay SAP）
- **内核补丁与 CoreMotion 叠加文件**
  - `patches/r2-d6-20261220-0010-live120cam13-k3-*.patch`：`live120cam13` 产生的 6 份完整内核与驱动 diff 补丁（`live120cam14`/`cam15` 复用同一内核）。
  - `coremotion-overlay/`：`build_live120cam13.py` 在 `ports/vermeer-v57ap-full/package/` 之上叠加的 8 份 CoreMotion / SSC 传感器驱动更新文件。

## 环境变量说明（脱敏配置）

本目录代码已移除原开发机的局域网 IP 与固定设备 UDID，实际构建前请按需设置：

```sh
# 40 位十六进制 USB UniqueDeviceID（用于 macOS usbmuxd 配对）
export K70_USB_UDID="<40-hex-udid>"

# 运行 k70_absinthe_relay_v2 的宿主机 Mac 局域网地址
export K70_ABSINTHE_RELAY="<YOUR_MAC_LAN_IP>:16969"
```

编译 macOS 中继参考命令（需在 macOS 宿主机运行）：

```sh
clang -fobjc-arc -framework Foundation -F/System/Library/PrivateFrameworks \
  -o k70-absinthe-relay-v2 ports/vermeer-v57ap-live120/k70_absinthe_relay_v2.m
```
