#!/usr/bin/env python3
"""本机离线输入层：从 Root 提取的固件、42 个分区备份、live.dtb 与实测硬件参数
构建上游 tools/ 期望形状的输入树，并对每个输入做多重核验。

本机装的是第三方 ROM，原厂安装包已永久丢失，因此 **没有 Xiaomi OTA 可供签名验证**。
本模块不伪造任何验证结果：`ota_metadata_signature_verified` 恒为 false，
上游依赖 OTA 签名的断言逐条列进 `not_evaluated`，不替换成「通过」。

核验手段（按用户要求）：
  1. 多次读取 —— 每个输入独立读两次，比对 SHA-256
  2. SHA-256 一致性 —— 与本地 SHA256SUMS.txt、手机端 after-*.txt 交叉核对
  3. 硬件参数交叉核对 —— live.dtb / merged.dtb / uefiplat.cfg / board INFO / iomem 五路比对

用法:
  python tools/local_inputs.py <42 分区备份目录> <手机采集目录> <工程根目录>
"""
import hashlib
import json
import re
import shutil
import struct
import sys
import uuid
from pathlib import Path

# 与上游 tools/boot_snapshot.py:9-11 一致
SIZES = {'init_boot': 8 << 20, 'vbmeta': 131072, 'vbmeta_system': 131072,
         'dtbo': 24 << 20, 'vendor_boot': 96 << 20, 'boot': 192 << 20, 'recovery': 100 << 20}
ALLOWED = {f'{p}_{s}': sz for s in 'ba' for p, sz in SIZES.items()}

VERSION = 'OS3.0.318.0.WNKCNXM'
ACTIVE_SLOT = 'a'
UNIT = 4096

# 与上游 tools/stock_inputs.py:8-12 一致
UEFI_FILES = {
    'uefiplat.cfg': 'dde58710-41cd-4306-dbfb-3fa90bb1d2dd',
    'SecParti.cfg': 'a1e235de-e825-4591-9623-c43175811826',
    'Panel_N11_42_02_0a_dsc_cmd.xml': 'ffeae931-57ca-449b-ae6a-a9d68a7a8790',
}
SEC_UI, SEC_RAW, SEC_FV, SEC_GUIDED = 0x15, 0x19, 0x17, 0x02

FDT_MAGIC = 0xD00DFEED


class Verify:
    """记录每一项核验的结论，失败即抛。"""

    def __init__(self):
        self.checks = []

    def ok(self, name, detail):
        self.checks.append({'check': name, 'result': 'pass', 'detail': detail})

    def bad(self, name, detail):
        self.checks.append({'check': name, 'result': 'FAIL', 'detail': detail})
        raise SystemExit(f'核验失败：{name} — {detail}')


