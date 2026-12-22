#!/usr/bin/env python3
"""Create the K70 persistent APFS Data seed (DBRDISK1) from local verified OS.raw.

Read-only on build/iphone-volumes/verified/OS.raw (never modifies any sealed file).
Copies the original /private/var tree with mode, UID/GID, flags, timestamps,
extended attributes and ACLs preserved, adds the explicitly listed local runtime
directories/preferences, and verifies the actual APFS metadata before publishing.
Outputs build/vermeer-v57ap/day-bringup/ios27/vermeer-data-15gib.dbr + JSON report.
"""
import argparse
import ctypes
import errno
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIXNU = ROOT / 'src/UniXNU'
UNIXNU_IOS = ROOT / 'src/UniXNU-ios'
OS_RAW = ROOT / 'build/iphone-volumes/verified/OS.raw'
OUT_DIR = ROOT / 'build/vermeer-v57ap/day-bringup/ios27'
DEFAULT_BASELINE = ROOT / 'ci-inputs/os-private-var-dirs-24A446.txt'

# Directories that exist on the original OS /private/var and are copied above.
# Baseline rows are authoritative for every one of them; no blanket root chmod
# or chown is allowed for these originals.
# The entries below are only for paths absent from the original OS volume and
# created locally for the seed. Each one has an explicit expected owner/mode.
LOCAL_DIR_POLICY = {
    'keybags': (0, 0, 0o755),
    'keybags/backup': (0, 0, 0o755),
    'mobile/tmp': (501, 501, 0o700),
    'containers': (0, 0, 0o755),
    'containers/Bundle': (0, 0, 0o755),
    'containers/Data': (0, 0, 0o755),
    'containers/Data/System': (0, 0, 0o755),
    'containers/Shared': (0, 0, 0o755),
    'containers/Shared/SystemGroup': (0, 0, 0o755),
    'containers/Temp': (0, 0, 0o755),
}
LOCAL_PREF_HOME = {'mobile': (501, 501), 'root': (0, 0)}
EXCLUDED_SOURCE_NAMES = frozenset({'staged_system_apps'})
ACL_TYPE_EXTENDED = 0x00000100
UF_COMPRESSED = 0x00000020


@dataclass(frozen=True)
class Metadata:
    kind: str
    mode: int
    uid: int
    gid: int
    flags: int
    xattrs: tuple
    acl: str
    atime_ns: int
    mtime_ns: int


def _normalize_flags(flags: int) -> int:
    # POSIX copy materializes transparently compressed files as normal data;
    # UF_COMPRESSED is a filesystem representation bit, not a user flag.
    return int(flags) & ~UF_COMPRESSED


def _kind_from_mode(mode: int) -> str:
    if stat.S_ISLNK(mode):
        return 'symlink'
    if stat.S_ISDIR(mode):
        return 'dir'
    if stat.S_ISREG(mode):
        return 'file'
    raise RuntimeError(f'unsupported file type mode={oct(mode)}')


class _MacAcl:
    """Small ctypes wrapper around Darwin acl(3); never follows a symlink."""

    _api = None

    @classmethod
    def api(cls):
        if cls._api is not None:
            return cls._api
        if sys.platform != 'darwin':
            cls._api = False
            return cls._api
        lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
        lib.acl_get_file.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.acl_get_file.restype = ctypes.c_void_p
        lib.acl_get_link_np.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.acl_get_link_np.restype = ctypes.c_void_p
        lib.acl_set_file.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
        lib.acl_set_file.restype = ctypes.c_int
        lib.acl_set_link_np.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
        lib.acl_set_link_np.restype = ctypes.c_int
        lib.acl_to_text.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ssize_t)]
        lib.acl_to_text.restype = ctypes.c_void_p
        lib.acl_from_text.argtypes = [ctypes.c_char_p]
        lib.acl_from_text.restype = ctypes.c_void_p
        lib.acl_free.argtypes = [ctypes.c_void_p]
        lib.acl_free.restype = ctypes.c_int
        cls._api = lib
        return lib

    @classmethod
    def get(cls, path: Path, kind: str) -> str:
        lib = cls.api()
        if not lib:
            return ''
        name = os.fsencode(str(path))
        fn = lib.acl_get_link_np if kind == 'symlink' else lib.acl_get_file
        ctypes.set_errno(0)
        acl = fn(name, ACL_TYPE_EXTENDED)
        if not acl:
            err = ctypes.get_errno()
            if err in (0, errno.ENOENT, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL):
                return ''
            raise OSError(err, os.strerror(err), str(path))
        try:
            n = ctypes.c_ssize_t(0)
            ctypes.set_errno(0)
            text = lib.acl_to_text(acl, ctypes.byref(n))
            if not text:
                return ''
            try:
                return ctypes.string_at(text, n.value).decode('utf-8', 'replace').strip()
            finally:
                lib.acl_free(text)
        finally:
            lib.acl_free(acl)

    @classmethod
    def set(cls, path: Path, kind: str, text: str) -> None:
        if not text.strip():
            return
        lib = cls.api()
        if not lib:
            raise RuntimeError('setting ACLs requires macOS')
        ctypes.set_errno(0)
        acl = lib.acl_from_text(text.encode('utf-8'))
        if not acl:
            err = ctypes.get_errno()
            raise OSError(err or errno.EINVAL, 'acl_from_text failed', str(path))
        try:
            fn = lib.acl_set_link_np if kind == 'symlink' else lib.acl_set_file
            ctypes.set_errno(0)
            if fn(os.fsencode(str(path)), ACL_TYPE_EXTENDED, acl) != 0:
                err = ctypes.get_errno()
                raise OSError(err, os.strerror(err), str(path))
        finally:
            lib.acl_free(acl)


