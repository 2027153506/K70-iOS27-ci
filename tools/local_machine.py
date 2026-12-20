"""本机适配常量 —— 唯一允许偏离上游硬编码的地方。

上游 tools/ 把目标机的 HyperOS 版本、活动槽与存储几何写死在源码里。本机是
512 GB 机型、HyperOS OS3.0.318.0.WNKCNXM、活动槽 a，与上游记录的
256 GB / OS3.0.0.10.WNKCNXM / 活动槽 b 不同。

本模块集中这些常量，其余适配文件只从这里读，不再各自写死。
上游原始值保留在 UPSTREAM_* 里，便于逐项比对与回退。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------- 上游基线（只读参照）
UPSTREAM_VERSION = 'OS3.0.0.10.WNKCNXM'
UPSTREAM_ACTIVE_SLOT = 'b'
UPSTREAM_BLOCKS = {'sda': 494739456 * 512, 'sde': 4710400 * 512}

# ---------------------------------------------------------------- 本机实测
# 来自 D:\1OPENAIworkspace\k70-hakios\backups\vermeer-318-before-uefi\device.json
VERSION = 'OS3.0.318.0.WNKCNXM'
ACTIVE_SLOT = 'a'

# 2026-12-20 只读采集实测（blockdev --getsize64 / --getss，root 只读）：
#   sda 509,226,254,336 B，逻辑块 4096 B，共 124,322,816 块
#   sde   2,411,724,800 B，逻辑块 4096 B，共     588,800 块
# 注意上游用 *512 表达 256 GB 机型，本机是 512 GB 机型且逻辑块为 4096 B，乘数必须一起改。
# sde 恰好等于上游硬编码值（4710400*512），只有 sda 需要适配。
BLOCKS = {'sda': 124322816 * 4096, 'sde': 588800 * 4096}

# 已全部实测确认，没有未确认项了。
BLOCKS_UNVERIFIED = set()

# /dev/block/sda30 unixnu，4K LBA 闭区间。
# 2026-12-20 从实时 GPT 主表独立读出，与旧工程备忘记录的区间逐字一致。
UNIXNU_FIRST_LBA = 115_933_952
UNIXNU_LAST_LBA = 124_322_559
UNIXNU_BLOCKS = UNIXNU_LAST_LBA - UNIXNU_FIRST_LBA + 1          # 8,388,608
UNIXNU_BYTES = UNIXNU_BLOCKS * 4096                              # 34,359,738,368 = 32 GiB

# 现有 23G90 根容器占用的前段（SHNGROOT v2，含 OS + SystemOS + 校验表）
ROOT_CONTAINER_BLOCKS = 3_696_128                                # 14.0996 GiB
# 末尾 log=1 诊断窗口（8 块 = 32 MiB）
LOG_WINDOW_REL_BLOCK = 8_380_416
LOG_WINDOW_BLOCKS = 8_192
# 根容器与日志窗口之间的可用区
DATA_REGION_FIRST_REL_BLOCK = ROOT_CONTAINER_BLOCKS
DATA_REGION_BLOCKS = LOG_WINDOW_REL_BLOCK - ROOT_CONTAINER_BLOCKS   # 4,684,288 = 17.8691 GiB

# ---------------------------------------------------------------- 待定项
# 24A446 根卷的实际字节数未知（上游只断言 size < 14 GiB）。
# 在拿到 build/iphone-volumes/verified/OS.raw 之前，Data 容量不能定值。
DATA_GIB = None

# 318.0 的官方 OTA 尚未取得（update.miui.com 查询接口 6 种参数组合均返回空；
# 手机端 updater 的 shared_prefs 也是空的）。
#
# 这两个值是 verify_stock.metadata() 的必需输入，缺了就让该脚本显式失败。
# **不要**用手机端哈希顶替：手机端哈希只是「这台手机采集当时的实际内容」的
# 来源与一致性证据，不能替代厂商 OTA 签名，报告里 ota_metadata_signature_verified
# 必须保持 false。
OTA_URL = None
OTA_CERT_SHA256 = None


def require_verified_blocks():
    """返回已确认的磁盘尺寸；未确认的显式报错，绝不静默套用上游值。"""
    missing = sorted(BLOCKS_UNVERIFIED - set(BLOCKS))
    if missing:
        raise SystemExit(
            '本机磁盘尺寸未确认：%s。上游基线是 256 GB 机型的 %r，'
            '不能套用本机 512 GB 机型。请先只读采集 blockdev --getsize64 与 --getss。'
            % (', '.join(missing), UPSTREAM_BLOCKS))
    return dict(BLOCKS)


def data_capacity_gib():
    """在 24A446 根卷实际大小确定后返回 Data 种子的可用 GiB 上限（向下取整）。"""
    if DATA_GIB is not None:
        return DATA_GIB
    raise SystemExit(
        'Data 容量尚未定值：本机 unixnu 只有 %.4f GiB，根容器与日志窗口之间可用 %.4f GiB。'
        '必须先确定 24A446 根卷实际占用（build/iphone-volumes/verified/OS.raw），'
        '再按 driver 预留与元数据留余量后定值。'
        % (UNIXNU_BYTES / 2 ** 30, DATA_REGION_BLOCKS * 4096 / 2 ** 30))


# ---------------------------------------------------------------- 板级索引（手机实测）
# 2026-12-20 getprop 实测。上游 tools/verify_stock.py:122 硬断言 (2, 54)，
# 但本机 bootloader 实际选中的是 (2, 53)——53 是 54 的超集（多 11 个 fragment）。
DTB_IDX = 2
DTBO_IDX = 53

# ---------------------------------------------------------------- 高位内存（8 GiB 方案）
# 沿用旧 iOS 26 工程已实测成功的参数（交接.md + work/boot-pipeline/build-early10.py）。
# 本机 live /memory 在 0x980000000 处分段：3 GiB + 6 GiB；/proc/iomem 报告 9 GiB 连续。
HIGH_WINDOW_BASE = 0x8c0000000
# 8 GiB owned 窗口，落在 [0x8C0000000, 0xAC0000000)，在 9 GiB 连续 RAM 之内。
OWNED_MEMORY_SIZE = 0x200000000
# UEFI 自由区间必须按 live /memory 的实际分段划分，否则 vermeer_map.check() 的
# any(inside(r, b) for b in registers(live['/memory'])) 会因跨越 0x980000000 而失败。
UEFI_FREE_REGIONS = {
    'DRAM bank 1 high': (0x8c0000000, 0xc0000000),   # [0x8C0000000, 0x980000000) 3 GiB
    'DRAM bank 2': (0x980000000, 0x140000000),       # [0x980000000, 0xAC0000000) 5 GiB
}
ADT_EXCLUDED_RANGES = 64
ADT_OUTSIDE_RANGES = 64
ADT_OUTSIDE_RESERVED = ['0xB8000000:0x2B00000']
ADT_LOADER_INPUTS = True
# DarwinBoot 在 excluded 表存在时走 AllocateSpan + window-auto；本机需要 window-auto=0
# 才能落在实测高位 span 上（与旧工程一致）。
EXTRA_KERNEL_ARGS = ('window-auto=0', 'memory-outside=1')

# ---------------------------------------------------------------- 触控（第三方 ROM 的 patch 固件）
# IC 身份由固件头独立确认：goodix_firmware_vermeer.bin offset 8 = "BERLIN"、
# offset 17 = "9916R"，即 Goodix Berlin GT9916R，与上游期望的型号一致。
# 差异只在 patch 固件的自标识字段（第二个头 offset 21892）。
TOUCH_IC = 'goodix-berlin-gt9916r'
TOUCH_PATCH_PID = 'GEST'
TOUCH_PATCH_VID = '00010104'
TOUCH_CONFIG_ID = '653a5610'
TOUCH_PANEL = 'mdss_dsi_n11_42_02_0a_dsc_cmd'

# ---------------------------------------------------------------- 板级 DTS 暂存
# tools/local_dts.py 把固定版 src/UniXNU-vermeer/dts/vermeer.dts 复制到这里、
# 应用 local-patches/dts-8gib-window.patch 并校验；vermeer_board.py 把
# <DTS_STAGE_DIR>/dts 排在 BOARD/'dts' 之前传给 dtc。源树不动。
DTS_STAGE_DIR = 'build/local-dts'
