"""Read only the K70's GPT sectors, or (by default) verify the Mac copy offline."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import zlib

from boot_snapshot import UNIT, gpt_header, sha
from bridge import PRIVATE, REPORT, atomic, locked_main, now, save, target
from transport import route
from validate import digest, require
from verify_stock import FOLDER, VERSION, load, metadata

# Sysfs capacity in 512-byte sectors. GPT addresses use 4096-byte blocks.
SECTORS = dict(sda=494739456, sdb=40960, sdc=40960, sdd=65536, sde=4710400, sdf=131072)
OUTPUT = PRIVATE / 'recovery-gpt-20261215'
RECEIPT = REPORT / 'recovery-gpt-20261215.json'
COVERAGE = REPORT / 'recovery-layout-20261215.json'
IDENTITY = ('id -u; getprop ro.product.device; getprop ro.product.model; '
            'getprop ro.build.version.incremental; getprop ro.boot.slot_suffix; '
            'getprop sys.boot_completed; getenforce; cat /proc/sys/kernel/random/boot_id')
EXPECTED = ['0', 'vermeer', '23113RKC6C', VERSION, '_b', '1', 'Enforcing']


def count_partitions(table, count, first, end):
    occupied, labels = [], set()
    for index in range(count):
        row = table[128 * index:128 * (index + 1)]
        if not any(row[:16]):
            continue
        lo, hi = struct.unpack_from('<QQ', row, 32)
        label = row[56:128].decode('utf-16-le').rstrip('\0')
        require(first <= lo <= hi <= end and label and label not in labels, 'bad descriptor')
        occupied.append((lo, hi))
        labels.add(label)
    occupied.sort()
    require(occupied and all(a[1] < b[0] for a, b in zip(occupied, occupied[1:])),
            'empty or overlapping table')
    return len(occupied)


def verify_disk(disk, read):
    last = SECTORS[disk] * 512 // UNIT - 1
    copies, hashes = [], {}
    amount = 0
    for side, here, other in [('main', 1, last), ('backup', last, 1)]:
        stem = disk + '-' + side
        head = read(stem + '.header', here, 1)
        at, count, n, crc, first, end = gpt_header(head, here, other)
        require((here == 1 and at == 2 and at + n <= first)
                or (here == last and end < at and last - 32 <= at and at + n <= last),
                'array exceeds GPT area')
        table = read(stem + '.entries', at, n)
        require(len(table) == n * UNIT and zlib.crc32(table[:count * 128]) == crc, 'bad entry CRC')
        occupied = count_partitions(table, count, first, end)
        copies.append((head[56:72], first, end, count, table[:count * 128]))
        for suffix, data in [('.header', head), ('.entries', table)]:
            key = stem + suffix
            hashes[key] = digest(data)
            amount += len(data)
            if disk in ('sda', 'sde'):
                require(sha(FOLDER / key) == hashes[key], 'original metadata changed for ' + disk)
    require(copies[0] == copies[1], 'main and backup GPT copies differ')
    return dict(bytes=SECTORS[disk] * 512, partition_count=occupied, both_copies_match=True,
                original_snapshot_compared=disk in ('sda', 'sde'), backup_bytes=amount, sha256=hashes)


def check_offline(folder, evidence):
    require(set(evidence) == set(SECTORS) and not folder.is_symlink(), 'incomplete capture')
    expected = set()
    for disk in SECTORS:
        def local(name, start, n):
            path = folder / name
            require(not path.is_symlink() and path.is_file() and path.stat().st_size == n * UNIT,
                    'short or redirected GPT file')
            expected.add(name)
            return path.read_bytes()
        require(verify_disk(disk, local) == evidence[disk], 'saved GPT mismatch')
    require(len(expected) == 24 and {p.name for p in folder.iterdir()} == expected, 'wrong file set')


def layout_coverage(folder, evidence):
    check_offline(folder, evidence)
    manifest, manifest_hash = metadata()
    sizes, by_disk = {}, {}
    for disk in SECTORS:
        header = (folder / (disk + '-main.header')).read_bytes()
        table = (folder / (disk + '-main.entries')).read_bytes()
        _, count, _, _, first, end = gpt_header(header, 1, SECTORS[disk] * 512 // UNIT - 1)
        occupied = []
        for i in range(0, count * 128, 128):
            if not any(table[i:i + 16]):
                continue
            lo, hi = struct.unpack_from('<QQ', table, i + 32)
            name = table[i + 56:i + 128].decode('utf-16-le').rstrip('\0')
            require(name not in sizes, 'duplicate partition name')
            sizes[name] = (hi + 1 - lo) * UNIT
            occupied.append((lo, hi))
        cursor, gaps = first, []
        for lo, hi in sorted(occupied):
            gaps.append(lo - cursor)
            cursor = hi + 1
        gaps.append(end + 1 - cursor)
        require(min(gaps) >= 0 and len(occupied) == evidence[disk]['partition_count'], 'bad GPT audit')
        by_disk[disk] = dict(entries=len(occupied), free_bytes=sum(gaps) * UNIT,
                             largest_gap_bytes=max(gaps) * UNIT)
    groups = list(manifest.dynamic_partition_metadata.groups)
    require(len(groups) == 1 and groups[0].size <= sizes['super'], 'incompatible super geometry')
    dynamic = set(groups[0].partition_names)
    images = {p.partition_name: p.new_partition_info.size for p in manifest.partitions}
    require(len(images) == 36 and len(dynamic) == 8 and dynamic <= images.keys(), 'bad OTA groups')
    physical = set(images) - dynamic
    for name in physical:
        require(all(0 < images[name] <= sizes[name + suffix] for suffix in ('_a', '_b')),
                'image does not fit physical slots')
    used = sum(images[n] for n in dynamic)
    require(0 < used <= groups[0].size <= sizes['super'], 'dynamic group size')
    return dict(metadata_sha256=manifest_hash, captured_at=load(RECEIPT)['captured_at'],
                disk_summary=by_disk, partition_count=len(sizes), internal_unallocated_bytes=sum(
                    v['free_bytes'] for v in by_disk.values()), unixnu_found='unixnu' in sizes,
                phone_userdata_bytes=sizes['userdata'], physical_images_fitting_both_slots=len(physical),
                logical_image_count=len(dynamic), logical_image_bytes=used,
                signed_group_size=groups[0].size, super_capacity=sizes['super'],
                userdata_in_ota='userdata' in images, gpt_is_data_backup=False,
                capacity_only=True, flashable_fastboot_bundle_verified=False)


def capture(folder):
    def query(run, serial):
        def raw(cmd):
            status, blob, _ = run(['exec-out', cmd], 15)
            require(status == 0 and 0 < len(blob) <= 32 * UNIT, 'failed metadata read')
            return blob

        def identity():
            data = raw(IDENTITY).decode('ascii').strip().splitlines()
            require(data[:-1] == EXPECTED, 'different device or state')
            require(digest(data[-1].encode()) ==
                    load(REPORT / 'recovery-phone-20261215.json')['boot_id_sha256'], 'boot changed')
            return data[-1]

        before = identity()
        geometry = raw('for d in /sys/block/sd?; do echo "$(basename "$d") $(cat "$d/size") '
                       '$(cat "$d/queue/logical_block_size") $(cat "$d/removable")"; done')
        require(geometry.decode('ascii').splitlines() == [f'{d} {s} {UNIT} 0' for d, s in SECTORS.items()],
                'unexpected geometry')
        tables = {}
        for disk in SECTORS:
            last = SECTORS[disk] * 512 // UNIT - 1

            def get(name, start, n):
                require(1 <= n <= 32 and ((start in (1, last) and n == 1) or
                        start == 2 or last - 32 <= start < start + n <= last), 'GPT sectors only')
                blob = raw(f'dd if=/dev/block/{disk} bs={UNIT} skip={start} count={n} 2>/dev/null')
                require(len(blob) == n * UNIT, 'truncated GPT read')
                if name.endswith('.header'):
                    require(blob.startswith(b'EFI PART'), 'missing GPT on ' + disk)
                atomic(folder / name, blob)
                return blob

            tables[disk] = verify_disk(disk, get)
            print('Verified', disk, tables[disk]['partition_count'], 'partitions', flush=True)
        require(identity() == before, 'phone rebooted during readback')
        return dict(state='GPT_ONLY', captured_at=now(), layout=tables, boot_id_unchanged=True,
                    build=VERSION, model='23113RKC6C', partition_contents_copied=False,
                    phone_write_commands=0, reboot_commands=0, restore_tested=False)

    return route(target(), read=query, usb_only=True, allow_fastboot=False)


def main():
    if sys.argv[1:] == ['--capture']:
        require(not OUTPUT.exists() and not RECEIPT.exists(), 'snapshot exists')
        with tempfile.TemporaryDirectory(dir=PRIVATE) as tmp:
            folder = Path(tmp) / 'tables'
            folder.mkdir(mode=0o700)
            receipt = capture(folder)
            require(receipt.get('route') == 'MAC_USB_ADB' and receipt.get('state') == 'GPT_ONLY',
                    'incomplete USB read: ' + str(receipt.get('state')))
            check_offline(folder, receipt['layout'])
            folder.rename(OUTPUT)
            save(RECEIPT, receipt)
    else:
        require(sys.argv[1:] in ([], ['--record-layout']), 'usage: recovery_gpt.py [--capture|--record-layout]')
    saved = load(RECEIPT)
    require(saved['boot_id_unchanged'] and saved['state'] == 'GPT_ONLY' and
            not saved['partition_contents_copied'] and not saved['phone_write_commands']
            and not saved['reboot_commands'] and not saved['restore_tested'], 'invalid receipt')
    coverage = layout_coverage(OUTPUT, saved['layout'])
    if sys.argv[1:] in (['--record-layout'], ['--capture']):
        require(not COVERAGE.exists(), 'layout already recorded')
        save(COVERAGE, coverage)
    require(load(COVERAGE) == coverage, 'layout verification changed')
    print('PASS 6 units, 12 GPTs, 24 metadata files, no partition payloads,',
          sum(g['backup_bytes'] for g in saved['layout'].values()), 'bytes')
    print('Partitions', coverage['partition_count'], 'unallocated bytes',
          coverage['internal_unallocated_bytes'], 'OTA physical', coverage['physical_images_fitting_both_slots'],
          'logical', coverage['logical_image_count'])


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(locked_main(main) if sys.argv[1:] == ['--capture'] else main())
