# Redmi K70 原生 iOS 27 移植（`vermeer` / SM8550）

> **最新进度：2026 年 12 月 20 日 · `live120cam15`**  
> 目标设备：国行 Redmi K70 标准版（`vermeer` / `23113RKC6C` / Snapdragon 8 Gen 2 SM8550）  
> 目标系统：原生 iOS 27.0.1（`24A446` / `iPhone18,3` / `v57ap`）

本项目记录并保存将原生 **iOS 27.0.1** 移植到 **Redmi K70** 的板级驱动、内核补丁、摄像头实时 ISP HAL、Adreno 740 Metal 适配、USB/AppSync/iCloud 运行时补丁与安全临时引导工具链。

**安全与架构边界**：全流程坚持 **Fastboot 临时内存引导（`fastboot boot`）**，保留原厂 Android HyperOS B 槽与 `14/14` 受保护启动分区，不刷写 Android 分区、不切槽、不清空用户数据。系统镜像、原厂固件、私有备份、设备串号与原始调试日志均不纳入本仓库。

## 实机演示

<p align="center">
  <img src="assets/k70-ios27-demo.gif" width="300" alt="Redmi K70 原生 iOS 27.0.1 实机演示" />
</p>

<p align="center">
  国行 Redmi K70 运行原生 iOS 27.0.1（关于本机 / 返回桌面手势 / 机身背面展示） · <a href="assets/k70-ios27-demo.mp4">原视频（MP4）</a> · <a href="assets/k70-ios27-demo.gif">动图（GIF）</a>
</p>

---

## 最新进展一览（截至 2026-12-20）

详见完整里程碑记录：[docs/PROGRESS.md](docs/PROGRESS.md)、**完整使用与构建教程：[docs/USAGE.md](docs/USAGE.md)** 以及 `live120` 迭代说明：[ports/vermeer-v57ap-live120/README.md](ports/vermeer-v57ap-live120/README.md)。

