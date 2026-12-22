"""Offline regression tests for day_make_data_seed metadata preservation.

Uses an in-memory POSIX metadata filesystem so UID/GID, ACL, xattrs, flags and
symlink semantics can be tested on Windows without creating real symlinks or
changing host ownership. The real macOS build re-reads the packed APFS seed.
"""
import hashlib
import plistlib
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import day_make_data_seed as seed


class FakeStat:
    def __init__(self, node):
        if node['kind'] == 'dir':
            st_mode = stat.S_IFDIR
        elif node['kind'] == 'symlink':
            st_mode = stat.S_IFLNK
        else:
            st_mode = stat.S_IFREG
        self.st_mode = st_mode | node['mode']
        self.st_uid = node['uid']
        self.st_gid = node['gid']
        self.st_flags = node['flags']
        self.st_atime_ns = node['atime_ns']
        self.st_mtime_ns = node['mtime_ns']


class Entry:
    def __init__(self, name):
        self.name = name


class MemoryOps(seed.NativeOps):
    def __init__(self):
        self.nodes = {}

    def node(self, path):
        try:
            return self.nodes[Path(path)]
        except KeyError:
            raise FileNotFoundError(path)

    def add(self, path, kind, mode=0o755, uid=0, gid=0, flags=0, xattrs=(),
            acl='', mtime_ns=1000, data=b'', target=''):
        path = Path(path)
        if path.parent not in self.nodes and str(path.parent) != str(path):
            self.add(path.parent, 'dir')
        self.nodes[path] = dict(kind=kind, mode=mode, uid=uid, gid=gid, flags=flags,
                                xattrs=tuple(xattrs), acl=acl,
                                atime_ns=mtime_ns, mtime_ns=mtime_ns,
                                data=data, target=target)

    def scan(self, path):
        path = Path(path)
        self.node(path)
        return [Entry(p.name) for p in sorted(self.nodes)
                if p.parent == path and p != path]

    def lstat(self, path):
        return FakeStat(self.node(path))

    def lexists(self, path):
        return Path(path) in self.nodes

    def islink(self, path):
        return self.node(path)['kind'] == 'symlink'

    def mkdir(self, path):
        path = Path(path)
        if path in self.nodes:
            raise FileExistsError(path)
        self.add(path, 'dir', mode=0o700)

    def make_symlink(self, src, dst):
        src, dst = Path(src), Path(dst)
        self.add(dst, 'symlink', mode=0o777,
                 target=self.node(src)['target'])

    def copy_file_data(self, src, dst):
        src, dst = Path(src), Path(dst)
        self.add(dst, 'file', data=self.node(src)['data'])

    def read_file(self, path):
        return self.node(Path(path))['data']

    def file_sha256(self, path):
        return hashlib.sha256(self.node(Path(path))['data']).hexdigest()

    def read_meta(self, path):
        n = self.node(path)
        return seed.Metadata(n['kind'], n['mode'], n['uid'], n['gid'], n['flags'],
                             n['xattrs'], n['acl'], n['atime_ns'], n['mtime_ns'])

    def apply_meta(self, path, meta):
        n = self.node(path)
        if n['kind'] != meta.kind:
            raise RuntimeError('kind mismatch')
        # Deliberately update only this node; never traverse a symlink target.
        n.update(mode=meta.mode, uid=meta.uid, gid=meta.gid, flags=meta.flags,
                 xattrs=meta.xattrs, acl=meta.acl, atime_ns=meta.atime_ns,
                 mtime_ns=meta.mtime_ns)


