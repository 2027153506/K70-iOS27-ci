# Redmi K70 原生 iOS 27 移植进度日志

> 更新时间：2026-12-20（北京时间）  
> 目标设备：国行 Redmi K70 标准版（`vermeer` / `23113RKC6C` / Qualcomm SM8550）  
> 目标系统：iOS 27.0.1（Build `24A446` / `iPhone18,3` / `v57ap`）

---

## 一、阶段里程碑总览（2026-12-14 至 2026-12-20）

| 日期 | 阶段 | 核心成果 |
|---|---|---|
| **12-14** | 早期 UEFI 与卷迁移 | 实机点亮国行 K70 UniXNU / UEFI 菜单；逐块核对 4,028,928 个 APFS 系统卷块（15.49 GiB OS + SystemOS）；建立原厂 14 个受保护分区与 GPT 完整性校验基线 |
| **12-15** | XNU 启动、桌面点亮与全外设架构 | 打通 XNU 真机启动与原生 UFS 根分区（`unixnu`）+ 持久 APFS Data；完成 N11 显示、Goodix 9916R 触控、Wi-Fi、蓝牙、音频、传感器、GPU 电源、电池/热管理等 `ports/vermeer-v57ap-full/` 板级驱动 |
| **12-16** | 第二轮联合修复与实机验收 | 实机验证音量/震动/锁屏唤醒、Wi-Fi 联网、蓝牙播放、扬声器外放、照片应用截图浏览；定位 `lockdownd` 阻塞与相机/传感器/图形路径关键问题 |
| **12-17（下午）** | 四摄 RAW10 全部打通 + CoreMotion 实测 | 隔离 iOS 实机实现 **4/4 摄像头连续真实 RAW10**；CoreMotion 加速度计与陀螺仪首次实机读出并修正 Apple `CMAcceleration` 符号；`TCS3720` 环境光 20 Hz 连续输出；禁用 `fairplayd.H2` 解除 `lockdownd` 阻塞；实测 `60 Hz` 面板模式切换 |
| **12-17（夜）– 12-18** | `live120` → `live120cam6` 统一 120 Hz 实机栈 | 合并 120 Hz + 持久 APFS Data + 原生 Apple USB 40 位十六进制 UDID 配对（跨重启免重复信任）+ 实机相机守护进程三重崩溃/560 MB Jetsam OOM 修复（`cameracaptured` 内存压至 ~21–34 MB，0 崩溃）+ macOS 原生 `AAAbsintheSigner` 中继 |
| **12-19** | `live120cam7` → `live120cam12` 相机、App Store 与 AppSync | 修复 `BWGraph -666`（恢复原生 `scheme=5`）；实现动态 `APPS_SMMU` 分配与 `96` 项 GIC SPI 表；修复 `ValidBufferRect`/`TotalSensorCropRect` 像素坐标；升级 `k70_absinthe_relay_v2.m` + `fuxi-anisetted` v5（`127.0.0.1:8099` FairPlay Mescal SAP 代理）；集成完整 V57AP `UniXNUAppSync` |
| **12-20（凌晨–上午）** | `live120cam13` → `live120cam15` | **`live120cam13`**（已上机）：全分辨率 4 核 `DemosaicV4` + 重进安全相机 worker + 良性 RX IRQ 修复。<br>**`live120cam14`**（09:39 已上机）：修补 `NativeAdrenoMetal` 按 `NBCommandBuffer` 追踪双平面 IOSurface `useCount`，根治 10 帧 `-6689` 预览冻结；加入 NEON + LDC 畸变校正 + 数码变焦。<br>**`live120cam15`**（10:25 离线打包与校验通过，待实机引导）：`ISP.mediacapture` v13 + `K70CameraDemosaicV6.h`（work-stealing NEON + 2×2 quad-Bayer 快速预览）、修复 `BWMemoryPool` MB 单位 48 MiB 限制、修复快门 `Resolving (128)` + `BWPhotonicEngineNode` 单帧直通、强制 8-bit SDR 录像与单声道麦克风钳制 |

---

## 二、四颗摄像头硬件实机成像记录（隔离 iOS，2026-12-17）

| 镜头 | 传感器型号 / ID | 物理接口与链路 | 分辨率与格式 | 实机核实结果 | 备注 |
|---|---|---|---|---|---|
| **后置超广角** | IMX355 (`0x0355`) | D-PHY `CSIPHY2` → `CSID0/RDI0` → `IFE0/WM23` | `3280 × 2464` RAW10 | ✅ 连续 `30 × 2` 帧停启严格通过，60/60 CRC，`30.0044 fps`（±1 tick），内存与映射回收干净 | 当前 `live120cam*` 系统相机实时管线主力镜头 |
| **前置镜头** | OV16A1Q (`0x5616`) | D-PHY → `CSID0` → `IFE0/WM23` | `2304 × 1728` RAW10 | ✅ 连续 `30 + 30` 帧，60/60 CRC，`29.933 fps`，2160/1728 行对齐证明通过 | 次轮重启流存在 1 个 WM23 影子槽待清理 |
| **后置微距** | GC02M1 (`0x02e0`) | 单通道 D-PHY `CSIPHY3` | `1600 × 1200` RAW10 | ✅ 单轮 `30/30` 帧，30/30 CRC，`30.2217 fps` | `0x3e` 帧边界影子锁存致停流收尾待微调 |
| **后置主摄** | OVX8000 / 光影猎人 800 (`0x5650`) | 3-lane C-PHY `CSIPHY5` (`2.704 Gsps`) + `CAMNOC_AXI=400 MHz` / `FAST_AHB=300 MHz` / `PLL3=594 MHz` | `2880 × 2160`（行距 3600）RAW10 | ✅ 连续 `30 + 30` 帧，60/60 CRC，`30.0000 fps` 零抖动，`2704` 包/帧，`freed=4 closed=1` | 物理层、解包、带宽与回收全部清零 |

