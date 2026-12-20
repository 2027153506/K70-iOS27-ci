# 本机适配（`adapt-3180` 分支）

本分支只做一件事：把上游 `tools/` 里写死的**目标机常量**换成本机实测值，并新增一条
不依赖 Xiaomi OTA 的完整性基线。上游的校验逻辑、断言强度与安全边界**一律保留**。

- 上游固定提交：`a5638f13278e16e54dbbbb11c6f7aba514a8cb6e`
- 本机：Redmi K70 `vermeer` / `23113RKC6C` / SM8550，**512 GB**，HyperOS **OS3.0.318.0.WNKCNXM**，活动槽 **a**
- 上游基线：256 GB，OS3.0.0.10.WNKCNXM，活动槽 b

所有本机常量集中在 `tools/local_machine.py`，其余文件只从那里读。

---

## 改动清单

| 文件 | 改动 | 原因 |
| --- | --- | --- |
| `tools/local_machine.py` | **新增** | 集中本机常量；未确认项显式报错，不静默套用上游值 |
| `tools/boot_snapshot.py` | `BLOCKS` 改为 `local_machine.require_verified_blocks()`；版本断言改读 `local_machine.VERSION` | 上游写死 256 GB 机型尺寸 |
| `tools/board_assets.py` | 版本断言改读 `local_machine.VERSION` | 同上 |
| `tools/verify_stock.py` | 常量集中；新增 `phone_baseline()` 与路线分发；槽位判断改用 `ACTIVE_SLOT` | 318.0 OTA 未取得；活动槽是 a |
| `tools/vermeer_map.py` | `inputs()` 按 `route` 判定基线 | OTA 路线要求 7 项签名匹配；手机哈希路线要求活动槽匹配 |
| `tools/day_make_data_seed.py` | `--gib` 取消默认值；越界即报错 | 上游默认 30 GiB 是给 48 GiB 分区的 |
| `tools/day_ios27_full.py` | `DATA_SEED` / `DATA_REPORT` 跟随 `DATA_GIB` | 不再写死 `vermeer-data-30gib.*` |

---

## 两条完整性基线

`verify_stock.ROUTE` 由 `local_machine.OTA_URL` 是否为 `None` 决定。

### 路线 B · OTA 签名基线（上游原样）

需要 `local_machine.OTA_URL` / `OTA_CERT_SHA256` / `OTA_PROTO_SHA256` 三个值。
**目前 318.0 的官方 OTA URL 未取得**（`update.miui.com` 查询接口 6 种参数组合均返回 `{}`）。
取得后填入即可，代码无需再改。

### 路线 A · 手机端哈希基线（当前生效）

`private/boot-snapshot/OS3.0.318.0.WNKCNXM/phone-baseline.json` 记录 14 个受保护分区在**采集当时**
由手机端 `sha256sum` 给出的摘要。`verify_copies()` 逐个核对本地镜像与该摘要。

**这条路线证明的是「这就是这台手机采集当时的实际内容」，不是「这与某个 Xiaomi 签名版本一致」。**
报告里 `ota_metadata_signature_verified` 会如实写 `False`、`phone_side_hash_verified` 写 `True`。

`phone-baseline.json` 格式：

```json
{
  "os": "OS3.0.318.0.WNKCNXM",
  "active_slot": "a",
  "images": {
    "boot_a": {"bytes": 201326592, "sha256": "…"},
    "…": {"…": "…"}
  }
}
```