| 子系统 | 当前状态 | 已核实进展 | 仍待完成 / 已知限制 |
|---|---|---|---|
| **引导与存储** | ✅ 已打通 | Fastboot 临时内存引导进入完整 iOS 27.0.1 SpringBoard 桌面；原生 UFS 根分区（`unixnu`）+ 持久 APFS Data（`data-persist=2`）；原厂 Android B 槽与 `14/14` 启动分区保持完整 | 仅支持临时内存引导，尚未做双系统固化/OTA 保留验证 |
| **显示与触控** | ✅ 基本可用 | N11 面板支持 `60 Hz` / `120 Hz`（`vsync=120`）DPU 扫描输出；Goodix 9916R 触控可用；物理按键/锁屏唤醒可用 | 桌面动画流畅度与 60/120 Hz 真人长时交互仍需继续优化 |
| **GPU / Metal** | ✅ 核心修复 | Adreno 740（`NativeAdrenoMetal` + Turnip Vulkan）运行桌面与渲染；`cam14` 修复 `CAImageQueue` 双平面 IOSurface `useCount` 泄漏导致的 10 帧 `-6689` 卡死 | 部分 Apple 专有 GPU 着色器/推理路径仍需软回退或屏蔽 |
| **摄像头（硬件四摄）** | ✅ 4/4 RAW10 | 隔离 iOS 实机 **4 颗传感器全部取得连续真实 RAW10**：超广角 IMX355（`30.0044 fps` 60/60 CRC）、前摄 OV16A1Q（`29.933 fps` 60/60 CRC）、微距 GC02M1（`30.2217 fps` 30/30 CRC）、主摄 OVX8000 三通道 C-PHY（`30.0000 fps` 60/60 CRC 零抖动） | 微距 `0x3e` 帧边界停流收尾待微调；多摄系统级实时切换待接入 |
| **系统相机实时预览** | 🔄 `live120cam15` 待上机 | 动态 `APPS_SMMU` 分配与重进安全 worker（`live120cam13`）；`cameracaptured` 三重崩溃/560 MB OOM 修复；`cam14` 已上机验证；**`live120cam15`（`ISP.mediacapture` v13 + `K70CameraDemosaicV6.h`）** 完成离线打包与校验，新增 4 核 work-stealing NEON + 2×2 quad-Bayer 快速预览 + LDC 畸变校正 + `BWMemoryPool` MB 单位 48 MiB 限制 + 快门 `Resolving(128)`/`BWPhotonicEngineNode` 直通 + 8-bit SDR 录像与单声道音频钳制 | `live120cam15` 刚完成离线构建，待实机引导验证快门拍照落相册、录像模式及切回拍照 |
| **原生 USB 配对** | ✅ 已打通 | 解除 `lockdownd` 因 `fairplayd.H2` 导致的阻塞，并在 `QcomDwc3Nub`/`QcomDwc3Xdci` 上报合法 40 位十六进制 `UniqueDeviceID`；跨重启保持信任，`idevicepair` / macOS 访达 / `idevicesyslog` / `idevicecrashreport` 全部正常 | 需通过环境变量 `K70_USB_UDID` 注入各自设备的 40 位十六进制 UDID |
| **AppSync / 侧载** | ✅ 已集成 | 集成完整 V57AP `24A446` `UniXNUAppSync`（`UniXNUAppSync.dylib`、`libunixnu-ldid.dylib`、`installd`/`SpringBoard`/`MobileInstallationHelperService` + owner trustcache） | 完整 IPA 安装、升级、卸载与真机应用兼容性回归持续进行中 |
| **iCloud / App Store** | 🔄 中继打通 | 适配 `libFuxiAppleID.dylib` v5 + Redwood `fuxi-anisetted` v5（本机 `127.0.0.1:6969` Absinthe 与 `127.0.0.1:8099` FairPlay Mescal SAP 代理）+ macOS 原生中继 `k70_absinthe_relay_v2.m`；覆盖 `appleaccountd`、`storekitd`、`amsengagementd`、`appstorecomponentsd` 等守护进程 | 依赖局域网 Mac 中继；完整 App Store 登录与下载闭环持续实测中 |
| **网络与音频** | ✅ 基本可用 | Wi-Fi（`wifi=5`）可连网访问网页；蓝牙音频（`bluetooth=1`）与扬声器外放（`audio=21`）已实测出声；震动与音量键有效 | 解锁首连 DNS/覆盖区回连与外放长时稳定性继续完善 |
| **传感器（CoreMotion）** | 🔄 部分打通 | 专用 FastRPC / SSC 驱动打通；CoreMotion 加速度计与陀螺仪已连续实机读出并修正 Apple 坐标符号；`TCS3720` 环境光 RGBC 20 Hz 连续输出 | 磁力计 `QMC630x`（`id=1025`）与系统自动旋转/亮度联动待完成 |
| **指纹 / 快充 / 基带** | ⚠️ 受限 / 待测 | Goodix 指纹固件 10/10 摘要通过；PMIC 充电观测与诊断框架就绪 | 原生 Touch ID 因无 Apple SEP 受阻；快充待低电量原装头线实测；基带为可选项 |

---

## 仓库目录结构

```text
.
├── assets/                       # 实机演示视频（MP4）与动图（GIF）
├── bin/                          # 宿主机入口、构建包装、USB 只读检测与离线校验脚本
├── docs/                         # 移植可行性文档、M6 硬件指南、使用教程与最新进度报告
│   ├── USAGE.md                  # 环境搭建、上游拉取、构建打包、临时引导、中继与退回教程
│   └── PROGRESS.md               # 截至 2026-12-20 (live120cam15) 的详细里程碑日志
├── ports/
│   ├── vermeer-v57ap/            # 早期 K70 国行板级 DTS、内存布局、APFS/卷只读校验
│   ├── vermeer-v57ap-input/      # Goodix 9916R 触控与 SPI 寄存器模型适配
│   ├── vermeer-v57ap-night/      # 早期夜间 UFS/USB/XNU Bringup 探索
│   ├── vermeer-v57ap-day/        # 首个桌面点亮与持久化 APFS Data 引导实验
│   ├── vermeer-v57ap-full/       # 全外设板级驱动（Wi-Fi/BT/Audio/Camera/Sensors/GPU/USB）
│   └── vermeer-v57ap-live120/    # 最新 12 月 17–20 日 live120cam13/14/15 源码、DemosaicV6、
│                                 # NativeAdrenoMetal 修复、AppSync、iCloud/SAP 中继与内核补丁
├── tests/                        # 主机端单元测试与回归验证脚本
└── tools/                        # 构建编排、预链接校验、直接 USB/ADB 通道与打包工具
```