class NativeOps:
    """POSIX metadata operations used by the real build (macOS APFS)."""

    def scan(self, path: Path):
        with os.scandir(path) as it:
            entries = sorted(it, key=lambda e: e.name)
        return entries

    def lstat(self, path: Path):
        return os.lstat(path)

    def lexists(self, path: Path) -> bool:
        return os.path.lexists(path)

    def islink(self, path: Path) -> bool:
        return os.path.islink(path)

    def mkdir(self, path: Path) -> None:
        os.mkdir(path, 0o700)

    def make_symlink(self, src: Path, dst: Path) -> None:
        os.symlink(os.readlink(src), dst)

    def copy_file_data(self, src: Path, dst: Path) -> None:
        with src.open('rb') as fs, dst.open('xb') as fd:
            shutil.copyfileobj(fs, fd, length=1024 * 1024)

    def read_file(self, path: Path) -> bytes:
        return path.read_bytes()

    def file_sha256(self, path: Path) -> str:
        h = hashlib.sha256()
        with path.open('rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
        return h.hexdigest()

    def kind(self, path: Path, st=None) -> str:
        st = st or self.lstat(path)
        return _kind_from_mode(st.st_mode)

    def read_meta(self, path: Path) -> Metadata:
        st = self.lstat(path)
        kind = _kind_from_mode(st.st_mode)
        xattrs = []
        if hasattr(os, 'listxattr'):
            try:
                names = os.listxattr(path, follow_symlinks=False)
            except TypeError:
                if kind == 'symlink':
                    # Never fall back to the target; symlink xattrs are not
                    # exposed by older Darwin Python bindings.
                    names = []
                else:
                    names = os.listxattr(path)
            except OSError as exc:
                if kind == 'symlink' and exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL):
                    names = []
                else:
                    raise
            # ACLs are copied/verified through acl(3); do not double-copy the
            # protected com.apple.system.Security backing attribute.
            names = [name for name in names if str(name) != 'com.apple.system.Security']
            for name in sorted(names):
                try:
                    value = os.getxattr(path, name, follow_symlinks=False)
                except TypeError:
                    if kind == 'symlink':
                        raise RuntimeError(f'getxattr follow_symlinks unsupported for symlink: {path}')
                    value = os.getxattr(path, name)
                xattrs.append((str(name), bytes(value)))
        return Metadata(
            kind=kind,
            mode=stat.S_IMODE(st.st_mode),
            uid=st.st_uid,
            gid=st.st_gid,
            flags=_normalize_flags(getattr(st, 'st_flags', 0)),
            xattrs=tuple(xattrs),
            acl=_MacAcl.get(path, kind),
            atime_ns=st.st_atime_ns,
            mtime_ns=st.st_mtime_ns,
        )

    @staticmethod
    def _chown(path: Path, kind: str, uid: int, gid: int) -> None:
        if kind == 'symlink':
            if hasattr(os, 'lchown'):
                os.lchown(path, uid, gid)
                return
            os.chown(path, uid, gid, follow_symlinks=False)
        else:
            # The caller already verified lstat kind; avoid follow_symlinks
            # keyword incompatibilities on older Darwin Python builds.
            os.chown(path, uid, gid)

    @staticmethod
    def _set_xattrs(path: Path, kind: str, xattrs) -> None:
        if not xattrs:
            return
        if not hasattr(os, 'setxattr'):
            raise RuntimeError('extended attributes require macOS/Linux setxattr')
        for name, value in xattrs:
            try:
                os.setxattr(path, name, value, follow_symlinks=False)
            except TypeError:
                if kind == 'symlink':
                    raise RuntimeError(f'setxattr follow_symlinks unsupported for symlink: {path}')
                os.setxattr(path, name, value)
            except OSError as exc:
                if kind == 'symlink' and exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL):
                    continue
                raise

    @staticmethod
    def _set_mode(path: Path, kind: str, mode: int) -> None:
        if kind != 'symlink':
            os.chmod(path, mode)
            return
        if mode == 0o777:
            try:
                os.chmod(path, mode, follow_symlinks=False)
            except TypeError:
                return
            except (NotImplementedError, OSError) as exc:
                if isinstance(exc, OSError) and exc.errno not in (
                        errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.EPERM):
                    raise

    @staticmethod
    def _set_flags(path: Path, kind: str, flags: int) -> None:
        if flags == 0 and not hasattr(os, 'lchflags'):
            return
        if kind == 'symlink' and hasattr(os, 'lchflags'):
            os.lchflags(path, flags)
        elif hasattr(os, 'chflags'):
            try:
                os.chflags(path, flags, follow_symlinks=False)
            except TypeError:
                if kind == 'symlink':
                    if flags:
                        raise RuntimeError(f'chflags follow_symlinks unsupported for symlink: {path}')
                    return
                os.chflags(path, flags)

    @staticmethod
    def _set_times(path: Path, kind: str, atime_ns: int, mtime_ns: int) -> None:
        if kind != 'symlink':
            os.utime(path, ns=(atime_ns, mtime_ns))
            return
        try:
            os.utime(path, ns=(atime_ns, mtime_ns), follow_symlinks=False)
        except (TypeError, NotImplementedError):
            return

    def apply_meta(self, path: Path, meta: Metadata) -> None:
        # Refuse to modify through a symlink.
        actual_kind = self.kind(path)
        if actual_kind != meta.kind:
            raise RuntimeError(f'kind mismatch applying metadata to {path}: {actual_kind} != {meta.kind}')
        self._chown(path, meta.kind, meta.uid, meta.gid)
        self._set_xattrs(path, meta.kind, meta.xattrs)
        _MacAcl.set(path, meta.kind, meta.acl)
        self._set_mode(path, meta.kind, meta.mode)
        self._set_flags(path, meta.kind, meta.flags)
        self._set_times(path, meta.kind, meta.atime_ns, meta.mtime_ns)

    def ensure_safe_parent(self, root: Path, rel: str) -> Path:
        """Create/check parent components below root without traversing symlinks."""
        cur = root
        parts = [p for p in rel.split('/') if p]
        for part in parts[:-1]:
            cur = cur / part
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                os.mkdir(cur, 0o700)
                st = os.lstat(cur)
            if not stat.S_ISDIR(st.st_mode):
                raise RuntimeError(f'non-directory/symlink in local seed path: {cur}')
        return root / rel


