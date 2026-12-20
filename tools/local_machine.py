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

# 来自旧工程 ios26/K70_复用资料与路线备忘.md §2.3（2026-12-19 实测）
# /dev/block/sda 逻辑块 4096 B，共 124,322,816 块。
# 注意上游用 *512 表达，本机逻辑块是 4096 B，乘数必须一起改。
BLOCKS = {'sda': 124322816 * 4096}

# sde 尺寸本机未测。留空表示「未确认」，boot_snapshot 会在读取前显式报错，
# 而不是悄悄用上游的 256 GB 机型数值。
BLOCKS_UNVERIFIED = {'sde'}

# /dev/block/sda30 unixnu，4K LBA 闭区间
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

# 318.0 的官方 OTA URL 尚未取得（update.miui.com 查询接口返回空）。
# 留 None 表示「走手机端哈希基线」，见 stock_inputs 适配。
OTA_URL = None
OTA_CERT_SHA256 = None
OTA_PROTO_SHA256 = None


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
