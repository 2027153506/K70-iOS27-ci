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

# ---------------------------------------------------------------- Data 容量（driver 真实公式）
# NativeUfs.cpp:1491-1499 的拒绝条件：
#   partition - windowBlocks - reserve >= imageBlocks + 1024
# PersistOverlay.h:45-46 的窗口块数：
#   windowBlocks(pages) = 1 + ceil(pages / 32768) + pages
# NativeRamBlock.cpp:218 的页数：pages = logicalDataBytes / 4096
#
# imageBlocks 来自 SHNGROOT v2 清单的 imageBytes。24A446 的值已由
# tools/root_medium.py:planned_rows() 的布局 + fuxi 仓库里签名的 manifest.header.bin
# 算出，并由 CI 的 verify_volumes 实测逐字节复核：
ROOT_IMAGE_BYTES_24A446 = 16_633_561_088          # 15.4912 GiB
ROOT_IMAGE_BLOCKS_24A446 = ROOT_IMAGE_BYTES_24A446 // 4096   # 4,060,928
# log-reserve 启动参数，默认 1024 MiB（NativeUfs.cpp:1456-1462，256 块/MiB）
LOG_RESERVE_BLOCKS = 1024 * 256                    # 262,144
# 根卷后固定 1024 块（NativeUfs.cpp:1497）
ROOT_TAIL_BLOCKS = 1024
BITMAP_BITS_PER_BLOCK = 8 * 4096                   # PersistOverlay.h: kBlock=4096

# 本机 unixnu 分区块数（实时 GPT 实测）
PARTITION_BLOCKS = UNIXNU_BLOCKS                   # 8,388,608


def window_blocks(logical_bytes):
    """PersistOverlay.h:45-46 —— 1 个头块 + 位图块 + 数据页。"""
    pages = logical_bytes // 4096
    bitmap = (pages + BITMAP_BITS_PER_BLOCK - 1) // BITMAP_BITS_PER_BLOCK
    return 1 + bitmap + pages


def data_capacity_blocks():
    """NativeUfs.cpp:1497 允许的最大 windowBlocks。"""
    return PARTITION_BLOCKS - LOG_RESERVE_BLOCKS - ROOT_IMAGE_BLOCKS_24A446 - ROOT_TAIL_BLOCKS


def data_capacity_bytes():
    """满足 driver 约束的最大逻辑 Data 容量。"""
    cap = data_capacity_blocks()
    pages = cap - 1
    while window_blocks(pages * 4096) > cap:
        pages -= 1
    return pages * 4096


# --gib 是 int，只能取整 GiB。15 GiB 在上限内（上限约 15.50 GiB），16 GiB 超限必被拦。
DATA_GIB = 15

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
    """本机 Data 种子的逻辑容量（GiB，整数）。"""
    if DATA_GIB is None:
        raise SystemExit('DATA_GIB 未定值')
    return DATA_GIB


def require_data_fits(logical_bytes):
    """按 NativeUfs.cpp 的真实公式校验，不放行任何 driver 会拒绝的容量。"""
    need = window_blocks(logical_bytes)
    cap = data_capacity_blocks()
    if need > cap:
        raise SystemExit(
            'Data 种子 %d 字节（%.4f GiB）需要 windowBlocks=%d，'
            '本机 unixnu 在 driver 约束下只允许 %d 块'
            '（partition %d - log-reserve %d - imageBlocks %d - 根后 %d）。'
            '超出 %d 块 = %.4f GiB，NativeUfs.cpp:1497 会返回 overlaps the root image。'
            % (logical_bytes, logical_bytes / 2 ** 30, need, cap,
               PARTITION_BLOCKS, LOG_RESERVE_BLOCKS, ROOT_IMAGE_BLOCKS_24A446,
               ROOT_TAIL_BLOCKS, need - cap, (need - cap) * 4096 / 2 ** 30))


# ---------------------------------------------------------------- 板级索引（手机实测）
# 2026-12-20 getprop 实测。上游 tools/verify_stock.py:122 硬断言 (2, 54)，
# 但本机 bootloader 实际选中的是 (2, 53)——53 是 54 的超集（多 11 个 fragment）。
DTB_IDX = 2
DTBO_IDX = 53

# ---------------------------------------------------------------- 高位内存（day 默认 4 GiB 基线）
# 回退到上游 day 默认：窗口 6 GiB、owned 4 GiB，留 2 GiB 余量。
#
# 之前按旧 iOS 26 工程的 8 GiB 方案改过，已撤回。原因：day FD 编入的是
# src/UniXNU 的 DarwinBoot 3c75734，它没有 AllocateSpan / window-auto，也不读
# /chosen/darwinboot-memory-excluded、darwinboot-memory-outside、
# darwinboot-loader-inputs。那套 excluded/outside 表在本路径下是空转，
# 而 DarwinBoot.c:526 按 BLOCK_SIZE=2 MiB 对齐并叠加 Kernel->Base & 0x1fffff，
# 加上 DXE 启动期的高位分配，申请与可用区间等大（0 余量）会必触发 NO WINDOW。
#
# 本机 live /memory 在 0x980000000 处分段：3 GiB + 6 GiB；/proc/iomem 报告 9 GiB 连续。
HIGH_WINDOW_BASE = 0x8c0000000
HIGH_WINDOW_SIZE = 0x180000000     # 6 GiB，与上游 day 默认一致
OWNED_MEMORY_SIZE = 0x100000000    # 4 GiB，与上游 day 默认一致，留 2 GiB 余量
# UEFI 自由区间按 live /memory 的实际分段划分，合计 6 GiB。
# 若不按 0x980000000 分段，vermeer_map.check() 的
# any(inside(r, b) for b in registers(live['/memory'])) 会因跨越分段边界而失败。
UEFI_FREE_REGIONS = {
    'DRAM bank 1 high': (0x8c0000000, 0xc0000000),   # [0x8C0000000, 0x980000000) 3 GiB
    'DRAM bank 2': (0x980000000, 0xc0000000),        # [0x980000000, 0xB00000000) 3 GiB
}

# ---------------------------------------------------------------- 触控（第三方 ROM 的 patch 固件）
# IC 身份由固件头独立确认：goodix_firmware_vermeer.bin offset 8 = "BERLIN"、
# offset 17 = "9916R"，即 Goodix Berlin GT9916R，与上游期望的型号一致。
# 差异只在 patch 固件的自标识字段（第二个头 offset 21892）。
TOUCH_IC = 'goodix-berlin-gt9916r'
TOUCH_PATCH_PID = 'GEST'
TOUCH_PATCH_VID = '00010104'
TOUCH_CONFIG_ID = '653a5610'
TOUCH_PANEL = 'mdss_dsi_n11_42_02_0a_dsc_cmd'