NATIVE_OPS = NativeOps()


def parse_baseline(path: Path) -> dict:
    """Parse the factory /private/var directory mode/uid/gid table."""
    if not path.is_file():
        raise RuntimeError(f'missing OS directory baseline: {path}')
    rows = {}
    for lineno, raw in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not raw.strip():
            continue
        m = re.match(r'^([0-7]{4}) (\d+):(\d+) (/.+)$', raw)
        if not m:
            raise RuntimeError(f'{path}:{lineno}: malformed baseline row')
        mode, uid, gid = int(m.group(1), 8), int(m.group(2)), int(m.group(3))
        full = m.group(4)
        if full == '/private/var':
            rel = ''
        elif full.startswith('/private/var/'):
            rel = full[len('/private/var/'):]
        else:
            raise RuntimeError(f'{path}:{lineno}: path outside /private/var: {full}')
        if rel in rows:
            raise RuntimeError(f'{path}:{lineno}: duplicate baseline path {full}')
        rows[rel] = (mode, uid, gid)
    if not rows:
        raise RuntimeError(f'empty baseline: {path}')
    return rows


def _norm_acl(text: str) -> str:
    return '\n'.join(line.strip() for line in (text or '').splitlines() if line.strip())


def meta_compare(expected: Metadata, actual: Metadata, check_mtime: bool = True) -> dict:
    """Compare every metadata dimension; return per-field match flags."""
    match = {
        'kind': expected.kind == actual.kind,
        'mode': expected.mode == actual.mode,
        'owner': (expected.uid, expected.gid) == (actual.uid, actual.gid),
        'flags': expected.flags == actual.flags,
        'xattrs': expected.xattrs == actual.xattrs,
        'acl': _norm_acl(expected.acl) == _norm_acl(actual.acl),
        'mtime': True if not check_mtime else expected.mtime_ns == actual.mtime_ns,
    }
    return match


def _copy_tree(src_dir: Path, dst_dir: Path, ops: NativeOps, root: bool = False,
               source_meta: dict = None, excluded: list = None, rel_prefix: str = '',
               source_hashes: dict = None):
    if source_meta is None:
        source_meta = {}
    if source_hashes is None:
        source_hashes = {}
    if excluded is None:
        excluded = []
    if not root:
        ops.mkdir(dst_dir)
    src_meta = ops.read_meta(src_dir)
    source_meta[rel_prefix] = src_meta
    for entry in ops.scan(src_dir):
        name = entry.name
        src = src_dir / name
        rel = f'{rel_prefix}/{name}' if rel_prefix else name
        if rel_prefix == '' and name in EXCLUDED_SOURCE_NAMES:
            excluded.append({'path': rel, 'reason': 'explicitly excluded local staged apps'})
            continue
        st = ops.lstat(src)
        kind = _kind_from_mode(st.st_mode)
        dst = dst_dir / name
        if ops.lexists(dst):
            raise RuntimeError(f'refusing to overwrite seed path: {dst}')
        if kind == 'symlink':
            ops.make_symlink(src, dst)
            meta = ops.read_meta(src)
            ops.apply_meta(dst, meta)
            source_meta[rel] = meta
        elif kind == 'dir':
            _copy_tree(src, dst, ops, root=False, source_meta=source_meta,
                       excluded=excluded, rel_prefix=rel, source_hashes=source_hashes)
        elif kind == 'file':
            meta = ops.read_meta(src)
            # Hash logical (decompressed) content before copying; transparent
            # APFS compression is verified by content, not by file-system bits.
            source_hashes[rel] = ops.file_sha256(src)
            ops.copy_file_data(src, dst)
            ops.apply_meta(dst, meta)
            source_meta[rel] = meta
        else:
            raise RuntimeError(f'unsupported source entry: {src} ({kind})')
    # Apply directory metadata only after its children have been created.
    ops.apply_meta(dst_dir, src_meta)
    return source_meta, source_hashes, excluded