class SeedMetadataSimulation(unittest.TestCase):
    def setUp(self):
        self.ops = MemoryOps()
        self.src = Path('/sim/os/private/var')
        self.dst = Path('/sim/seed')
        self.baseline_path = Path(__file__).resolve().parents[1] / 'ci-inputs/os-private-var-dirs-24A446.txt'

    def populate(self):
        ops = self.ops
        src = self.src
        ops.add(src, 'dir', mode=0o755, uid=0, gid=0, mtime_ns=100)
        ops.add(src / 'mobile', 'dir', mode=0o711, uid=501, gid=501, mtime_ns=101)
        ops.add(src / 'mobile/Library', 'dir', mode=0o711, uid=501, gid=501, mtime_ns=102)
        ops.add(src / 'mobile/Library/Preferences', 'dir', mode=0o755, uid=501, gid=501, mtime_ns=103)
        ops.add(src / 'mobile/Library/Preferences/com.apple.springboard.plist', 'file',
                mode=0o600, uid=501, gid=501, mtime_ns=104, data=b'plist-old')
        xattrs = (('com.apple.test.bin', b'\x00\xff\x10'), ('com.apple.test.text', b'hello'))
        acl = '0: user:mobile allow read,write\n1: group:staff deny delete'
        ops.add(src / 'mobile/Library/Logs', 'dir', mode=0o775, uid=501, gid=501,
                flags=0x2, xattrs=xattrs, acl=acl, mtime_ns=105)
        ops.add(src / 'mobile/Library/Logs/diag.log', 'file', mode=0o640,
                uid=501, gid=501, flags=0x4, xattrs=xattrs, acl=acl,
                mtime_ns=106, data=b'log')
        ops.add(src / 'mobile/link-to-log', 'symlink', mode=0o777, uid=501, gid=501,
                flags=0x1, xattrs=(('com.apple.symlink-xattr', b's'),),
                acl='0: user:mobile allow read', mtime_ns=107,
                target='../Library/Logs/diag.log')
        ops.add(src / 'db', 'dir', mode=0o755, uid=0, gid=0, mtime_ns=108)
        ops.add(src / 'db/lockdown', 'dir', mode=0o700, uid=213, gid=213, mtime_ns=109)
        ops.add(src / 'root', 'dir', mode=0o755, uid=0, gid=0, mtime_ns=110)
        ops.add(src / 'root/Library', 'dir', mode=0o755, uid=0, gid=0, mtime_ns=111)
        ops.add(src / 'run', 'dir', mode=0o775, uid=0, gid=1, mtime_ns=112)
        ops.add(src / 'Keychains', 'dir', mode=0o755, uid=64, gid=0, mtime_ns=113)
        ops.add(src / 'staged_system_apps', 'dir', mode=0o755, uid=0, gid=0)
        ops.add(src / 'staged_system_apps/App.app', 'file', data=b'app')
        ops.add(self.dst, 'dir', mode=0o755, uid=0, gid=0)
        return {
            '': (0o755, 0, 0),
            'mobile': (0o711, 501, 501),
            'mobile/Library': (0o711, 501, 501),
            'mobile/Library/Preferences': (0o755, 501, 501),
            'mobile/Library/Logs': (0o775, 501, 501),
            'db': (0o755, 0, 0),
            'db/lockdown': (0o700, 213, 213),
            'root': (0o755, 0, 0),
            'root/Library': (0o755, 0, 0),
            'run': (0o775, 0, 1),
            'Keychains': (0o755, 64, 0),
        }

    def test_copy_preserves_all_metadata_and_symlinks(self):
        baseline = self.populate()
        source_meta, source_hashes, excluded = seed._copy_tree(self.src, self.dst, self.ops, root=True)
        local = seed.apply_local_dirs(self.dst, source_meta, self.ops)
        seed.restore_source_dirs(self.dst, source_meta, self.ops)
        # A simulated new merged preference file with verified expected content.
        pref_rel = 'mobile/Library/Preferences/com.apple.new.plist'
        pref_obj = {'SetupDone': True, 'Version': 11}
        self.ops.add(self.dst / pref_rel, 'file', mode=0o644, uid=501, gid=501,
                     data=plistlib.dumps(pref_obj, fmt=plistlib.FMT_BINARY))
        result = seed.verify_seed_tree(self.dst, source_meta, baseline, local,
                                       {pref_rel}, set(), excluded,
                                       source_hashes=source_hashes,
                                       merged_expected={pref_rel: pref_obj}, ops=self.ops)
        self.assertEqual(result['summary']['status'], 'pass', result['summary'])
        self.assertEqual([e['path'] for e in excluded], ['staged_system_apps'])
        self.assertFalse(self.ops.lexists(self.dst / 'staged_system_apps'))
        # Source metadata retained, including xattrs, ACL, flags and UID/GID.
        for rel in ('', 'mobile', 'mobile/Library/Logs', 'mobile/Library/Logs/diag.log',
                    'mobile/link-to-log', 'db/lockdown', 'run', 'Keychains'):
            self.assertEqual(self.ops.read_meta(self.dst / rel), source_meta[rel], rel)
        # Explicit policies for locally-created dirs only.
        self.assertEqual(self.ops.read_meta(self.dst / 'mobile/tmp').uid, 501)
        self.assertEqual(self.ops.read_meta(self.dst / 'mobile/tmp').mode, 0o700)
        self.assertEqual(self.ops.read_meta(self.dst / 'containers/Data/System').mode, 0o755)
        self.assertEqual(self.ops.read_meta(self.dst / 'containers/Data/System').uid, 0)
        # Symlink metadata update never changed the target node.
        self.assertEqual(self.ops.read_meta(self.dst / 'mobile/Library/Logs/diag.log'),
                         source_meta['mobile/Library/Logs/diag.log'])

    def test_baseline_permission_mismatch_is_hard_failure(self):
        baseline = self.populate()
        source_meta, source_hashes, excluded = seed._copy_tree(self.src, self.dst, self.ops, root=True)
        local = seed.apply_local_dirs(self.dst, source_meta, self.ops)
        seed.restore_source_dirs(self.dst, source_meta, self.ops)
        # Reproduce the old root-owned Logs bug in the generated APFS tree.
        bad = self.ops.node(self.dst / 'mobile/Library/Logs')
        bad.update(mode=0o775, uid=0, gid=0)
        result = seed.verify_seed_tree(self.dst, source_meta, baseline, local,
                                       set(), set(), excluded,
                                       source_hashes=source_hashes, ops=self.ops)
        self.assertEqual(result['summary']['status'], 'fail')
        self.assertGreaterEqual(result['summary']['baseline_mismatches'], 1)
        row = next(r for r in result['rows'] if r['relative_path'] == 'mobile/Library/Logs')
        self.assertEqual(row['status'], 'FAIL')
        self.assertIn('baseline', row['reason'])

    def test_uid_gid_mode_xattr_acl_file_and_dir_checks(self):
        baseline = self.populate()
        source_meta, source_hashes, excluded = seed._copy_tree(self.src, self.dst, self.ops, root=True)
        local = seed.apply_local_dirs(self.dst, source_meta, self.ops)
        seed.restore_source_dirs(self.dst, source_meta, self.ops)
        for field, value in [('uid', 0), ('gid', 0), ('mode', 0o777),
                             ('xattrs', ()), ('acl', ''), ('flags', 0)]:
            ops = MemoryOps()
            ops.nodes = {k: dict(v) for k, v in self.ops.nodes.items()}
            ops.node(self.dst / 'mobile/Library/Logs/diag.log')[field] = value
            result = seed.verify_seed_tree(self.dst, source_meta, baseline, local,
                                           set(), set(), excluded,
                                           source_hashes=source_hashes, ops=ops)
            self.assertEqual(result['summary']['status'], 'fail', field)
            row = next(r for r in result['rows']
                       if r['relative_path'] == 'mobile/Library/Logs/diag.log')
            self.assertEqual(row['status'], 'FAIL', field)

    def test_logical_content_sha256_mismatch_is_hard_failure(self):
        baseline = self.populate()
        source_meta, source_hashes, excluded = seed._copy_tree(self.src, self.dst, self.ops, root=True)
        local = seed.apply_local_dirs(self.dst, source_meta, self.ops)
        seed.restore_source_dirs(self.dst, source_meta, self.ops)
        node = self.ops.node(self.dst / 'mobile/Library/Logs/diag.log')
        node['data'] = b'corrupted-log'
        result = seed.verify_seed_tree(self.dst, source_meta, baseline, local,
                                       set(), set(), excluded,
                                       source_hashes=source_hashes, ops=self.ops)
        self.assertEqual(result['summary']['status'], 'fail')
        self.assertGreaterEqual(result['summary']['content_mismatches'], 1)
        row = next(r for r in result['rows'] if r['relative_path'] == 'mobile/Library/Logs/diag.log')
        self.assertEqual(row['status'], 'FAIL')
        self.assertEqual(row['content_reason'], 'sha256_mismatch')

    def test_local_dir_policy_and_unexpected_path(self):
        baseline = self.populate()
        source_meta, source_hashes, excluded = seed._copy_tree(self.src, self.dst, self.ops, root=True)
        local = seed.apply_local_dirs(self.dst, source_meta, self.ops)
        seed.restore_source_dirs(self.dst, source_meta, self.ops)
        self.ops.add(self.dst / 'unexpected-root-dir', 'dir', mode=0o755, uid=0, gid=0)
        result = seed.verify_seed_tree(self.dst, source_meta, baseline, local,
                                       set(), set(), excluded,
                                       source_hashes=source_hashes, ops=self.ops)
        self.assertEqual(result['summary']['status'], 'fail')
        self.assertTrue(any(r['origin'] == 'unexpected' for r in result['rows']))

    def test_compressed_filesystem_flag_is_normalized(self):
        self.assertEqual(seed._normalize_flags(0x20), 0)
        self.assertEqual(seed._normalize_flags(0x20 | 0x8000), 0x8000)

    def test_repo_baseline_has_178_rows_and_expected_owners(self):
        rows = seed.parse_baseline(self.baseline_path)
        self.assertEqual(len(rows), 178)
        self.assertEqual(rows['mobile/Library/Logs'], (0o775, 501, 501))
        self.assertEqual(rows['Keychains'], (0o755, 64, 0))
        self.assertEqual(rows['run'], (0o775, 0, 1))
        self.assertEqual(rows['db/lockdown'], (0o700, 213, 213))
        self.assertNotIn('containers', rows)
        self.assertNotIn('mobile/tmp', rows)


if __name__ == '__main__':
    unittest.main()
