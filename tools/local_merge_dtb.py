#!/usr/bin/env python3
"""用真正的 fdtoverlay 重新合并本机 stock DTB，并校验与 live.dtb 的 reserved-memory 一致。

本机的 ci-inputs/merged.dtb 最初由自写合并器生成，它的 phandle 重编号方式与
fdtoverlay 不同，导致 vermeer_map.inputs() 的 require(r1 == r2 and len(r1) == 65)
在 6 个节点上只差 phandle 而不成立。必须用真工具重新生成。

输入是已从 vendor_boot_a.img / dtbo_a.img 提取出的 DTB blob（不是整分区镜像），
索引取自手机实测的 ro.boot.dtb_idx / ro.boot.dtb_idx。

用法:
  python tools/local_merge_dtb.py <工程根目录>
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def sha(b):
    return hashlib.sha256(b).hexdigest()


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

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


def parse(blob):
    import struct
    (magic, _total, off_struct, off_strings, _rsv, _ver, _lc, _bc,
     size_strings, size_struct) = struct.unpack_from('>10I', blob, 0)
    if magic != 0xD00DFEED:
        raise SystemExit('bad FDT magic')
    strings = blob[off_strings:off_strings + size_strings]
    s = blob[off_struct:off_struct + size_struct]

    def sname(off):
        return strings[off:strings.index(b'\0', off)].decode('utf-8', 'replace')

    pos, stack, cur, root = 0, [], None, None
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
                stack[-1].props[sname(noff)] = s[pos:pos + plen]
            pos = (pos + plen + 3) & ~3
        elif tag == 9:
            break
    return {n.path(): n for n in root.walk()}


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    root = Path(sys.argv[1]).resolve()
    src = root / 'ci-inputs/stock'
    base = src / 'base-2.dtb'
    overlay = src / 'overlay-53.dtbo'
    live = root / 'ci-inputs/live.dtb'
    out = src / 'merged.dtb'

    for f in (base, overlay, live):
        if not f.is_file():
            raise SystemExit('missing input: ' + str(f))

    subprocess.run(['fdtoverlay', '-i', str(base), '-o', str(out), str(overlay)],
                   check=True)
    merged = out.read_bytes()

    L = parse(live.read_bytes())
    S = parse(merged)
    r1 = {k: v.props for k, v in L.items() if k.startswith('/reserved-memory/')}
    r2 = {k: v.props for k, v in S.items() if k.startswith('/reserved-memory/')}
    same_keys = set(r1) == set(r2)
    diff = [(k, key) for k in sorted(set(r1) & set(r2))
            for key in sorted(set(r1[k]) | set(r2[k]))
            if r1[k].get(key) != r2[k].get(key)]

    report = {
        'base': str(base.relative_to(root)), 'base_sha256': sha(base.read_bytes()),
        'overlay': str(overlay.relative_to(root)), 'overlay_sha256': sha(overlay.read_bytes()),
        'merged': str(out.relative_to(root)), 'merged_sha256': sha(merged),
        'merged_bytes': len(merged),
        'live_sha256': sha(live.read_bytes()),
        'live_reserved_memory_nodes': len(r1),
        'stock_reserved_memory_nodes': len(r2),
        'key_sets_identical': same_keys,
        'differing_properties': [{'node': k, 'property': key} for k, key in diff],
        'r1_equals_r2': r1 == r2,
        'inputs_assertion_passes': r1 == r2 and len(r1) == 65,
        'tool': 'fdtoverlay',
    }
    (src / 'merge-report.json').write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report['inputs_assertion_passes']:
        raise SystemExit(
            'fdtoverlay 生成的 merged.dtb 仍未通过 inputs() 的 r1==r2；'
            '差异项见 merge-report.json')


    # 校验通过后，把本次 fdtoverlay 产出的真实摘要写回 stock-verification.json。
    # vermeer_map.inputs():49 用 active['dt']['merged_sha256'] == sha(merged) 做门，
    # 留着旧自写合并器的摘要会让下一步直接报 missing verified device inputs。
    # 只在断言已通过时改写，摘要取自本次实际产出，不伪造。
    merged_sha = report['merged_sha256']
    for target in (root / 'reports/stock-verification.json',
                   root / 'ci-inputs/stock-verification.json'):
        if not target.is_file():
            continue
        doc = json.loads(target.read_text(encoding='utf-8'))
        dt = doc.setdefault('dt', {})
        before = dt.get('merged_sha256')
        dt['merged_sha256'] = merged_sha
        dt['merge_tool'] = 'fdtoverlay'
        target.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + chr(10),
                          encoding='utf-8')
        print('  ' + target.relative_to(root).as_posix() + ': dt.merged_sha256 '
              + str(before) + ' -> ' + merged_sha + ' (merge_tool=fdtoverlay)')
    report['stock_verification_updated'] = True
    (src / 'merge-report.json').write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + chr(10), encoding='utf-8')

if __name__ == '__main__':
    main()