def restore_source_dirs(dest_root: Path, source_meta: dict, ops: NativeOps = NATIVE_OPS) -> None:
    """Restoring directory mtimes after creating local children/preferences."""
    for rel, meta in sorted(source_meta.items(), key=lambda kv: kv[0].count('/'), reverse=True):
        if meta.kind != 'dir':
            continue
        path = dest_root if rel == '' else dest_root / rel
        ops.apply_meta(path, meta)


def _safe_join(root: Path, rel: str, ops: NativeOps = NATIVE_OPS) -> Path:
    if not rel or rel.startswith('/') or any(p in ('', '.', '..') for p in rel.split('/')):
        raise RuntimeError(f'unsafe relative seed path: {rel!r}')
    cur = root
    for part in rel.split('/'):
        cur = cur / part
        if ops.lexists(cur) and ops.islink(cur):
            raise RuntimeError(f'symlink in seed path: {cur}')
    return root / rel


def apply_local_dirs(data_mount: Path, source_meta: dict, ops: NativeOps) -> dict:
    created = {}
    for rel, (uid, gid, mode) in LOCAL_DIR_POLICY.items():
        if rel in source_meta:
            continue  # original OS entry wins; never overwrite factory metadata
        path = _safe_join(data_mount, rel, ops)
        if not ops.lexists(path):
            ops.mkdir(path)
        elif ops.kind(path) != 'dir':
            raise RuntimeError(f'local dir path is not a directory: {path}')
        # New local directories have no source metadata. Give them the explicit
        # policy values; timestamps are current and not used for regression.
        now = time.time_ns()
        meta = Metadata('dir', mode, uid, gid, 0, (), '', now, now)
        ops.apply_meta(path, meta)
        created[rel] = meta
    return created


def merge(mount: Path, home: str, name: str, values: dict, ops: NativeOps = NATIVE_OPS) -> dict:
    rel_dir = f'{home}/Library/Preferences'
    path = mount / rel_dir / (name + '.plist')
    if not path.parent.exists() or path.parent.is_symlink():
        raise RuntimeError(f'preference directory missing or unsafe: {path.parent}')
    existed = path.exists() or path.is_symlink()
    if existed and path.is_symlink():
        raise RuntimeError(f'refusing symlink preference path: {path}')
    prior_meta = ops.read_meta(path) if existed else None
    content = plistlib.loads(path.read_bytes()) if existed else {}
    content.update(values)
    blob = plistlib.dumps(content, fmt=plistlib.FMT_BINARY)
    if existed:
        with path.open('r+b') as f:
            f.seek(0)
            f.write(blob)
            f.truncate()
        # Content changed, but source metadata (including owner/ACL/xattr) stays.
        # Keep the original owner/mode/xattr/ACL/flags and only renew mtime.
        current = ops.read_meta(path)
        ops.apply_meta(path, Metadata(
            current.kind, current.mode, prior_meta.uid, prior_meta.gid,
            prior_meta.flags, prior_meta.xattrs, prior_meta.acl,
            current.atime_ns, current.mtime_ns))
        return {'rel': f'{rel_dir}/{name}.plist', 'created': False, 'expected': content}
    uid, gid = LOCAL_PREF_HOME[home]
    now = __import__('time').time_ns()
    meta = Metadata('file', 0o644, uid, gid, 0, (), '', now, now)
    with path.open('xb') as f:
        f.write(blob)
    ops.apply_meta(path, meta)
    return {'rel': f'{rel_dir}/{name}.plist', 'created': True, 'expected': content}


def build_expected(source_meta: dict, local_dirs: dict, merged_created: set, merged_existing: set):
    expected = {}
    for rel, meta in source_meta.items():
        expected[rel] = {
            'meta': meta,
            'origin': 'source',
            'check_mtime': rel not in merged_existing,
        }
    for rel, meta in local_dirs.items():
        expected.setdefault(rel, {'meta': meta, 'origin': 'local_dir', 'check_mtime': False})
    # New preference files are created at merge time; they are expected local files.
    for rel in sorted(merged_created):
        expected[rel] = {
            'meta': Metadata('file', 0o644, 501 if rel.startswith('mobile/') else 0,
                             501 if rel.startswith('mobile/') else 0, 0, (), '', 0, 0),
            'origin': 'merged_new',
            'check_mtime': False,
        }
    return expected


def collect_actual(root: Path, ops: NativeOps) -> dict:
    actual = {}

    def walk(path: Path, rel: str):
        meta = ops.read_meta(path)
        if rel in actual:
            raise RuntimeError(f'duplicate actual path {rel}')
        actual[rel] = meta
        if meta.kind == 'dir':
            for entry in ops.scan(path):
                child_rel = f'{rel}/{entry.name}' if rel else entry.name
                walk(path / entry.name, child_rel)

    walk(root, '')
    return actual


