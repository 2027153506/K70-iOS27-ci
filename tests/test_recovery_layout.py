"""Synthetic GPT pairs. No real partition contents or Android connection required."""
from pathlib import Path
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import recovery_gpt as layout


class LayoutChecks(unittest.TestCase):
    def pair(self, bad='', broken=''):
        last = layout.SECTORS['sdb'] // 8 - 1
        blocks = {}
        for label, here, other, at in [('main', 1, last, 2), ('backup', last, 1, last - 1)]:
            h = bytearray(layout.UNIT)
            table = bytearray(layout.UNIT)
            for i, name in enumerate(('first', 'second')):
                base = i * 128
                table[base] = 1
                table[base + 16] = i + 1
                start, end = 10 + 100 * i, 109 + 100 * i
                if i and bad == 'overlap':
                    start -= 1
                if i and bad == 'overrun':
                    end = last
                if i and bad == 'duplicate':
                    name = 'first'
                if i and label == 'backup' and bad == 'diverge':
                    name = 'third'
                struct.pack_into('<QQ', table, base + 32, start, end)
                data = name.encode('utf-16-le')
                table[base + 56:base + 56 + len(data)] = data
            if label == 'backup' and bad == 'in_partition':
                at = 140
            if label == 'main' and bad == 'wrong_primary':
                at = 10
            struct.pack_into('<8sIIII4Q16sQIII', h, 0, b'EFI PART', 0x10000, 92, 0, 0,
                             here, other, 10, last - 10, bytes([4]) * 16, at, 32, 128,
                             zlib.crc32(table))
            struct.pack_into('<I', h, 16, zlib.crc32(h[:92]))
            if broken == label + '.header':
                h[73] ^= 1
            if broken == label + '.entries':
                table[0] ^= 1
            blocks[here] = bytes(h)
            blocks[at] = bytes(table)
        return blocks

    def verify(self, **params):
        blocks = self.pair(**params)
        requested = []

        def read(name, start, length):
            self.assertEqual(length, 1)
            self.assertIn(start, (1, 2, 5118, 5119))
            requested.append(name)
            return blocks[start]

        result = layout.verify_disk('sdb', read)
        self.assertEqual(len(set(requested)), 4)
        return result

    def test_matching_primary_and_secondary(self):
        data = self.verify()
        self.assertEqual(data['partition_count'], 2)
        self.assertEqual(data['backup_bytes'], 4 * layout.UNIT)
        self.assertTrue(data['both_copies_match'])

    def test_crc_failure_on_either_copy(self):
        for kind in ('main.header', 'backup.header', 'main.entries', 'backup.entries'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.verify(broken=kind)

    def test_bad_geometry_or_inconsistent_pair(self):
        for kind in ('overlap', 'overrun', 'duplicate', 'diverge', 'in_partition', 'wrong_primary'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.verify(bad=kind)

    def test_default_has_no_usb_route(self):
        from unittest.mock import patch
        with patch.object(layout, 'route', side_effect=AssertionError('unexpected USB')), \
                patch.object(sys, 'argv', ['recovery_gpt.py']):
            layout.main()


if __name__ == '__main__':
    unittest.main()
