"""No live USB, download or firmware writes. Test the K70 verification boundaries."""
import bz2
from contextlib import redirect_stdout
from hashlib import sha256
import io
import lzma
from pathlib import Path
import struct
import sys
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import verify_recovery_kit as kit


class RecoveryKitChecks(unittest.TestCase):
    def test_tail(self):
        cms = b'test signature'
        note = b'signed by SignApk\0'
        length = len(note) + len(cms) + 6
        raw = (b'abcPK\x05\x06' + bytes(16) + struct.pack('<H', length) +
               note + cms + struct.pack('<HHH', len(cms) + 6, 65535, length))
        self.assertEqual(kit.signapk_footer(io.BytesIO(raw), len(raw)), (23, cms))
        for bad in [raw[:-1], raw[:-4] + bytes(4), raw.replace(b'test', b'PK\x05\x06'),
                    raw.replace(b'SignApk', b'SignApp'), raw.replace(b'PK', b'QQ')]:
            with self.assertRaises(ValueError):
                kit.signapk_footer(io.BytesIO(bad), len(bad))

    def test_compressed_operations(self):
        body = b'Vermeer' * 4100
        for kind, encode in [(0, bytes), (1, bz2.compress), (8, lzma.compress)]:
            data = encode(body)
            self.assertEqual(kit.unpack_operation(kind, data, len(body)), body)
            for damaged in [data[:-1], data + b'x']:
                with self.assertRaises((ValueError, OSError, lzma.LZMAError)):
                    kit.unpack_operation(kind, damaged, len(body))
            for n in [0, len(body) - 1, len(body) + 1, kit.MAX_OP + 1]:
                with self.assertRaises(ValueError):
                    kit.unpack_operation(kind, data, n)
        with self.assertRaises(ValueError):
            kit.unpack_operation(4, body, len(body))

    def test_partition_tail_must_be_zero(self):
        payload = b'test image'
        h = sha256(payload)
        for n in (0, 1, 2097183):
            size = len(payload) + n
            digest = sha256(payload + bytes(n)).hexdigest()
            span = kit.verify_boot_span(h, len(payload), size, digest)
            self.assertEqual(span['zero_tail_bytes'], n)
            self.assertEqual(h.hexdigest(), sha256(payload).hexdigest())
        with self.assertRaises(ValueError):
            kit.verify_boot_span(h, len(payload), len(payload) + 1, sha256(payload + b'X').hexdigest())
        with self.assertRaises(ValueError):
            kit.verify_boot_span(h, len(payload), len(payload) - 1, h.hexdigest())

    def example(self):
        src, raw, ops = bytearray(), bytearray(), []
        for i, (code, encode) in enumerate([(8, lzma.compress), (1, bz2.compress), (0, bytes)] * 3):
            block = bytes([i + 11]) * 4096
            raw.extend(block)
            data = encode(block)
            ops.append(Row(type=code, data_length=len(data), data_offset=len(src),
                           src_extents=[], dst_extents=[Row(start_block=i, num_blocks=1)],
                           data_sha256_hash=sha256(data).digest()))
            src.extend(data)
        p = Row(partition_name='sample', operations=ops,
                new_partition_info=Row(size=len(raw), hash=sha256(raw).digest()))
        return src, Row(partitions=[p], block_size=4096, signatures_offset=len(src))

    def replay(self, src, manifest):
        whole, signed = sha256(), sha256(b'prefix')
        with patch.object(kit, 'load', return_value={'images': {}}), redirect_stdout(io.StringIO()):
            values = kit.reconstruct(io.BytesIO(src), manifest, whole, signed, 2)
        self.assertEqual(whole.digest(), sha256(src).digest())
        self.assertEqual(signed.digest(), sha256(b'prefix' + src).digest())
        return values

    def test_ordered_reconstruction(self):
        src, m = self.example()
        result = self.replay(src, m)['sample']
        self.assertEqual(result['bytes'], 9 * 4096)
        self.assertEqual(result['operations'], 9)
        self.assertEqual(result['sha256'], m.partitions[0].new_partition_info.hash.hex())

    def test_reject_ambiguous_or_tampered_layout(self):
        cases = ('truncated', 'body', 'digest', 'read_from_old_os', 'gap', 'offset',
                 'extra_extent', 'size', 'wrong_end', 'duplicate', 'operation_type')
        for mode in cases:
            with self.subTest(mode=mode):
                src, m = self.example()
                p = m.partitions[0]
                op = p.operations[4]
                if mode == 'truncated':
                    src.pop()
                elif mode == 'body':
                    src[1] ^= 1
                elif mode == 'digest':
                    p.new_partition_info.hash = bytes(32)
                elif mode == 'read_from_old_os':
                    op.src_extents = [op.dst_extents[0]]
                elif mode == 'gap':
                    op.dst_extents[0].start_block += 1
                elif mode == 'offset':
                    op.data_offset -= 1
                elif mode == 'extra_extent':
                    op.dst_extents.append(op.dst_extents[0])
                elif mode == 'size':
                    p.new_partition_info.size -= 1
                elif mode == 'wrong_end':
                    m.signatures_offset -= 1
                elif mode == 'duplicate':
                    m.partitions.append(p)
                elif mode == 'operation_type':
                    op.type = 4
                with self.assertRaises(ValueError):
                    self.replay(src, m)

    def test_limit_before_io(self):
        for n in [-5, 0, 7]:
            with self.assertRaises(ValueError):
                kit.run(kit.OTA, n)
        for n in [-1, 0, 1 << 29]:
            with self.assertRaises(ValueError):
                kit.read_exact(io.BytesIO(b'aux'), n)


if __name__ == '__main__':
    unittest.main()