def verify_seed_tree(dest_root: Path, source_meta: dict, baseline: dict, local_dirs: dict,
                     merged_created: set, merged_existing: set, excluded: list,
                     source_hashes: dict = None, merged_expected: dict = None,
                     ops: NativeOps = NATIVE_OPS) -> dict:
    """Read the actual mounted APFS tree and return a complete audit + failures."""
    expected = build_expected(source_meta, local_dirs, merged_created, merged_existing)
    actual = collect_actual(dest_root, ops)
    source_hashes = source_hashes or {}
    merged_expected = merged_expected or {}
    excluded_rels = {row['path'] for row in excluded}
    rows = []
    failures = []
    content_failures = []
    content_checked = 0
    merged_checked = 0
    keys = sorted(set(expected) | set(actual) | set(baseline) | excluded_rels,
                  key=lambda x: (x != '', x.split('/')))
    for rel in keys:
        exp = expected.get(rel)
        act = actual.get(rel)
        base = baseline.get(rel)
        if rel in excluded_rels and exp is None:
            rows.append({
                'relative_path': rel, 'origin': 'excluded', 'kind_expected': '-',
                'kind_actual': act.kind if act else '-',
                'expected_mode': '', 'expected_uid': '', 'expected_gid': '',
                'actual_mode': f'{act.mode:04o}' if act else '',
                'actual_uid': act.uid if act else '', 'actual_gid': act.gid if act else '',
                'match_kind': '-', 'match_mode': '-', 'match_owner': '-',
                'match_flags': '-', 'match_xattrs': '-', 'match_acl': '-', 'match_mtime': '-',
                'baseline_mode': '', 'baseline_uid': '', 'baseline_gid': '',
                'baseline_match': '-', 'status': 'EXCLUDED_SKIP',
                'reason': 'explicit local staged apps exclusion',
            })
            continue
        if exp is None:
            rows.append({
                'relative_path': rel, 'origin': 'unexpected', 'kind_expected': '-',
                'kind_actual': act.kind if act else '-',
                'expected_mode': '', 'expected_uid': '', 'expected_gid': '',
                'actual_mode': f'{act.mode:04o}' if act else '',
                'actual_uid': act.uid if act else '', 'actual_gid': act.gid if act else '',
                'match_kind': False, 'match_mode': False, 'match_owner': False,
                'match_flags': False, 'match_xattrs': False, 'match_acl': False,
                'match_mtime': False,
                'baseline_mode': f'{base[0]:04o}' if base else '',
                'baseline_uid': base[1] if base else '', 'baseline_gid': base[2] if base else '',
                'baseline_match': False,
                'status': 'FAIL', 'reason': 'unexpected path in generated seed',
            })
            failures.append(f'unexpected path: {rel}')
            continue
        emeta = exp['meta']
        if act is None:
            rows.append({
                'relative_path': rel, 'origin': exp['origin'],
                'kind_expected': emeta.kind, 'kind_actual': '-',
                'expected_mode': f'{emeta.mode:04o}', 'expected_uid': emeta.uid,
                'expected_gid': emeta.gid, 'actual_mode': '', 'actual_uid': '',
                'actual_gid': '', 'match_kind': False, 'match_mode': False,
                'match_owner': False, 'match_flags': False, 'match_xattrs': False,
                'match_acl': False, 'match_mtime': False,
                'baseline_mode': f'{base[0]:04o}' if base else '',
                'baseline_uid': base[1] if base else '', 'baseline_gid': base[2] if base else '',
                'baseline_match': False,
                'status': 'FAIL', 'reason': 'missing path in generated seed',
            })
            failures.append(f'missing path: {rel}')
            continue
        m = meta_compare(emeta, act, check_mtime=exp['check_mtime'])
        base_ok = True
        if base is not None:
            base_ok = (act.kind == 'dir' and act.mode == base[0] and
                       act.uid == base[1] and act.gid == base[2])
            if not base_ok:
                failures.append(
                    f'baseline permission mismatch: {rel}: expected {base[0]:04o} {base[1]}:{base[2]}, '
                    f'got {act.mode:04o} {act.uid}:{act.gid}')
        bad_fields = [k for k, ok in m.items() if not ok]
        if base is not None and not base_ok:
            bad_fields.append('baseline')

        content_match = '-'
        content_reason = ''
        source_sha = ''
        actual_sha = ''
        if act.kind == 'file':
            actual_path = dest_root if rel == '' else dest_root / rel
            if rel in merged_expected:
                content_checked += 1
                merged_checked += 1
                try:
                    obj = plistlib.loads(ops.read_file(actual_path))
                    content_match = (obj == merged_expected[rel])
                    actual_sha = ops.file_sha256(actual_path)
                    source_sha = 'plist-expected'
                    content_reason = 'plist_semantic' if content_match else 'plist_semantic_mismatch'
                except Exception as exc:
                    content_match = False
                    content_reason = 'plist_parse_error:' + repr(exc)
            elif rel in source_hashes:
                content_checked += 1
                source_sha = source_hashes[rel]
                actual_sha = ops.file_sha256(actual_path)
                content_match = (source_sha == actual_sha)
                content_reason = 'sha256' if content_match else 'sha256_mismatch'
            elif exp['origin'] == 'merged_new':
                content_match = False
                content_reason = 'missing_expected_plist'
            else:
                content_match = False
                content_reason = 'missing_source_content_hash'
            if content_match is not True:
                bad_fields.append('content')
                content_failures.append(f'{rel}: {content_reason}')
                failures.append(f'{rel}: content({content_reason})')
        status = 'PASS' if not bad_fields else 'FAIL'
        if status == 'FAIL' and 'content' not in bad_fields:
            failures.append(f'{rel}: ' + ','.join(bad_fields))
        rows.append({
            'relative_path': rel, 'origin': exp['origin'],
            'kind_expected': emeta.kind, 'kind_actual': act.kind,
            'expected_mode': f'{emeta.mode:04o}', 'expected_uid': emeta.uid,
            'expected_gid': emeta.gid, 'actual_mode': f'{act.mode:04o}',
            'actual_uid': act.uid, 'actual_gid': act.gid,
            'match_kind': m['kind'], 'match_mode': m['mode'], 'match_owner': m['owner'],
            'match_flags': m['flags'], 'match_xattrs': m['xattrs'], 'match_acl': m['acl'],
            'match_mtime': '-' if not exp['check_mtime'] else m['mtime'],
            'source_content_sha256': source_sha, 'actual_content_sha256': actual_sha,
            'content_match': content_match, 'content_reason': content_reason,
            'baseline_mode': f'{base[0]:04o}' if base else '',
            'baseline_uid': base[1] if base else '', 'baseline_gid': base[2] if base else '',
            'baseline_match': base_ok if base is not None else '-',
            'status': status, 'reason': '' if status == 'PASS' else ','.join(bad_fields),
        })
    # Baseline row whose path did not appear above (e.g. source missing and not local)
    seen = {r['relative_path'] for r in rows}
    for rel, (mode, uid, gid) in baseline.items():
        if rel in seen:
            continue
        rows.append({
            'relative_path': rel, 'origin': 'baseline_only', 'kind_expected': 'dir',
            'kind_actual': '-', 'expected_mode': f'{mode:04o}', 'expected_uid': uid,
            'expected_gid': gid, 'actual_mode': '', 'actual_uid': '', 'actual_gid': '',
            'match_kind': False, 'match_mode': False, 'match_owner': False,
            'match_flags': False, 'match_xattrs': False, 'match_acl': False,
            'match_mtime': False, 'baseline_mode': f'{mode:04o}', 'baseline_uid': uid,
            'baseline_gid': gid, 'baseline_match': False, 'status': 'FAIL',
            'reason': 'baseline directory missing',
        })
        failures.append(f'baseline directory missing: {rel}')
    summary = {
        'status': 'pass' if not failures else 'fail',
        'rows': len(rows),
        'source_entries': len(source_meta),
        'actual_entries': len(actual),
        'baseline_rows': len(baseline),
        'baseline_mismatches': sum(1 for r in rows if r['baseline_match'] is False and r['baseline_mode'] != ''),
        'metadata_mismatches': sum(1 for r in rows if r['status'] == 'FAIL'),
        'excluded_rows': sum(1 for r in rows if r['status'] == 'EXCLUDED_SKIP'),
        'xattr_entries': sum(len(m.xattrs) for m in actual.values()),
        'acl_entries': sum(1 for m in actual.values() if _norm_acl(m.acl)),
        'source_content_files': len(source_hashes),
        'expected_content_files': len(source_hashes) + sum(1 for r in merged_expected if r not in source_hashes),
        'content_checked_files': content_checked,
        'merged_content_checked': merged_checked,
        'content_mismatches': len(content_failures),
        'content_failures': content_failures,
        'failures': failures,
    }
    return {'summary': summary, 'rows': rows}


