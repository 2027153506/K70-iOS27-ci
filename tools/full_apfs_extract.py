#!/usr/bin/env python3
"""Read-only pure-Python APFS file/directory extractor for verified OS.raw (no disk attach/mount)."""
import ctypes
import hashlib
import os
import stat
import struct
import sys
import zlib
from pathlib import Path

PAGE = 4096
ID_MASK = 0x0FFFFFFFFFFFFFFF


def fletcher64_ok(b: bytes) -> bool:
    if len(b) != PAGE:
        return False
    m = 0xFFFFFFFF
    lo = 0
    hi = 0
    for (w,) in struct.iter_unpack('<I', b[8:]):
        lo = (lo + w) % m
        hi = (hi + lo) % m
    a = m - (lo + hi) % m
    expected = ((m - (lo + a) % m) << 32) | a
    return expected == struct.unpack_from('<Q', b, 0)[0]


def libcompression_decode(src: bytes, dst_len: int, algo: int) -> bytes:
    lib = ctypes.CDLL('/usr/lib/libcompression.dylib')
    fn = lib.compression_decode_buffer
    fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    fn.restype = ctypes.c_size_t
    out = ctypes.create_string_buffer(dst_len + 64)
    got = fn(out, dst_len + 64, src, len(src), None, algo)
    if got != dst_len:
        raise RuntimeError(f'libcompression algo=0x{algo:x} decoded {got}, expected {dst_len}')
    return out.raw[:got]


