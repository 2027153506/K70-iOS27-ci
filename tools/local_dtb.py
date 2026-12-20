#!/usr/bin/env python3
"""从本机已验证的 vendor_boot / dtbo 备份重建 stock merged.dtb 并做结构自检。

上游 tools/verify_stock.merge() 用 fdtoverlay 把 vendor_boot 的第 dtb_idx 个 DTB 与
dtbo 的第 dtbo_idx 个 overlay 合并；索引来自手机 readback.json（本次没有）。
本脚本先按上游硬编码的 (2, 54) 试合并，并对结果做可离线判定的结构检查。

只读旧工程备份，输出落在新工作目录。

用法:
  python work/merge_stock_dtb.py <vendor_boot.img> <dtbo.img> <out_dir> [dtb_idx] [dtbo_idx]
"""
import hashlib
import json
import struct
import sys
from pathlib import Path

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ---------- vendor_boot / dtbo 解包（与上游 tools/verify_stock.py:92-117 相同的断言） ----------

def dtb_images(vendor):
    require(vendor[:8] == b'VNDRBOOT', 'vendor image header')
    v, page, _, _, rd = struct.unpack_from('<5I', vendor, 8)
    hs, size = struct.unpack_from('<II', vendor, 2096)
    require((v, page, hs) == (4, 4096, 2128), 'unexpected vendor boot header')
    at = page + ((rd + page - 1) // page) * page
    end = at + size
    require(end <= len(vendor), 'DTB list bounds')
    result = []
    while at < end:
        magic, n = struct.unpack_from('>II', vendor, at)
        require(magic == FDT_MAGIC and 40 <= n <= end - at, 'invalid DTB entry')
        result.append(vendor[at:at + n])
        at += n
    return result


def overlays(data):
    magic, total, header, entry, n, offset, page, v = struct.unpack_from('>8I', data)
    require((magic, header, entry, page, v) == (0xD7B7AB1E, 32, 32, 4096, 0)
            and header <= offset and offset + entry * n <= total <= len(data), 'DTBO table header')
    blobs = []
    for i in range(n):
        length, start = struct.unpack_from('>II', data, offset + entry * i)
        require(40 <= length and offset + entry * n <= start and start + length <= total
                and struct.unpack_from('>II', data, start) == (FDT_MAGIC, length),
                'invalid DTBO entry')
        blobs.append(data[start:start + length])
    return blobs


# ---------- 最小 FDT 读写 ----------

class Node:
    __slots__ = ('name', 'props', 'children', 'parent', 'phandle')

    def __init__(self, name, parent=None):
        self.name = name
        self.props = {}
        self.children = []
        self.parent = parent
        self.phandle = None

    def path(self):
        parts = []
        n = self
        while n is not None:
            parts.append(n.name)
            n = n.parent
        return '/' + '/'.join(reversed([p for p in parts if p]))

    def child(self, name):
        for c in self.children:
            if c.name == name:
                return c
        return None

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
        self.blob = blob
        magic, totalsize, off_struct, off_strings, off_rsvmap, version, last_comp, boot_cpu, size_strings, size_struct = \
            struct.unpack_from('>10I', blob, 0)
        require(magic == FDT_MAGIC and totalsize <= len(blob), 'bad FDT header')
        self.strings = blob[off_strings:off_strings + size_strings]
        self.struct = blob[off_struct:off_struct + size_struct]
        self.version = version
        self.root = self._parse()

    def _str(self, off):
        end = self.strings.index(b'\0', off)
        return self.strings[off:end].decode('utf-8', 'replace')

    def _parse(self):
        s = self.struct
        pos = 0
        root = None
        stack = []
        cur = None
        while pos < len(s):
            tag = struct.unpack_from('>I', s, pos)[0]
            pos += 4
            if tag == FDT_BEGIN_NODE:
                end = s.index(b'\0', pos)
                name = s[pos:end].decode('utf-8', 'replace')
                pos = (end + 4) & ~3
                node = Node(name, cur)
                if cur is None:
                    root = node
                else:
                    cur.children.append(node)
                stack.append(node)
                cur = node
            elif tag == FDT_END_NODE:
                stack.pop()
                cur = stack[-1] if stack else None
            elif tag == FDT_PROP:
                plen, noff = struct.unpack_from('>II', s, pos)
                pos += 8
                value = s[pos:pos + plen]
                pos = (pos + plen + 3) & ~3
                key = self._str(noff)
                cur.props[key] = value
                if key == 'phandle' and plen == 4:
                    cur.phandle = struct.unpack('>I', value)[0]
            elif tag == FDT_NOP:
                continue
            elif tag == FDT_END:
                break
            else:
                raise ValueError('unknown FDT tag %d' % tag)
        return root

    def by_phandle(self):
        return {n.phandle: n for n in self.root.walk() if n.phandle is not None}


def serialize(root, boot_cpuid=0, reserve=None):
    strings = bytearray()
    offsets = {}

    def stroff(name):
        b = name.encode('utf-8') + b'\0'
        if name in offsets:
            return offsets[name]
        off = len(strings)
        strings.extend(b)
        offsets[name] = off
        return off

    struct_buf = bytearray()

    def emit(node):
        struct_buf.extend(struct.pack('>I', FDT_BEGIN_NODE))
        struct_buf.extend(node.name.encode('utf-8') + b'\0')
        while len(struct_buf) % 4:
            struct_buf.append(0)
        for key, value in node.props.items():
            struct_buf.extend(struct.pack('>III', FDT_PROP, len(value), stroff(key)))
            struct_buf.extend(value)
            while len(struct_buf) % 4:
                struct_buf.append(0)
        for c in node.children:
            emit(c)
        struct_buf.extend(struct.pack('>I', FDT_END_NODE))

    emit(root)
    struct_buf.extend(struct.pack('>I', FDT_END))

    hdr = 40
    rsvmap = reserve or []
    rsv = bytearray()
    for addr, size in rsvmap:
        rsv.extend(struct.pack('>QQ', addr, size))
    rsv.extend(struct.pack('>QQ', 0, 0))
    off_rsvmap = hdr
    off_struct = off_rsvmap + len(rsv)
    off_strings = off_struct + len(struct_buf)
    total = off_strings + len(strings)
    head = struct.pack('>10I', FDT_MAGIC, total, off_struct, off_strings, off_rsvmap,
                       17, 16, boot_cpuid, len(strings), len(struct_buf))
    return head + bytes(rsv) + bytes(struct_buf) + bytes(strings)


def resolve(root, path):
    node = root
    for part in [p for p in path.split('/') if p]:
        node = node.child(part)
        if node is None:
            return None
    return node


def apply_overlay(base_blob, overlay_blob):
    """按 fdtoverlay 语义应用 DTBO：先解析 __fixups__，再合并 fragment。"""
    base = Fdt(base_blob)
    ov = Fdt(overlay_blob)

    # base __symbols__: 符号名 -> 节点路径 -> phandle
    symbols = {}
    symnode = base.root.child('__symbols__')
    if symnode is not None:
        for name, val in symnode.props.items():
            node = resolve(base.root, val.rstrip(b'\0').decode('utf-8', 'replace'))
            if node is not None and node.phandle is not None:
                symbols[name] = node.phandle

    # overlay __fixups__: 属性名=符号，值是一串 "<节点路径>:<属性>:<偏移>" 字符串
    fixups_applied, fixups_failed = 0, []
    fx = ov.root.child('__fixups__')
    if fx is not None:
        for symbol, val in fx.props.items():
            ph = symbols.get(symbol)
            for entry in val.split(b'\0'):
                if not entry:
                    continue
                text = entry.decode('utf-8', 'replace')
                parts = text.rsplit(':', 2)
                if len(parts) != 3:
                    fixups_failed.append([symbol, text, 'bad entry'])
                    continue
                path, prop, off = parts[0], parts[1], int(parts[2])
                node = resolve(ov.root, path)
                if node is None or prop not in node.props:
                    fixups_failed.append([symbol, text, 'node or property missing'])
                    continue
                if ph is None:
                    fixups_failed.append([symbol, text, 'symbol absent from base'])
                    continue
                buf = bytearray(node.props[prop])
                if off + 4 > len(buf):
                    fixups_failed.append([symbol, text, 'offset out of range'])
                    continue
                buf[off:off + 4] = struct.pack('>I', ph)
                node.props[prop] = bytes(buf)
                fixups_applied += 1

    # 合并时给 overlay 新增节点重新编号 phandle，避免与 base 冲突
    used = set(base.by_phandle())
    next_ph = (max(used) + 1) if used else 1
    renumbered = []

    def merge_props(dst, src, where):
        nonlocal next_ph
        for key, value in src.props.items():
            if key in ('phandle', 'linux,phandle') and len(value) == 4:
                value = struct.pack('>I', next_ph)
                next_ph += 1
                renumbered.append(where)
            dst.props[key] = value

    def merge_node(dst, src, where):
        merge_props(dst, src, where)
        for c in src.children:
            if c.name == '__overlay__':
                continue
            target = dst.ensure(c.name)
            merge_node(target, c, where + '/' + c.name)

    targets = base.by_phandle()
    applied, skipped = 0, []
    for frag in ov.root.children:
        if not frag.name.startswith('fragment'):
            continue
        overlay = frag.child('__overlay__')
        if overlay is None:
            continue
        target = frag.props.get('target')
        if target is None:
            skipped.append([frag.name, 'no target property'])
            continue
        if len(target) != 4:
            skipped.append([frag.name, 'target is not a 4-byte phandle'])
            continue
        ph = struct.unpack('>I', target)[0]
        node = targets.get(ph)
        if node is None:
            skipped.append([frag.name, 'phandle %d not found' % ph])
            continue
        merge_node(node, overlay, node.path())
        applied += 1
    return serialize(base.root), applied, skipped, {
        'base_symbols': len(symbols),
        'fixups_applied': fixups_applied,
        'fixups_failed': fixups_failed,
        'phandles_renumbered': len(renumbered),
    }


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def cells(node, key):
    v = node.props.get(key)
    if v is None:
        return []
    return [struct.unpack_from('>I', v, i)[0] for i in range(0, len(v) - 3, 4)]


def strings(node, key):
    v = node.props.get(key)
    if v is None:
        return []
    return [p.decode('utf-8', 'replace') for p in v.split(b'\0') if p]


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    vb = Path(sys.argv[1]).read_bytes()
    dtbo = Path(sys.argv[2]).read_bytes()
    out = Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    di = int(sys.argv[4]) if len(sys.argv) > 4 else 2
    oi = int(sys.argv[5]) if len(sys.argv) > 5 else 54

    bases = dtb_images(vb)
    ovs = overlays(dtbo)
    report = {
        'vendor_boot_bytes': len(vb), 'vendor_boot_sha256': sha(vb),
        'dtbo_bytes': len(dtbo), 'dtbo_sha256': sha(dtbo),
        'base_count': len(bases), 'overlay_count': len(ovs),
        'selected_base': di, 'selected_overlay': oi,
    }
    require(di < len(bases) and oi < len(ovs), 'index out of range')
    base, overlay = bases[di], ovs[oi]
    report['base_sha256'] = sha(base)
    report['overlay_sha256'] = sha(overlay)

    merged, applied, skipped, fixinfo = apply_overlay(base, overlay)
    (out / ('base-%d.dtb' % di)).write_bytes(base)
    (out / ('overlay-%d.dtbo' % oi)).write_bytes(overlay)
    (out / 'merged.dtb').write_bytes(merged)
    report['merged_sha256'] = sha(merged)
    report['merged_bytes'] = len(merged)
    report['fragments_applied'] = applied
    report['fragments_skipped'] = skipped
    report['overlay_fixups'] = fixinfo

    tree = Fdt(merged)
    nodes = {n.path(): n for n in tree.root.walk()}
    report['node_count'] = len(nodes)

    chosen = nodes.get('/chosen')
    report['chosen_properties'] = sorted(chosen.props) if chosen else None

    reserved = {k: n for k, n in nodes.items() if k.startswith('/reserved-memory/')}
    report['reserved_memory_nodes'] = len(reserved)
    report['reserved_memory_with_reg'] = sum(1 for n in reserved.values() if 'reg' in n.props)

    def reg(path):
        n = nodes.get(path)
        if n is None or 'reg' not in n.props:
            return None
        c = cells(n, 'reg')
        return [(hex(c[i]), hex(c[i + 1])) for i in range(0, len(c) - 1, 2)]

    report['checks'] = {
        'splash_region': reg('/reserved-memory/splash_region'),
        'mpss_dsm_region': reg('/reserved-memory/mpss_dsm_region@d4d00000'),
        'ramoops': reg('/reserved-memory/ramoops@0xa7000000'),
        'memory': reg('/memory') or reg('/memory@8c0000000'),
        'model': strings(tree.root, 'model'),
        'msm_id': cells(tree.root, 'qcom,msm-id'),
        'board_id': cells(tree.root, 'qcom,board-id'),
    }
    cpu = sorted(c for k, n in nodes.items()
                 if k.startswith('/cpus/cpu@') and k.count('/') == 2
                 and n.props.get('status') != b'disabled'
                 for c in [cells(n, 'reg')] if c)
    report['checks']['cpu_mpidr'] = [[hex(x) for x in c] for c in cpu]

    touch = nodes.get('/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/goodix@0')
    if touch is not None:
        report['checks']['touch'] = {
            'compatible': strings(touch, 'compatible'),
            'status': strings(touch, 'status'),
            'reg': cells(touch, 'reg'),
            'spi-max-frequency': cells(touch, 'spi-max-frequency'),
            'interrupts': cells(touch, 'interrupts'),
            'panel-max-x': cells(touch, 'goodix,panel-max-x'),
            'panel-max-y': cells(touch, 'goodix,panel-max-y'),
            'config-name': strings(touch, 'goodix,config-name'),
            'firmware-name': strings(touch, 'goodix,firmware-name'),
        }
    else:
        report['checks']['touch'] = 'node not present at /soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/goodix@0'

    (out / 'merge-report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