def write_metadata_report(out_dir: Path, stem: str, result: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    cols = ['relative_path', 'origin', 'kind_expected', 'kind_actual', 'expected_mode',
            'expected_uid', 'expected_gid', 'actual_mode', 'actual_uid', 'actual_gid',
            'match_kind', 'match_mode', 'match_owner', 'match_flags', 'match_xattrs',
            'match_acl', 'match_mtime', 'source_content_sha256', 'actual_content_sha256',
            'content_match', 'content_reason', 'baseline_mode', 'baseline_uid', 'baseline_gid',
            'baseline_match', 'status', 'reason']
    tsv = out_dir / f'{stem}.tsv'
    with tsv.open('w', encoding='utf-8', newline='') as f:
        f.write('\t'.join(cols) + '\n')
        for row in result['rows']:
            f.write('\t'.join(str(row.get(c, '')).replace('\t', ' ').replace('\n', ' ')
                              for c in cols) + '\n')
    diffs = out_dir / f'{stem}.diff.tsv'
    with diffs.open('w', encoding='utf-8', newline='') as f:
        f.write('\t'.join(cols) + '\n')
        for row in result['rows']:
            if row['status'] != 'PASS':
                f.write('\t'.join(str(row.get(c, '')).replace('\t', ' ').replace('\n', ' ')
                                  for c in cols) + '\n')
    summary = dict(result['summary'])
    summary['table'] = str(tsv.relative_to(ROOT))
    summary['diff_table'] = str(diffs.relative_to(ROOT))
    (out_dir / f'{stem}.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n',
                                          encoding='utf-8')
    return summary


def attach_data_raw_readonly(image: Path, mount_parent: Path = None):
    attached = plistlib.loads(subprocess.check_output([
        'hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage',
        '-readonly', '-owners', 'on', '-nobrowse', '-noverify', '-noautofsck',
        '-plist', str(image),
    ]))
    ents = attached.get('system-entities', [])
    dev = ents[0].get('dev-entry') if ents else None
    mount = Path(next((e['mount-point'] for e in ents if e.get('mount-point')), ''))
    if not dev or not mount.is_dir() or not (mount / 'mobile').is_dir():
        if dev:
            subprocess.run(['hdiutil', 'detach', dev, '-force'], capture_output=True)
        raise RuntimeError(f'could not mount generated seed {image}: {attached}')
    return dev, mount


def unpack_packed(blob: bytes, raw_path: Path, packed_ramdisk) -> None:
    logical, extents = packed_ramdisk.regions(blob)
    with raw_path.open('wb') as f:
        f.truncate(logical)
        for offset, data in extents:
            f.seek(offset)
            f.write(data)


def attach_os_readonly(image: Path, mount: Path):
    attached = plistlib.loads(subprocess.check_output([
        'hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage',
        '-readonly', '-owners', 'on', '-nobrowse', '-noverify', '-noautofsck',
        '-plist', str(image),
    ]))
    entities = attached.get('system-entities', [])
    whole = next((e['dev-entry'] for e in entities if re.fullmatch(r'/dev/disk\d+', e.get('dev-entry', ''))), None)
    if not whole and entities:
        whole = entities[0]['dev-entry']
    if not whole:
        raise SystemExit(f'{image}: hdiutil attach returned no device: {entities}')
    actual_mount = None
    for entry in entities:
        mp = entry.get('mount-point')
        if mp and (Path(mp) / 'sbin/launchd').is_file():
            actual_mount = Path(mp)
            break
    if not actual_mount or not (actual_mount / 'private/var').is_dir():
        subprocess.run(['hdiutil', 'detach', whole, '-force'], capture_output=True)
        raise SystemExit(f'{image}: mounted volume at {actual_mount} is not an IPSW OS volume: {entities}')
    return whole, actual_mount


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    # 本机适配：上游默认 30 GiB 是给 48 GiB unixnu 的；本机只有 32 GiB，
    # 必须由 local_machine.data_capacity_gib() 给出定值，不接受默认值。
    parser.add_argument('--gib', type=int, default=None,
                        help='Logical APFS Data volume size in GiB; must come from tools/local_machine.py on this host')
    parser.add_argument('--skip-setup', action='store_true', default=True)
    parser.add_argument('--baseline', type=Path, default=DEFAULT_BASELINE,
                        help='factory /private/var directory baseline table')
    parser.add_argument('--reuse', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.reuse:
        raise SystemExit('--reuse is disabled: a fresh Data seed must be generated and metadata-verified')
    if args.gib is None:
        import local_machine
        args.gib = local_machine.data_capacity_gib()
    import local_machine
    local_machine.require_data_fits(args.gib * (1024 ** 3))
    baseline = parse_baseline(args.baseline)

    sys.path.insert(0, str(UNIXNU_IOS / 'scripts'))
    sys.path.insert(0, str(UNIXNU / 'drivers/DarwinBoot/Test'))
    from unixnu.runtime import seed_uuid
    import packed_ramdisk

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_dbr = OUT_DIR / f'vermeer-data-{args.gib}gib.dbr'
    out_json = OUT_DIR / f'vermeer-data-{args.gib}gib.json'
    stem = f'vermeer-data-{args.gib}gib.metadata'
    build = '24A446'

    assert OS_RAW.is_file(), f'missing verified OS.raw: {OS_RAW}'
    with tempfile.TemporaryDirectory(prefix='k70-data-seed-', dir=OUT_DIR) as td:
        work = Path(td)
        os_dev, os_mount = attach_os_readonly(OS_RAW, work / 'os-mount')
        source_meta = {}
        source_hashes = {}
        excluded = []
        local_dirs = {}
        merged_created = set()
        merged_existing = set()
        merged_expected = {}
        try:
            raw = work / 'seed.cdr'
            subprocess.run([
                'hdiutil', 'create', '-size', '64m', '-layout', 'NONE',
                '-fs', 'APFS', '-volname', 'Data', '-type', 'UDTO', str(raw),
            ], check=True)
            attached = plistlib.loads(subprocess.check_output([
                'hdiutil', 'attach', '-nobrowse', '-owners', 'on',
                '-plist', str(raw),
            ]))
            data_dev = attached['system-entities'][0]['dev-entry']
            data_mount = Path(next(e['mount-point'] for e in attached['system-entities'] if e.get('mount-point')))
            # 0o077 umask (needed for host output files) must not leak into APFS;
            # final metadata is restored explicitly from the source.
            prior_umask = os.umask(0o022)
            try:
                var_src = os_mount / 'private/var'
                _copy_tree(var_src, data_mount, NATIVE_OPS, root=True,
                           source_meta=source_meta, excluded=excluded,
                           source_hashes=source_hashes)
                local_dirs = apply_local_dirs(data_mount, source_meta, NATIVE_OPS)
                if args.skip_setup:
                    merged = [
                        merge(data_mount, 'mobile', 'com.apple.purplebuddy', dict(
                            SetupDone=True, SetupFinishedAllSteps=True, SetupVersion=11, daemonizeNeedsToRun=False)),
                        merge(data_mount, 'mobile', 'com.apple.purplebuddy.notbackedup', {name: False for name in (
                            'ShouldRunDiagnosticsMiniBuddy', 'ShouldRunHSA2MiniBuddy', 'ShouldRunKeychainSyncMiniBuddy',
                            'ShouldRunMesaMiniBuddy', 'ShouldRunPaymentMiniBuddy', 'ShouldRunStandardMiniBuddy',
                            'SilentICDPUpgrade')}),
                        merge(data_mount, 'mobile', 'com.apple.managedconfiguration.notbackedup', dict(
                            LockdownActivationIndicatesCloudConfigurationAvailable=False)),
                        merge(data_mount, 'mobile', 'com.apple.springboard', dict(
                            BKNoWatchdogs=True, FBLaunchWatchdogExceptions={'com.apple.purplebuddy': 100.0},
                            MCForceShowCloudConfigurationUI=False,
                            SBDisableAutoDim=True, SBDontDimOrLockOnAC=True, SBDisableIdleSleep=True)),
                        merge(data_mount, 'mobile', 'com.apple.migration', dict(
                            LastSystemVersion=build,
                            DMUserDataDisposition=dict(SyntheticDidUpgrade=False, buildVersion=build))),
                    ]
                    for home in ('root', 'mobile'):
                        for name in ('backboardd', '.GlobalPreferences'):
                            merged.append(merge(data_mount, home, name, dict(
                                CAEnableDeepFramebuffer=False,
                                CAEnableFramebufferCompression=False,
                                CAEnableIOSurfaceCompression=False)))
                    for item in merged:
                        (merged_created if item['created'] else merged_existing).add(item['rel'])
                        merged_expected[item['rel']] = item['expected']
                # Creating local dirs/prefs changes parent directory mtimes;
                # restore every original directory's metadata before validation.
                restore_source_dirs(data_mount, source_meta, NATIVE_OPS)
                initial = verify_seed_tree(data_mount, source_meta, baseline, local_dirs,
                                           merged_created, merged_existing, excluded,
                                           source_hashes=source_hashes, merged_expected=merged_expected)
                initial_summary = write_metadata_report(OUT_DIR, stem, initial)
                print('METADATA', json.dumps(initial_summary, ensure_ascii=False), flush=True)
                if initial_summary['status'] != 'pass':
                    raise RuntimeError('seed metadata verification failed: ' + '; '.join(initial_summary['failures'][:20]))
            finally:
                os.umask(prior_umask)
                subprocess.run(['hdiutil', 'detach', data_dev], check=True)
        finally:
            subprocess.run(['hdiutil', 'detach', os_dev], check=True)

        base = work / 'base.dbr'
        packed_ramdisk.pack(raw, base)
        target_bytes = args.gib * (1024 ** 3)
        base_blob = base.read_bytes()
        _, extents = packed_ramdisk.regions(base_blob)
        grow_raw = work / 'grow.raw'
        with grow_raw.open('wb') as handle:
            handle.truncate(target_bytes)
            for offset, data in extents:
                handle.seek(offset)
                handle.write(data)
        attached_str = subprocess.check_output([
            'hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage',
            '-nomount', '-nobrowse', str(grow_raw),
        ], text=True)
        store_dev = re.match(r'(/dev/disk\d+)', attached_str).group(1).split('/')[-1]
        try:
            listing = plistlib.loads(subprocess.check_output(['diskutil', 'apfs', 'list', '-plist']))
            container = None
            for entry in listing['Containers']:
                if any(s['DeviceIdentifier'] == store_dev for s in entry.get('PhysicalStores', [])):
                    container = entry['ContainerReference']
            if not container:
                raise SystemExit('No APFS container found on attached seed')
            subprocess.run(['diskutil', 'apfs', 'resizeContainer', container, '0'], check=True)
        finally:
            subprocess.run(['hdiutil', 'detach', store_dev, '-force'], capture_output=True)
        assert grow_raw.open('rb').read(4096)[32:36] == b'NXSB', 'APFS superblock missing after resize'
        candidate = work / 'data.dbr'
        meta = packed_ramdisk.pack(grow_raw, candidate)

        # Re-read the actual packed artifact by unpacking it, mounting it read-only
        # with owners, and comparing the APFS metadata against the source snapshot.
        verify_raw = work / 'verify-final.raw'
        unpack_packed(candidate.read_bytes(), verify_raw, packed_ramdisk)
        vdev, vmount = attach_data_raw_readonly(verify_raw, work / 'verify-mount')
        try:
            final = verify_seed_tree(vmount, source_meta, baseline, local_dirs,
                                     merged_created, merged_existing, excluded,
                                     source_hashes=source_hashes, merged_expected=merged_expected)
            final_summary = write_metadata_report(OUT_DIR, stem + '.final', final)
            print('FINAL-METADATA', json.dumps(final_summary, ensure_ascii=False), flush=True)
            if final_summary['status'] != 'pass':
                raise RuntimeError('final seed metadata verification failed: ' + '; '.join(final_summary['failures'][:20]))
        finally:
            subprocess.run(['hdiutil', 'detach', vdev], check=True)
        candidate.replace(out_dbr)

    vol_uuid = seed_uuid(UNIXNU, out_dbr)
    final_sha = out_dbr.read_bytes()
    encoded_sha = hashlib.sha256(final_sha).hexdigest()
    if len(final_sha) != meta['encoded_bytes'] or encoded_sha != meta['encoded_sha256']:
        raise RuntimeError('published seed digest differs from packed metadata')
    result = {
        'output': str(out_dbr.relative_to(ROOT)),
        'reused': False,
        'logical_bytes': meta['bytes'],
        'encoded_bytes': meta['encoded_bytes'],
        'encoded_sha256': encoded_sha,
        'volume_uuid': vol_uuid,
        'build': build,
        'skip_setup': bool(args.skip_setup),
        'metadata_baseline': str(args.baseline.relative_to(ROOT)) if args.baseline.is_relative_to(ROOT) else str(args.baseline),
        'metadata_initial': initial_summary,
        'metadata_final': final_summary,
        'metadata_verified': final_summary['status'] == 'pass',
        'excluded_source_paths': excluded,
    }
    out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
