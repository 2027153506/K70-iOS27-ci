#!/usr/bin/env python3
"""在独立暂存目录准备本机 8 GiB 窗口的板级 DTS。

`tools/vermeer_board.py:36-40` 用 dtc 编译 `ports/vermeer-v57ap/vermeer-cn.dts`，
后者 `/include/ "vermeer.dts"`，解析顺序由 `-i` 目录决定。本模块把固定版
`src/UniXNU-vermeer/dts/vermeer.dts` 复制到暂存目录、应用
`local-patches/dts-8gib-window.patch`、校验结果，**不改动源树**。

暂存目录必须排在 `BOARD/'dts'` 之前传给 dtc，否则 include 仍解析到源树的 6 GiB 版本。

用法:
  python tools/local_dts.py <工程根目录> [--verify-only]
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

PATCH_REL = 'local-patches/dts-8gib-window.patch'
STAGE_REL = 'build/local-dts'
ORIGINAL_REG = '<0x08 0xc0000000 0x01 0x80000000>'
PATCHED_REG = '<0x08 0xc0000000 0x02 0x00000000>'
WINDOW_BASE = 0x8c0000000
WINDOW_SIZE = 0x200000000

LF = bytes([10])
CRLF = bytes([13, 10])


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    root = Path(sys.argv[1]).resolve()
    verify_only = '--verify-only' in sys.argv[2:]

    src = root / 'src/UniXNU-vermeer/dts/vermeer.dts'
    patch = root / PATCH_REL
    stage = root / STAGE_REL
    staged_file = stage / 'dts' / 'vermeer.dts'

    if not src.is_file():
        raise SystemExit('missing pinned DTS: ' + str(src))
    if not patch.is_file():
        raise SystemExit('missing patch: ' + str(patch))

    original_text = src.read_text(encoding='utf-8')
    if ORIGINAL_REG not in original_text:
        raise SystemExit(
            'pinned DTS no longer carries the 6 GiB window declaration; '
            'the patch anchor is stale and must be re-derived, not guessed')
    original_sha = sha(src.read_bytes())

    if verify_only:
        if not staged_file.is_file():
            raise SystemExit('no staged DTS at ' + str(staged_file))
    else:
        (stage / 'dts').mkdir(parents=True, exist_ok=True)
        # The source DTS line endings follow the checkout platform (CRLF on
        # Windows, LF on macOS) while the patch file is LF. Normalise both to LF
        # before applying, then restore the original endings, otherwise patch
        # refuses with 'different line endings'.
        raw = src.read_bytes()
        had_crlf = CRLF in raw
        staged_file.write_bytes(raw.replace(CRLF, LF))
        patch_lf = stage / 'patch.lf'
        patch_lf.write_bytes(patch.read_bytes().replace(CRLF, LF))
        try:
            subprocess.run(['patch', '-p1', '--forward', '--batch',
                            '-i', str(patch_lf)], cwd=stage, check=True)
        finally:
            if patch_lf.is_file():
                patch_lf.unlink()
        if had_crlf:
            staged_file.write_bytes(staged_file.read_bytes().replace(LF, CRLF))

    staged = staged_file.read_text(encoding='utf-8')
    if PATCHED_REG not in staged:
        raise SystemExit('staged DTS does not carry the 8 GiB window declaration')
    if ORIGINAL_REG in staged:
        raise SystemExit('staged DTS still carries the 6 GiB declaration - patch did not apply')
    if 'memory@8c0000000' not in staged:
        raise SystemExit('staged DTS lost the memory node')
    if sha(src.read_bytes()) != original_sha:
        raise SystemExit('source tree was modified - the staged copy must not touch it')

    report = {
        'source': str(src.relative_to(root)),
        'source_sha256': original_sha,
        'patch': PATCH_REL,
        'patch_sha256': sha(patch.read_bytes()),
        'staged': str(staged_file.relative_to(root)),
        'staged_sha256': sha(staged_file.read_bytes()),
        'include_dir': str((stage / 'dts').relative_to(root)),
        'window_base': hex(WINDOW_BASE),
        'window_size': hex(WINDOW_SIZE),
        'window_bytes': WINDOW_SIZE,
        'window_end': hex(WINDOW_BASE + WINDOW_SIZE),
        'source_tree_untouched': True,
        'verified': True,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return report


if __name__ == '__main__':
    main()