> 以下本地目录由 `.gitignore` 严格排除，**不会上传至 GitHub**：  
> `private/`（本机原厂分区备份与设备串号）、`cache/`（Xiaomi OTA / Apple IPSW）、`build/`（预链接内核与打包镜像）、`logs/`、`reports/`（原始实机日志与崩溃转储）、`src/`（上游仓库克隆）、`tools/env/`（本地 Python 虚拟环境）。

---

## 最新核心代码亮点（`ports/vermeer-v57ap-live120/`）

1. **实时摄像头管线（`ISP.mediacapture` v13 + `K70CameraDemosaicV6.h`）**
   - `K70CameraDemosaicV6.h` / `K70CameraClientV6.h`：4 核大核动态 work-stealing 32 行条带 NEON 解马赛克；`<1.5×` 预览自动走 2×2 quad-Bayer 快速模式 + 无分支 LDC 畸变校正（`k1=-0.18, k2=0.02`），`≥1.5×` 数码变焦与拍照自动切换 3280×2464 全分辨率 NEON 双线性输出（严格真帧，零伪造画面）。
   - `build_live120cam15_addon.py`：修复 `CMCapture` `BWMemoryPool` MB 单位截断缺陷（48 MiB 上限）；修复快门卡在 `BWStillImageCoordinatorNode Resolving (128)` 并实现 `BWPhotonicEngineNode` 单帧 YUV 直通；剥离 `HLG_BT2020` 强制 8-bit SDR 录像并钳制单声道麦克风输入以消除 `BWAudioSplitNode` `-666`/`-11800`。
2. **Adreno 740 Metal 平面 IOSurface 生命周期修复（`build_adreno_plugin_cam14.py`）**
   - 针对 `backboardd` QuartzCore 缓存双平面 `CAImageQueue` `MTLTexture` 导致 `IOSurfaceUseCount` 永久占用、10 帧后触发 `-6689`（`kCVReturnWouldExceedAllocationThreshold`）冻结的问题，改为按 `NBCommandBuffer` 执行周期追踪与释放多平面 IOSurface 引用计数，同时保留单平面窗口行为不变。
3. **动态 APPS_SMMU 与重进安全相机内核（`build_live120cam13.py` & `patches/`）**
   - 用 `sm8550_apps_smmu_pick()` 与 96 项 `apps-smmu@15000000` GIC SPI 表替换硬编码 Context Bank；保留全套映射/TLB/回收安全不变量；支持多次退出重开相机。
4. **原生 USB + UniXNUAppSync + iCloud / App Store 中继**
   - `build_live120cam10_addon.py` & `k70_absinthe_relay_v2.m`：macOS 原生 `AAAbsintheSigner` + `AMSMescalSession` 中继，配合端侧 `fuxi-anisetted` v5（`127.0.0.1:6969` / `127.0.0.1:8099`）与 `libFuxiAppleID.dylib` v5。
   - `build_live120cam12_addon.py`：V57AP `24A446` `UniXNUAppSync` 与完整 owner trustcache 生成。

---

## 使用教程（快速上手）

完整操作步骤、上游拉取脚本、构建流水线、中继配置与常见问题排查请查看：**[📖 完整使用与构建教程（docs/USAGE.md）](docs/USAGE.md)**。

### 核心流程速览

1. **宿主机准备**（Apple Silicon Mac · Xcode 26.3 / iPhoneOS SDK 26.2 / Python 3.11+）：
   ```sh
   brew install llvm@22 lld@22 android-platform-tools libimobiledevice libusb python@3.11
   python3.11 -m venv tools/env
   ./bin/host python -m pip install -r tools/usb-requirements.txt
   ./bin/host python -m pip install PyYAML cryptography edk2-pytool-extensions edk2-pytool-library pefile GitPython rich
   ```