---

## 三、`live120` 迭代演进明细（2026-12-17 至 2026-12-20）

| 版本 | 对应源码 | 关键改动与解决的问题 | 状态 |
|---|---|---|---|
| `live120` | `build_live120`（历史基线） | 统一不限时 120 Hz + 持久 APFS Data + 原生 USB 设备模式 | 已实机 |
| `live120cam1`–`cam5` | `K70CameraDemosaicV2.h`、`build_live120cam{1..5}_addon.py`、`k70_absinthe_relay.m` | 40 位十六进制 USB UDID 解决 `usbmuxd EINVAL`；连环根治 `cameracaptured` 三道崩溃/OOM（`CIContext` Metal SIGSEGV、`AudioRemixSessionManager`/BNNS SIGSEGV、560 MB 后台预热 Jetsam OOM → 稳定 21–34 MB）；搭建 macOS Absinthe NAC 中继 | 已实机（USB 与守护进程稳定通过） |
| `live120cam6`–`cam9` | `build_live120cam{6..9}_addon.py` | 回退 Path B1、恢复原生 V57AP `stillImageNoiseReductionAndFusionScheme=5`，根治 `BWGraph.m:1397` `-666`；增强 iCloud 守护进程注入与回环代理 | 已实机 |
| `live120cam10` | `build_live120cam10_addon.py`、`k70_absinthe_relay_v2.m` | **动态 `APPS_SMMU` 分配**（解决共享环境硬编码 Bank 冲突）；`fuxi-anisetted` v5 增加 `127.0.0.1:8099` FairPlay Mescal SAP 代理转发至 macOS `AMSMescalSession`，扩展 `amsengagementd`/`storekitd`/`appstorecomponentsd` | 已实机 |
| `live120cam11` | `K70CameraDemosaicV3.h`、`build_live120cam11_addon.py` | 修复 `FuxiIspCapture.m` `ValidBufferRect` / `TotalSensorCropRect` 像素坐标畸变；`DemosaicV3` 行缓存加速 | 离线打包 |
| `live120cam12` | `build_live120cam12_addon.py` | 集成完整 iOS 27.0.1 (`24A446`) **`UniXNUAppSync`** 适配器与 owner trustcache | 已实机 |
| `live120cam13` | `build_live120cam13.py`、`K70CameraDemosaicV4.h`、`patches/*live120cam13*.patch` | 4 核全分辨率 `DemosaicV4`（消除 WC 回读）；修复良性 RX IRQ 与**重进安全相机 worker**（`live13-reopen-safe`） | 已实机 |
| `live120cam14` | `build_adreno_plugin_cam14.py`、`K70CameraDemosaicV5.h`、`build_live120cam14*.py` | **修补 `NativeAdrenoMetal`** 按 `NBCommandBuffer` 追踪多平面 `IOSurfaceUseCount`，根治 10 帧后 `-6689` 预览冻结；NEON + LDC 畸变校正 + 数码变焦 | 已实机（2026-12-20 09:39 引导） |
| **`live120cam15`** | `K70CameraDemosaicV6.h`、`K70CameraClientV6.h`、`build_live120cam15*.py` | **当前最新候选**：复用已验 `cam13` 内核与 `cam14` `NativeAdrenoMetal`；`ISP.mediacapture` v13 集成 `DemosaicV6`（4 核大核 work-stealing + 2×2 quad-Bayer 快速预览）、修复 `BWMemoryPool` MB 单位 48 MiB 限制、修复快门 `Resolving (128)` + `BWPhotonicEngineNode` 直通、强制 8-bit SDR 录像与单声道音频钳制 | 2026-12-20 10:25 离线构建与校验通过，待实机引导验证 |

---

## 四、待跟进事项

1. **实机验证 `live120cam15`**：验证 `Camera.app` 预览帧率与内存占用、快门拍照写入相册、切换录像模式（8-bit SDR + 单声道麦克风）及录像切回拍照是否消除黑屏。
2. **多摄像头接入系统相机**：将已实测打通 RAW10 的主摄 OVX8000、前摄 OV16A1Q、微距 GC02M1 接入 `AppleCamera` / `ISP.mediacapture` 实时切换链路。
3. **传感器与桌面体验**：定位磁力计 `QMC630x` 无 `id=1025` 测量帧原因，推进系统级自动旋转与自动亮度联动，持续优化 60/120 Hz 滑屏帧时间。
4. **应用生态与外设闭环**：完成 IPA 安装/启动/升级/卸载四步全流程实机验收、App Store 登录与授权下载闭环、低电量原装头线快充实测，以及 Goodix 指纹独立受信路径探索。