14 个分区名取自 `boot_snapshot.ALLOWED`。源数据是旧工程
`D:\1OPENAIworkspace\k70-hakios\backups\vermeer-318-before-uefi\` 的 `SHA256SUMS.txt` 与
`after-*.txt`（2026-12-19 采集，采集时逐个与手机端核对）。

> **私有数据**：`private/` 被 `.gitignore` 排除，分区镜像与基线文件**不得上传**。
> 公开仓库里只应有代码。

---

## 存储容量：未定值，故意的

本机 `unixnu`（`sda30`）精确 **32 GiB**（8,388,608 个 4 KiB 块），布局：

| 区间 | 相对块 | GiB |
| --- | --- | --- |
| 现有 23G90 根容器 | `0 – 3,696,127` | 14.0996 |
| 中间可用区 | `3,696,128 – 8,380,415` | **17.8691** |
| `log=1` 诊断窗口 | `8,380,416 – 8,388,607` | 0.0312 |

上游按 **48 GiB** 分区设计、Data 种子默认 **30 GiB**。本机放不下，缺 12.13 GiB。

因此 `local_machine.DATA_GIB = None`，`data_capacity_gib()` 会直接报错：

```
Data 容量尚未定值：本机 unixnu 只有 32.0000 GiB，根容器与日志窗口之间可用 17.8691 GiB。
必须先确定 24A446 根卷实际占用（build/iphone-volumes/verified/OS.raw），
再按 driver 预留与元数据留余量后定值。
```

**在 24A446 `OS.raw` 实测之前不定值**，因为：
1. 24A446 根卷字节数未知（上游只断言 `size < 14 GiB`）；
2. 需要为 ShengUfs 驱动预留、APFS 容器元数据与日志留余量；
3. 换掉现有 23G90 根容器**当前没有可验证回退路径**（本机未备份 `unixnu` 分区内容）。

`day_make_data_seed.py` 另加了一道越界断言：种子逻辑大小超过 17.8691 GiB 直接报错。

---

## 仍然需要只读采集的输入

见 `reports/E-readonly-capture-plan.md`（工作目录版本）。适配后**仍然必需**：

- `private/android/live.dtb`（普通 `adb shell` 即可，不需要 root）
- `private/android/readback.json`（含 `ro.boot.dtb_idx` / `dtbo_idx`）
- `private/android/board-assets/`（7 个固件文件 + `INFO`，需要 root）
- `sda` / `sde` 的 GPT 头与表（需要 root）

`local_machine.BLOCKS` 目前只有 `sda`，`sde` 在 `BLOCKS_UNVERIFIED` 里——
`require_verified_blocks()` 会显式报错而不是套用上游 256 GB 机型的数值。

---

## 尚未验证

- 本分支的任何脚本**都未实际运行过**（需要 macOS + 私有输入）。
- 已验证的只有：6 个文件语法正确；`local_machine.py` 的报错路径按设计触发。
- 路线 A 的 `phone-baseline.json` 尚未生成（需要从旧工程备份导出）。
- 路线 B 的三个 OTA 常量未取得。


---

## 审核 J 的纠正：excluded/outside 机制在本 DarwinBoot 下是空转

`target.py` 把 `driver/drivers` 链到 `src/UniXNU`，所以编入 day FD 的是 DarwinBoot `3c75734`。
它**不含** `AllocateSpan`、`window-auto`，也**不读** `/chosen/darwinboot-memory-excluded`、
`darwinboot-memory-outside`、`darwinboot-loader-inputs`——这些只存在于 `src/UniXNU-ios` 的 `59fcf5d`。

因此本适配里：

| 项 | 真实状态 |
| --- | --- |
| `owned_memory_excluded_ranges` / `owned_memory_outside_ranges` / `loader_inputs` | 保留但**无消费者**，仅为将来换 DarwinBoot 预留 |
| `window-auto=0` | **no-op** |
| 旧 iOS 26 的 8 GiB 验收结论 | **不可搬**（它用的是带 span 分配器的 DarwinBoot + 两个 XNU 补丁） |

**仍然有效**的是按 live `/memory` 在 `0x980000000` 的实际分段重划 UEFI 自由区间：
它让 `vermeer_map.check()` 的逐区间包含判定成立，且两段物理相邻、
EDK2 `AllocatePages` 可跨相邻空闲描述符整块分配。

**这必须用真实分配器离线验证**（连续 / 分段 / 内部保留 / 边界不足四种情形），
不得沿用旧 FD 的验收结论。相邻不等于可整块分配。

### 尚未接入构建的 DTS 补丁

`local-patches/dts-8gib-window.patch` 已验证 `git apply --check` 通过，
但 `vermeer_board.py` 直接编译 `ports/vermeer-v57ap/vermeer-cn.dts`（include `vermeer.dts`），
**没有步骤应用这个补丁**。需要在独立暂存目录准备固定版 DTS、应用补丁、校验摘要，
并显式传入正确的 include 目录，再读最终 HW DTB 与 payload ADT 核实。