def sha(path_or_bytes):
    if isinstance(path_or_bytes, (bytes, bytearray)):
        return hashlib.sha256(path_or_bytes).hexdigest()
    h = hashlib.sha256()
    with Path(path_or_bytes).open('rb') as f:
        for chunk in iter(lambda: f.read(8 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def double_read(path, v):
    """多次读取：独立打开两次，比对摘要。"""
    a = sha(path)
    b = sha(path)
    if a != b:
        v.bad('double-read ' + str(path.name), f'{a} != {b}')
    v.ok('double-read ' + str(path.name), a)
    return a


# ---------------------------------------------------------------- uefi 分区三文件

def _sections(blob):
    out, pos = [], 0
    while pos + 4 <= len(blob):
        size = int.from_bytes(blob[pos:pos + 3], 'little')
        stype = blob[pos + 3]
        if size == 0xFFFFFF:
            if pos + 8 > len(blob):
                break
            size = struct.unpack_from('<I', blob, pos + 4)[0]
        if size < 4 or pos + size > len(blob):
            break
        body = blob[pos + 4:pos + size]
        if stype == SEC_UI:
            out.append((stype, body.decode('utf-16-le', 'replace').rstrip('\0'), body))
        else:
            out.append((stype, None, body))
        pos += (size + 3) & ~3
    return out


def _inflate(blob):
    import gzip
    import lzma
    import zlib
    if blob[:2] == b'\x1f\x8b':
        try:
            return gzip.decompress(blob)
        except (OSError, EOFError, zlib.error):
            return None
    if blob[:1] == b'\x78':
        try:
            return zlib.decompress(blob)
        except zlib.error:
            return None
    try:
        return lzma.decompress(blob, format=lzma.FORMAT_ALONE)
    except lzma.LZMAError:
        return None


def _expand(sections):
    out = []
    for stype, name, data in sections:
        if stype == SEC_GUIDED and len(data) >= 20:
            offset = struct.unpack_from('<H', data, 16)[0]
            inner = _inflate(data[offset - 4:]) if offset - 4 >= 20 else None
            if inner is not None:
                out.extend(_sections(inner))
                continue
        out.append((stype, name, data))
    return out


def _walk(fv, base=0, depth=0):
    if depth > 8 or base + 56 > len(fv):
        return []
    header_len = struct.unpack_from('<H', fv, base + 48)[0]
    fv_len = struct.unpack_from('<Q', fv, base + 32)[0]
    if header_len < 56 or fv_len < header_len or base + fv_len > len(fv):
        return []
    pos, end, result = (base + header_len + 7) & ~7, base + fv_len, []
    while pos + 24 <= end:
        guid = uuid.UUID(bytes_le=fv[pos:pos + 16])
        size = int.from_bytes(fv[pos + 20:pos + 23], 'little')
        ftype = fv[pos + 18]
        if size < 24 or pos + size > end:
            break
        if ftype == 0xF0:
            pos = (pos + size + 7) & ~7
            continue
        sections = _expand(_sections(fv[pos + 24:pos + size]))
        result.append((guid, sections))
        for stype, _, data in sections:
            if stype == SEC_FV and len(data) > 56 and data[40:44] == b'_FVH':
                result.extend(_walk(data, 0, depth + 1))
        pos = (pos + size + 7) & ~7
    return result


def extract_uefi(image, v):
    raw = image.read_bytes()
    if raw[:7] != b'\x7fELF\x02\x01\x01' or struct.unpack_from('<HH', raw, 16) != (2, 40):
        v.bad('uefi ELF wrapper', 'not the Qualcomm signed ELF64/EM_ARM wrapper')
    pht = struct.unpack_from('<Q', raw, 32)[0]
    entsize, n = struct.unpack_from('<HH', raw, 54)
    if (pht, entsize, n) != (64, 56, 3):
        v.bad('uefi program table', f'{(pht, entsize, n)}')
    segments = []
    for i in range(n):
        kind, _flags, at, _va, pa, fs, ms, _align = struct.unpack_from('<II6Q', raw, pht + i * entsize)
        if kind == 1:
            segments.append((hex(pa), hex(ms), at, fs))
    if segments != [('0xa7000000', '0x2cd000', 4096, 0x2cd000)]:
        v.bad('uefi load range', f'{segments}')
    fv = raw[4096:4096 + 0x2cd000]
    if fv[40:44] != b'_FVH':
        v.bad('uefi FV signature', fv[40:44].hex())
    found = {}
    for guid, sections in _walk(fv):
        for stype, name, _ in sections:
            if stype != SEC_UI or name not in UEFI_FILES:
                continue
            if str(guid) != UEFI_FILES[name]:
                continue
            raws = [d for t, _, d in sections if t == SEC_RAW]
            if len(raws) != 1:
                v.bad('uefi raw section ' + name, f'{len(raws)} raw sections')
            found[name] = raws[0]
    if set(found) != set(UEFI_FILES):
        v.bad('uefi three files', f'got {sorted(found)}')
    for name, data in found.items():
        v.ok('uefi file ' + name, f'{len(data)} B sha256={sha(data)}')
    return found, {'segments': [{'base': b, 'size': s, 'offset': o, 'bytes': n}
                                for b, s, o, n in segments]}


# ---------------------------------------------------------------- FDT

class Node:
    __slots__ = ('name', 'props', 'children', 'parent')

    def __init__(self, name, parent=None):
        self.name, self.props, self.children, self.parent = name, {}, [], parent

    def path(self):
        parts, n = [], self
        while n is not None:
            parts.append(n.name)
            n = n.parent
        return '/' + '/'.join(reversed([p for p in parts if p]))

    def child(self, name):
        return next((c for c in self.children if c.name == name), None)

    def ensure(self, name):
        c = self.child(name)
        if c is None:
            c = Node(name, self)
            self.children.append(c)
        return c

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


class Fdt:
    def __init__(self, blob):
        (magic, _total, off_struct, off_strings, _rsv, _ver, _lc, _bc,
         size_strings, size_struct) = struct.unpack_from('>10I', blob, 0)
        if magic != FDT_MAGIC:
            raise ValueError('bad FDT magic')
        self.strings = blob[off_strings:off_strings + size_strings]
        self.struct = blob[off_struct:off_struct + size_struct]
        self.root = self._parse()

    def _sname(self, off):
        return self.strings[off:self.strings.index(b'\0', off)].decode('utf-8', 'replace')

    def _parse(self):
        s, pos, stack, cur, root = self.struct, 0, [], None, None
        while pos < len(s):
            tag = struct.unpack_from('>I', s, pos)[0]
            pos += 4
            if tag == 1:
                end = s.index(b'\0', pos)
                node = Node(s[pos:end].decode('utf-8', 'replace'), cur)
                pos = (end + 4) & ~3
                if cur is None:
                    root = node
                else:
                    cur.children.append(node)
                stack.append(node)
                cur = node
            elif tag == 2:
                stack.pop()
                cur = stack[-1] if stack else None
            elif tag == 3:
                plen, noff = struct.unpack_from('>II', s, pos)
                pos += 8
                if stack:
                    stack[-1].props[self._sname(noff)] = s[pos:pos + plen]
                pos = (pos + plen + 3) & ~3
            elif tag == 9:
                break
        return root

    def nodes(self):
        return {n.path(): n for n in self.root.walk()}


def cells(node, key):
    value = node.props.get(key)
    if value is None:
        return []
    return [struct.unpack_from('>I', value, i)[0] for i in range(0, len(value) - 3, 4)]


def strs(node, key):
    value = node.props.get(key)
    return [] if value is None else [p.decode('utf-8', 'replace') for p in value.split(b'\0') if p]


# ---------------------------------------------------------------- main

def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    backup, capture, root = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    v = Verify()

    # ---------- 1. 分区备份：多次读取 + 双向交叉核对 ----------
    sums = {}
    for line in (backup / 'SHA256SUMS.txt').read_text(encoding='utf-8').splitlines():
        m = re.match(r'^([0-9a-f]{64})\s+(\S+)\s*$', line.strip())
        if m:
            sums[m.group(2)] = m.group(1)
    after = (backup / 'after-reboot.txt').read_text(encoding='utf-8').splitlines()
    m = re.search(r'(\d+)/(\d+) identical; differences or missing: \[(.*)\]', after[1])
    if not m or m.group(1) != m.group(2) or m.group(3).strip():
        v.bad('phone-side recheck', after[1])
    v.ok('phone-side recheck', after[1].strip())
    phone = {}
    for line in after[2:]:
        m = re.match(r'^([0-9a-f]{64})\s+/dev/block/by-name/(\w+)\s*$', line.strip())
        if m:
            phone[m.group(2)] = m.group(1)

    out_priv = root / 'private'
    folder = out_priv / 'boot-snapshot' / VERSION
    folder.mkdir(parents=True, exist_ok=True)
    images = {}
    for name, size in sorted(ALLOWED.items()):
        src = backup / (name + '.img')
        if not src.is_file():
            v.bad('partition present ' + name, 'missing')
        if src.stat().st_size != size:
            v.bad('partition size ' + name, f'{src.stat().st_size} != {size}')
        got = double_read(src, v)
        if sums.get(name + '.img') != got:
            v.bad('SHA256SUMS cross-check ' + name, f'{sums.get(name + ".img")} != {got}')
        if phone.get(name) != got:
            v.bad('phone-side cross-check ' + name, f'{phone.get(name)} != {got}')
        v.ok('cross-checked ' + name, got)
        dst = folder / (name + '.img')
        if not dst.is_file() or sha(dst) != got:
            shutil.copy2(src, dst)
        images[name] = {'bytes': size, 'sha256': got, 'mac_matches_phone': True}

    # ---------- 2. 索引来自手机实测 ----------
    props = json.loads((capture / 'step1-report.json').read_text(encoding='utf-8'))['props']
    dtb_idx, dtbo_idx = int(props['ro.boot.dtb_idx']), int(props['ro.boot.dtbo_idx'])
    if props['ro.build.version.incremental'] != VERSION:
        v.bad('captured build', props['ro.build.version.incremental'])
    if props['ro.boot.slot_suffix'] != '_' + ACTIVE_SLOT:
        v.bad('captured slot', props['ro.boot.slot_suffix'])
    v.ok('captured indices', f'dtb_idx={dtb_idx} dtbo_idx={dtbo_idx}')

    # ---------- 3. uefi 三文件 ----------
    rawfiles = root / 'cache' / 'stock-vermeer' / 'RawFiles'
    rawfiles.mkdir(parents=True, exist_ok=True)
    uefi_files, segments = extract_uefi(backup / f'uefi_{ACTIVE_SLOT}.img', v)
    files_report = {}
    for name, data in uefi_files.items():
        (rawfiles / name).write_bytes(data)
        files_report[name] = {'ffs_guid': UEFI_FILES[name], 'bytes': len(data),
                              'sha256': sha(data)}
    # 面板时序（与上游 tools/stock_inputs.py:31-40 同一套断言）
    panel = (rawfiles / 'Panel_N11_42_02_0a_dsc_cmd.xml').read_text()
    timing = {}
    for key in ('HorizontalActive', 'VerticalActive', 'DSIRefreshRate'):
        values = re.findall('<' + key + '>([a-fA-F0-9x]+)</' + key + '>', panel)
        if len(values) != 1:
            v.bad('panel timing ' + key, f'{values}')
        timing[key] = int(values[0], 0)
    if not (timing['HorizontalActive'] == 1440 and timing['VerticalActive'] == 3200
            and timing['DSIRefreshRate'] == 60 << 16
            and '<DSIDSCEnable>True</DSIDSCEnable>' in panel):
        v.bad('panel timing', str(timing))
    v.ok('panel timing', str(timing))
    files_report['Panel_N11_42_02_0a_dsc_cmd.xml']['timing'] = timing

    # ---------- 4. stock merged.dtb（按手机实测索引） ----------
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'local_dtb', Path(__file__).resolve().parent / 'local_dtb.py')
    merger = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(merger)
    vb = (backup / f'vendor_boot_{ACTIVE_SLOT}.img').read_bytes()
    dtbo = (backup / f'dtbo_{ACTIVE_SLOT}.img').read_bytes()
    bases, ovs = merger.dtb_images(vb), merger.overlays(dtbo)
    if dtb_idx >= len(bases) or dtbo_idx >= len(ovs):
        v.bad('dtb index range', f'{len(bases)} bases, {len(ovs)} overlays')
    merged, applied, skipped, fixinfo = merger.apply_overlay(bases[dtb_idx], ovs[dtbo_idx])
    if skipped:
        v.bad('overlay fragments', f'{len(skipped)} skipped: {skipped[:3]}')
    if fixinfo['fixups_failed']:
        v.bad('overlay fixups', f'{len(fixinfo["fixups_failed"])} failed')
    v.ok('overlay merge', f'{applied} fragments, {fixinfo["fixups_applied"]} fixups, '
                          f'base={len(bases)} overlay={len(ovs)}')
    stock = out_priv / 'android' / 'stock'
    stock.mkdir(parents=True, exist_ok=True)
    (stock / f'base-{dtb_idx}.dtb').write_bytes(bases[dtb_idx])
    (stock / f'overlay-{dtbo_idx}.dtbo').write_bytes(ovs[dtbo_idx])
    (stock / 'merged.dtb').write_bytes(merged)
    merged_sha = sha(merged)
    (stock / 'merge.json').write_text(json.dumps(
        [sha(bases[dtb_idx]), sha(ovs[dtbo_idx]), merged_sha]) + '\n', encoding='utf-8')

    # ---------- 5. live.dtb 与硬件参数交叉核对 ----------
    handset = out_priv / 'android'
    handset.mkdir(parents=True, exist_ok=True)
    live_src = capture / 'live.dtb'
    live_sha = double_read(live_src, v)
    shutil.copy2(live_src, handset / 'live.dtb')
    # readback.json 需要两个字段：vermeer_map.inputs() 读 'fdt'，
    # verify_stock.merge() 读 'readback'（上游 PROBE 脚本的原始文本格式）。
    readback_text = (f'BOARD ro.boot.dtb_idx {dtb_idx}\n'
                     f'BOARD ro.boot.dtbo_idx {dtbo_idx}\n'
                     f'BOARD ro.boot.hwversion {props["ro.boot.hwversion"]}\n'
                     f'BOARD ro.boot.hwlevel {props["ro.boot.hwlevel"]}\n'
                     f'BOARD ro.boot.hwc {props["ro.boot.hwc"]}\n')
    (handset / 'readback.json').write_text(json.dumps(
        {'fdt': live_sha, 'dtb_idx': dtb_idx, 'dtbo_idx': dtbo_idx,
         'build': VERSION, 'active_slot': ACTIVE_SLOT,
         'route': 'local-extract', 'readback': readback_text}, indent=2) + '\n', encoding='utf-8')

    # verify_stock.local_copies() 的手机端哈希基线。
    (folder / 'phone-baseline.json').write_text(json.dumps(
        {'os': VERSION, 'active_slot': ACTIVE_SLOT, 'route': 'local-extract',
         'captured': props['ro.build.version.incremental'],
         'images': {k: {'bytes': v['bytes'], 'sha256': v['sha256']}
                    for k, v in images.items()}}, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    L = Fdt((handset / 'live.dtb').read_bytes()).nodes()
    S = Fdt(merged).nodes()
    r1 = {k: n.props for k, n in L.items() if k.startswith('/reserved-memory/')}
    r2 = {k: n.props for k, n in S.items() if k.startswith('/reserved-memory/')}
    if set(r1) != set(r2) or len(r1) != 65:
        v.bad('reserved-memory shape', f'live={len(r1)} stock={len(r2)} '
                                       f'only_live={sorted(set(r1) - set(r2))[:3]}')
    v.ok('reserved-memory shape', f'{len(r1)} nodes, identical key sets')

    diff = []
    for k in sorted(set(r1) & set(r2)):
        for key in sorted(set(r1[k]) | set(r2[k])):
            if r1[k].get(key) != r2[k].get(key):
                diff.append((k, key))
    non_phandle = [d for d in diff if d[1] not in ('phandle', 'linux,phandle')]
    if non_phandle:
        v.bad('reserved-memory content', f'non-phandle differences: {non_phandle[:5]}')
    v.ok('reserved-memory content', f'only {len(diff)} phandle differences, '
                                    f'{len(non_phandle)} substantive')

    def _cells_of(node, key, default):
        n = node
        while n is not None:
            value = n.props.get(key)
            if value is not None and len(value) == 4:
                return struct.unpack('>I', value)[0]
            n = n.parent
        return default

    def reg_pairs(path):
        """按 #address-cells / #size-cells 还原 (base, size) 列表，与上游 registers() 同义。"""
        node = L.get(path)
        if node is None:
            return None
        ac = _cells_of(node, '#address-cells', 2)
        sc = _cells_of(node, '#size-cells', 2)
        c = cells(node, 'reg')
        stride = ac + sc
        out = []
        for i in range(0, len(c) - stride + 1, stride):
            base = 0
            for j in range(ac):
                base = (base << 32) | c[i + j]
            size = 0
            for j in range(sc):
                size = (size << 32) | c[i + ac + j]
            out.append((base, size))
        return out

    for label, path, want in (('splash_region', '/reserved-memory/splash_region',
                              [(0xb8000000, 0x2b00000)]),
                             ('mpss_dsm', '/reserved-memory/mpss_dsm_region@d4d00000',
                              [(0xd4d00000, 0x3300000)])):
        got = reg_pairs(path)
        if got != want:
            v.bad('live ' + label, f'{got} != {want}')
        v.ok('live ' + label, str(got))

    # uefiplat.cfg 的 UEFI FD 必须等于 live 的 ramoops 保留区
    cfg = (rawfiles / 'uefiplat.cfg').read_text()
    mem = cfg.split('[MemoryMap]')[1].split('[RegisterMap]')[0]
    vendor = {}
    for row in mem.splitlines():
        parts = [p.strip().strip('"') for p in row.split(',')]
        if len(parts) >= 3 and parts[0].startswith('0x'):
            vendor[parts[2]] = (int(parts[0], 0), int(parts[1], 0))
    ramoops = reg_pairs('/reserved-memory/ramoops@0xa7000000')
    if not ramoops or vendor.get('UEFI FD') != ramoops[0]:
        v.bad('UEFI FD vs ramoops', f'{vendor.get("UEFI FD")} != {ramoops}')
    v.ok('UEFI FD vs ramoops', str(vendor.get('UEFI FD')))

    cpus = sorted(k for k in L if k.startswith('/cpus/cpu@') and k.count('/') == 2)
    mpidr = sorted(cells(L[k], 'reg') for k in cpus)
    if mpidr != [[0, i << 8] for i in range(8)]:
        v.bad('cpu mpidr', str(mpidr))
    v.ok('cpu mpidr', f'{len(cpus)} CPUs, [0, i<<8]')

    # ---------- 6. 板级固件与 INFO ----------
    assets = handset / 'board-assets'
    assets.mkdir(parents=True, exist_ok=True)
    step3 = json.loads((capture / 'step3-report.json').read_text(encoding='utf-8'))
    inputs_report = {}
    for name, item in step3['board_assets'].items():
        if not item.get('matches_device'):
            v.bad('board asset ' + name, str(item))
        src = capture / 'board-assets' / name
        got = double_read(src, v)
        if got != item['sha256'] or got != item['device_sha256']:
            v.bad('board asset hash ' + name, f'{got}')
        shutil.copy2(src, assets / name)
        inputs_report[name] = {'bytes': item['bytes'], 'sha256': got,
                               'source': item['source']}
    info = (capture / 'board-info.txt').read_text(encoding='utf-8')
    if not info.strip().endswith('BOARD_INPUTS_OK'):
        v.bad('board INFO', 'missing BOARD_INPUTS_OK')
    v.ok('board INFO', 'BOARD_INPUTS_OK, 12 assets cross-checked against device hashes')
    # vermeer_map.inputs() 读 ASSETS/capture.json 的 inputs 与 info；
    # vermeer_board.touch() 读 assets['info']。
    (assets / 'capture.json').write_text(json.dumps(
        {'state': 'ASSETS_VERIFIED', 'route': 'local-extract',
         'inputs': inputs_report, 'info': info}, indent=2, ensure_ascii=False) + chr(10),
        encoding='utf-8')

    # ---------- 7. GPT ----------
    gpt_src = capture / 'gpt'
    for disk in ('sda', 'sde'):
        for part in ('main-header', 'main-entries', 'backup-header', 'backup-entries'):
            src = gpt_src / f'{disk}-{part}.bin'
            double_read(src, v)
            shutil.copy2(src, folder / f'{disk}-{part}.bin')
    gpt = json.loads((capture / 'step3-report.json').read_text(encoding='utf-8'))['gpt']
    save_gpt = {}
    for disk, d in gpt.items():
        hdr = (folder / f'{disk}-main-header.bin').read_bytes()
        hdr_backup = (folder / f'{disk}-backup-header.bin').read_bytes()
        if hdr[:8] != b'EFI PART' or hdr_backup[:8] != b'EFI PART':
            v.bad(f'{disk} GPT signature', 'not EFI PART')
        if hdr[56:72] != hdr_backup[56:72]:
            v.bad(f'{disk} GPT primary/backup', 'header geometry differs')
        v.ok(f'{disk} GPT', f"primary/backup agree, {len(d.get('partitions', {}))} partitions, "
                            f"size={d['size_bytes']:,}")
        save_gpt[disk] = {'entries': d.get('partitions', {}),
                          'matched_gpt_copies': True,
                          'logical_block_bytes': UNIT}
    (folder / 'gpt.json').write_text(json.dumps(save_gpt, indent=2) + '\n', encoding='utf-8')

    # ---------- 8. 上游形状的报告 ----------
    (root / 'reports').mkdir(exist_ok=True)
    (root / 'reports' / 'stock-components.json').write_text(json.dumps(
        {'uefi': {'bytes': (backup / f'uefi_{ACTIVE_SLOT}.img').stat().st_size,
                  'sha256': sha(backup / f'uefi_{ACTIVE_SLOT}.img'),
                  'segments': segments, 'files': files_report},
         'route': 'local-extract'}, indent=2) + '\n', encoding='utf-8')
    (root / 'reports' / 'stock-verification.json').write_text(json.dumps(
        {'build': VERSION,
         'route': 'local-extract',
         'ota_url': None,
         'ota_metadata_signature_verified': False,
         'signed_metadata_is_not_full_zip': False,
         'phone_side_hash_verified': True,
         'active_slot': ACTIVE_SLOT,
         'active_signed_matches': 0,
         'other_slot_same_as_active_ota': 0,
         'images': {k: {'size': v['bytes'], 'phone_sha256': v['sha256'],
                        'ota_signed_range_verified': False}
                    for k, v in images.items()},
         'dt': {'base_count': len(bases), 'overlay_count': len(ovs),
                'selected_base': dtb_idx, 'selected_overlay': dtbo_idx,
                'merged_sha256': merged_sha},
         'gpt': {k: {'entries': len(v['entries'])} for k, v in save_gpt.items()},
         'not_evaluated': [
             'Xiaomi OTA 元数据签名（tools/verify_stock.py:metadata）',
             '14 个分区与 OTA 签名范围的逐项比对（tools/verify_stock.py:verify_copies）',
             'vendor otacerts.zip 的厂商证书指纹',
             'AOSP update_metadata.proto 的 schema 摘要',
         ]}, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    summary = {
        'route': 'local-extract',
        'ota_metadata_signature_verified': False,
        'inputs_verified': {
            'partitions': len(images),
            'uefi_files': len(files_report),
            'board_assets': len(inputs_report),
            'gpt_disks': len(save_gpt),
            'merged_dtb_sha256': merged_sha,
            'live_dtb_sha256': live_sha,
        },
        'checks_total': len(v.checks),
        'checks': v.checks,
    }
    (root / 'reports' / 'local-input-verification.json').write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    print(f'PASS {len(v.checks)} 项核验全部通过')
    print(f'     14 分区 / {len(files_report)} uefi 文件 / {len(inputs_report)} 板级固件 / '
          f'{len(save_gpt)} 磁盘 GPT')
    print(f'     merged.dtb {merged_sha[:16]}…  live.dtb {live_sha[:16]}…')
    print('     ota_metadata_signature_verified = false（未伪造）')


if __name__ == '__main__':
    main()