class ApfsReader:
    def __init__(self, image_path: Path):
        self.path = image_path
        self.fp = image_path.open('rb')
        self.size = image_path.stat().st_size
        nx = self.block(0)
        assert fletcher64_ok(nx) and nx[32:36] == b'NXSB', 'not APFS container'
        xid = struct.unpack_from('<Q', nx, 16)[0]
        base = struct.unpack_from('<Q', nx, 112)[0]
        num = struct.unpack_from('<I', nx, 104)[0]
        index = struct.unpack_from('<I', nx, 136)[0]
        cp = self.block(base + (index + 1) % num)
        assert fletcher64_ok(cp) and struct.unpack_from('<Q', cp, 16)[0] == xid, 'bad checkpoint'
        vol_id = struct.unpack_from('<Q', cp, 184)[0]
        nx_omap = self._omap_root(struct.unpack_from('<Q', cp, 160)[0])
        vol_addr, _ = self._omap_lookup(nx_omap, vol_id, xid)
        vol = self.block(vol_addr)
        assert fletcher64_ok(vol) and vol[32:36] == b'APSB', 'bad volume superblock'
        self.vol_name = vol[704:960].split(b'\x00', 1)[0].decode('utf-8', 'replace')
        self.xid = xid
        self.fs_omap = self._omap_root(struct.unpack_from('<Q', vol, 128)[0])
        self.fs_root = struct.unpack_from('<Q', vol, 136)[0]

    def close(self):
        self.fp.close()

    def block(self, addr: int) -> bytes:
        self.fp.seek(addr * PAGE)
        b = self.fp.read(PAGE)
        assert len(b) == PAGE, f'short read at block {addr}'
        return b

    @staticmethod
    def _parse_node(b: bytes, is_omap: bool):
        flags, level = struct.unpack_from('<HH', b, 32)
        n = struct.unpack_from('<I', b, 36)
        n = n[0]
        toc_off, toc_len = struct.unpack_from('<HH', b, 40)
        base = 56 + toc_off + toc_len
        end = PAGE - (40 if (flags & 1) else 0)
        if not (flags & 16):
            assert fletcher64_ok(b), 'bad btree checksum'
        return flags, level, n, base, end

    @staticmethod
    def _pair(b: bytes, flags: int, level: int, base: int, end: int, i: int):
        if flags & 4:
            koff, voff = struct.unpack_from('<HH', b, 56 + i * 4)
            kn = 16
            vn = 8 if level > 0 else 16
        else:
            koff, kn, voff, vn = struct.unpack_from('<HHHH', b, 56 + i * 8)
        k = base + koff
        v = end - voff
        return b[k:k + kn], b[v:v + vn]

    def _omap_root(self, addr: int) -> int:
        h = self.block(addr)
        assert fletcher64_ok(h), 'bad omap'
        return struct.unpack_from('<Q', h, 48)[0]

    def _omap_lookup(self, tree: int, oid: int, xid: int):
        while True:
            b = self.block(tree)
            flags, level, n, base, end = self._parse_node(b, True)
            pos = -1
            for i in range(n):
                k, _ = self._pair(b, flags, level, base, end, i)
                k_oid, k_xid = struct.unpack_from('<QQ', k, 0)
                if k_oid > oid or (k_oid == oid and k_xid > xid):
                    break
                pos = i
            assert pos >= 0, f'omap miss oid={oid}'
            k, v = self._pair(b, flags, level, base, end, pos)
            if level > 0:
                tree = struct.unpack_from('<Q', v, 0)[0]
                continue
            ov_flags, _ov_size, ov_paddr = struct.unpack_from('<IIQ', v, 0)
            return ov_paddr, ov_flags

    def _collect_records(self, oid: int, target_id: int, out: list):
        phys, _ = self._omap_lookup(self.fs_omap, oid, self.xid)
        b = self.block(phys)
        flags, level, n, base, end = self._parse_node(b, False)
        for i in range(n):
            k, v = self._pair(b, flags, level, base, end, i)
            k0 = struct.unpack_from('<Q', k, 0)[0]
            kid = k0 & ID_MASK
            if kid > target_id:
                break
            if level > 0:
                if i + 1 < n:
                    nk, _ = self._pair(b, flags, level, base, end, i + 1)
                    if (struct.unpack_from('<Q', nk, 0)[0] & ID_MASK) < target_id:
                        continue
                child = struct.unpack_from('<Q', v, 0)[0]
                if flags & 8:
                    child += self.fs_root
                self._collect_records(child, target_id, out)
            elif kid == target_id:
                out.append((k0 >> 60, k, v))

    def records(self, obj_id: int):
        out = []
        self._collect_records(self.fs_root, obj_id, out)
        return out

    def list_dir(self, dir_id: int):
        entries = {}
        for kind, k, v in self.records(dir_id):
            if kind == 9:
                name_len = struct.unpack_from('<I', k, 8)[0] & 0x3FF
                name = k[12:12 + name_len - 1].decode('utf-8')
                file_id = struct.unpack_from('<Q', v, 0)[0]
                ftype = struct.unpack_from('<H', v, 16)[0] & 0xF
                entries[name] = (file_id, ftype)
        return entries

    def resolve(self, path: str):
        oid = 2
        ftype = 4
        parts = [p for p in path.strip('/').split('/') if p]
        for part in parts:
            assert ftype == 4, f'not a directory while resolving {path} at {part}'
            entries = self.list_dir(oid)
            if part not in entries:
                raise FileNotFoundError(f'{path} (missing {part})')
            oid, ftype = entries[part]
        return oid, ftype

    def _read_extents(self, obj_id: int, expected_len: int) -> bytes:
        recs = self.records(obj_id)
        extents = []
        for kind, k, v in recs:
            if kind == 8:
                logical = struct.unpack_from('<Q', k, 8)[0]
                len_flags, phys, _crypto = struct.unpack_from('<QQQ', v, 0)
                length = len_flags & 0x00FFFFFFFFFFFFFF
                extents.append((logical, length, phys))
        extents.sort()
        out = bytearray(expected_len)
        for logical, length, phys in extents:
            if logical >= expected_len:
                break
            nblocks = length // PAGE
            if phys == 0:
                continue  # sparse zeros
            self.fp.seek(phys * PAGE)
            chunk = self.fp.read(nblocks * PAGE)
            take = min(len(chunk), expected_len - logical)
            out[logical:logical + take] = chunk[:take]
        return bytes(out)

    @staticmethod
    def _inode_info(recs):
        for kind, _k, v in recs:
            if kind == 3:
                mode = struct.unpack_from('<H', v, 80)[0]
                private_id = struct.unpack_from('<Q', v, 8)[0]
                xf_num = struct.unpack_from('<H', v, 92)[0]
                at = 96 + 4 * xf_num
                size = 0
                for i in range(xf_num):
                    xk = v[96 + 4 * i]
                    xs = struct.unpack_from('<H', v, 98 + 4 * i)[0]
                    if xk == 8:  # DSTREAM
                        size = struct.unpack_from('<Q', v, at)[0]
                    at += (xs + 7) & ~7
                return mode, private_id, size
        raise RuntimeError('inode record missing')

    def _xattrs(self, recs):
        res = {}
        for kind, k, v in recs:
            if kind == 4:
                nlen = struct.unpack_from('<H', k, 8)[0]
                name = k[10:10 + nlen - 1].decode('utf-8', 'replace')
                xflags, xlen = struct.unpack_from('<HH', v, 0)
                if xflags & 2:  # inline
                    res[name] = v[4:4 + xlen]
                elif xflags & 1:  # dstream
                    x_obj_id = struct.unpack_from('<Q', v, 4)[0]
                    x_size = struct.unpack_from('<Q', v, 12)[0]
                    res[name] = self._read_extents(x_obj_id, x_size)
        return res

    @staticmethod
    def _inflate_rsrc_zlib(fork: bytes, uncomp_size: int) -> bytes:
        data_off, map_off, data_len, _map_len = struct.unpack_from('>IIII', fork, 0)
        body = fork[data_off + 4:data_off + 4 + struct.unpack_from('>I', fork, data_off)[0]]
        count = struct.unpack_from('<I', body, 0)[0]
        out = bytearray()
        for i in range(count):
            pos, sz = struct.unpack_from('<II', body, 4 + i * 8)
            part = body[pos:pos + sz]
            if part[0] == 0xFF:
                out.extend(part[1:])
            else:
                out.extend(zlib.decompress(part))
        assert len(out) == uncomp_size, f'zlib rsrc size {len(out)} != {uncomp_size}'
        return bytes(out)

    @staticmethod
    def _inflate_rsrc_lzfse(fork: bytes, uncomp_size: int) -> bytes:
        # Type 12: array of uint32 LE offsets starting at offset 0 (first entry is table end = 4*(n+1))
        first = struct.unpack_from('<I', fork, 0)[0]
        n = first // 4 - 1
        offs = struct.unpack_from(f'<{n + 1}I', fork, 0)
        out = bytearray()
        rem = uncomp_size
        for i in range(n):
            part = fork[offs[i]:offs[i + 1]]
            want = min(65536, rem)
            if part[0] == 0xFF:
                out.extend(part[1:1 + want])
            else:
                out.extend(libcompression_decode(part, want, 0x801))
            rem -= want
        assert len(out) == uncomp_size, f'lzfse rsrc size {len(out)} != {uncomp_size}'
        return bytes(out)

    @staticmethod
    def _inflate_rsrc_lzvn(fork: bytes, uncomp_size: int) -> bytes:
        first = struct.unpack_from('<I', fork, 0)[0]
        n = first // 4 - 1
        offs = struct.unpack_from(f'<{n + 1}I', fork, 0)
        out = bytearray()
        rem = uncomp_size
        for i in range(n):
            part = fork[offs[i]:offs[i + 1]]
            want = min(65536, rem)
            if part[0] == 0x06:
                out.extend(part[1:1 + want])
            else:
                out.extend(libcompression_decode(part, want, 0x900))
            rem -= want
        assert len(out) == uncomp_size, f'lzvn rsrc size {len(out)} != {uncomp_size}'
        return bytes(out)

    def read_file(self, oid: int):
        recs = self.records(oid)
        mode, private_id, size = self._inode_info(recs)
        xattrs = self._xattrs(recs)
        if 'com.apple.decmpfs' in xattrs:
            hdr = xattrs['com.apple.decmpfs']
            assert hdr[:4] == b'fpmc', f'bad decmpfs magic {hdr[:4]!r}'
            ctype, uncomp_size = struct.unpack_from('<IQ', hdr, 4)
            payload = hdr[16:]
            if ctype == 3:
                data = payload[1:] if payload[0] == 0xFF else zlib.decompress(payload)
            elif ctype == 4:
                data = self._inflate_rsrc_zlib(xattrs['com.apple.ResourceFork'], uncomp_size)
            elif ctype == 7:
                data = payload[1:] if payload[0] == 0x06 else libcompression_decode(payload, uncomp_size, 0x900)
            elif ctype == 8:
                data = self._inflate_rsrc_lzvn(xattrs['com.apple.ResourceFork'], uncomp_size)
            elif ctype == 9:
                data = payload[1:] if payload[0] == 0xCC else libcompression_decode(payload, uncomp_size, 0x702)
            elif ctype == 11:
                data = payload[1:] if payload[0] == 0xFF else libcompression_decode(payload, uncomp_size, 0x801)
            elif ctype == 12:
                data = self._inflate_rsrc_lzfse(xattrs['com.apple.ResourceFork'], uncomp_size)
            else:
                raise RuntimeError(f'unsupported decmpfs type {ctype}')
            assert len(data) == uncomp_size, f'decmpfs len {len(data)} != {uncomp_size}'
            return mode, data
        if size == 0:
            return mode, b''
        return mode, self._read_extents(private_id, size)

    def read_symlink(self, oid: int) -> str:
        xattrs = self._xattrs(self.records(oid))
        raw = xattrs['com.apple.fs.symlink']
        return raw.rstrip(b'\x00').decode('utf-8')

    def extract_path(self, apfs_path: str, dest: Path):
        oid, ftype = self.resolve(apfs_path)
        self._extract_node(oid, ftype, dest)

    def _extract_node(self, oid: int, ftype: int, dest: Path):
        if ftype == 8:  # regular file
            mode, data = self.read_file(oid)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            os.chmod(dest, stat.S_IMODE(mode) & 0o755)
        elif ftype == 10:  # symlink
            target = self.read_symlink(oid)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() or dest.is_symlink():
                dest.unlink()
            os.symlink(target, dest)
        elif ftype == 4:  # directory
            dest.mkdir(parents=True, exist_ok=True)
            for name, (child_id, child_type) in sorted(self.list_dir(oid).items()):
                self._extract_node(child_id, child_type, dest / name)
        else:
            raise RuntimeError(f'unsupported APFS ftype {ftype} for {dest}')


def main():
    os.umask(0o077)
    if len(sys.argv) < 4 or len(sys.argv) % 2 != 0:
        raise SystemExit('Usage: full_apfs_extract.py <OS.raw> <apfs_path> <dest_path> [...]')
    img = Path(sys.argv[1]).resolve()
    reader = ApfsReader(img)
    try:
        print(f'APFS volume: {reader.vol_name} xid={reader.xid}')
        for i in range(2, len(sys.argv), 2):
            apfs_path, dest = sys.argv[i], Path(sys.argv[i + 1]).resolve()
            reader.extract_path(apfs_path, dest)
            if dest.is_file():
                h = hashlib.sha256(dest.read_bytes()).hexdigest()
                print(f'extracted file {apfs_path} -> {dest} ({dest.stat().st_size} B, sha256={h[:16]}...)')
            else:
                cnt = sum(1 for p in dest.rglob('*') if p.is_file() or p.is_symlink())
                print(f'extracted dir  {apfs_path} -> {dest} ({cnt} entries)')
    finally:
        reader.close()


if __name__ == '__main__':
    main()