2. **拉取固定提交的上游源码**：按 [docs/USAGE.md §3](docs/USAGE.md#3-拉取固定提交的上游源码src) 将下表 10 个上游仓库检出至 `src/`。
3. **准备固件与只读设备核对**：通过 `tools/stock_inputs.py`、`tools/phone_inputs.py`、`tools/full_build_uefi.py`、`tools/day_make_data_seed.py` 准备本机 HyperOS OTA、iOS 27.0.1（`24A446`）组件、UEFI 与 30 GiB 持久 APFS Data 种子；连线检查手机身份（只读、不重启）：
   ```sh
   ./bin/k70-adb --usb-only shell getprop ro.product.device
   ./bin/check-phone --usb-only
   ```
4. **配置环境变量并构建最新 `live120cam15` 镜像**（`ports/vermeer-v57ap-live120/`）：
   ```sh
   export K70_USB_UDID="<你的40位十六进制UDID>"
   export K70_ABSINTHE_RELAY="<你的Mac局域网IP>:16969"
   # 完整四步构建命令（live120cam13 内核 -> cam14 NativeAdrenoMetal -> cam15 Addon -> 打包镜像）见 docs/USAGE.md §5
   ```
5. **临时内存引导进入 iOS 27（严禁 `fastboot flash`）**：
   ```sh
   fastboot boot <打包产出的 live120cam15.img>
   ```
6. **原生 USB 配对、实时日志与 iCloud / App Store 签名中继**：
   ```sh
   # USB 配对与实时日志（k6usb=2）
   idevicepair pair && idevicepair validate
   idevicesyslog | grep -E "cameracaptured|k70-cam|native-metal|fuxi-appleid|appsync"

   # 如需登录 iCloud / 加载 App Store，在同局域网 Mac 编译并运行签名中继
   clang -fobjc-arc -framework Foundation -F/System/Library/PrivateFrameworks \
     -o k70-absinthe-relay-v2 ports/vermeer-v57ap-live120/k70_absinthe_relay_v2.m
   ./k70-absinthe-relay-v2 &
   curl -sS http://<你的Mac局域网IP>:16969/healthz
   ```
7. **安全退回原厂 Android（HyperOS B 槽）**：
   ```sh
   idevicediagnostics restart   # 或在手机端直接正常关机/重启，自动回到原厂 HyperOS
   ```
8. **宿主机单元测试**：
   ```sh
   ./bin/host python -m unittest tests/test_bridge.py
   ```

---

## 上游依赖与致谢

本工程基于并参考了以下开源上游（本地 `src/` 对应精确提交）：

| 上游仓库 | 固定提交（Commit SHA） |
|---|---|
| [UniXNU/UniXNU](https://github.com/UniXNU/UniXNU) | `95ad78129203442c3c14c02336303adbddf8d0a3` |
| [Mrioosts/UniXNU](https://github.com/Mrioosts/UniXNU)（`ios-27.0.1-24A446-v57ap`） | `70fdf142c8a435ce7bd01a0d67b6a33bc8cb7276` |
| [Mrioosts/UniXNU-fuxi](https://github.com/Mrioosts/UniXNU-fuxi) | `fb51eeeb4ab31a9861b2fe5ee432de9ffa4c785b` |
| [UniXNU/UniXNU-sm8550-common](https://github.com/UniXNU/UniXNU-sm8550-common) | `a9f45dc60c035084b95463781538380f4c3606c9` |
| [qusno1/UniXNU-vermeer](https://github.com/qusno1/UniXNU-vermeer) | `54e34f6fd3b12170ff8001e179c6b05048b6d0d9` |
| [qusno1/uefi-vermeer](https://github.com/qusno1/uefi-vermeer) | `1942071ab62043de5801b6515f94d9e1f22c52dc` |
| [yalei16/UniXNU-vermeer](https://github.com/yalei16/UniXNU-vermeer) | `c485fd40a7a14fdce38b803fb165e7a1cdaf8477` |
| [xyyyds0106/ios-vermeer-lab](https://github.com/xyyyds0106/ios-vermeer-lab) | `d1dcb06ff1d8fa57acc54051ae87d31c97e771db` |
| [Air-Alex/kernel_xiaomi_sm8550-modules](https://github.com/Air-Alex/kernel_xiaomi_sm8550-modules) | `d92dbc093c08af885d8a808a170a715c1c024312` |
| [LineageOS/android_kernel_xiaomi_sm8550-modules](https://github.com/LineageOS/android_kernel_xiaomi_sm8550-modules) | `92a9fde479d3262da080cfd28bab0775b0da500a` |

---

## 免责声明

本项目仅供学习、研究与个人硬件移植实验使用。仓库内不包含任何 Apple 或 Xiaomi 闭源固件、系统镜像或私有密钥；复现者需自行持有合规获取的原厂固件与测试设备，并务必做好全量启动分区与数据备份。
