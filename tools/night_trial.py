"""Strictly bounded RAM-only K70 Night Sprint hardware probe harness with live USB CDC ACM log capture.

Safety invariants:
  - Strictly RAM-only (`fastboot boot` only): NEVER flashes, erases, changes slots,
    modifies GPT, touches userdata, or enables internal UFS.
  - Stricter overnight preflight: battery >= 50%, temp < 40.0 C, 14/14 partition hashes,
    GPT sda+sde intact.
  - Captures live XNU CDC ACM console logs (VID 1209, PID 0001, serial K70DBG004) over
    macOS /dev/cu.usbmodem* while XNU runs, sending only read-only queries (ping/status/cpus).
  - Verifies full automatic return to HyperOS B slot (boot_id changed, 14/14 hashes + GPT unchanged).
"""
import errno
import fcntl
import glob
import json
import os
from pathlib import Path
import plistlib
import re
import select
import struct
import subprocess
import sys
import termios
import time

from bridge import REPORT, locked_main, now, save, target
from ksu_check import PATCHED
from migration_guard import check_fastboot, check_phone
from transport import FASTBOOT, current, route
from validate import ROOT, require
from vermeer_map import load, sha
from wireless import invoke
from xnu_bringup_trial import (
    full_phone_read,
    probe_starting_android,
    read_fastboot_vars,
    trigger_reboot_bootloader,
    wait_for_fastboot,
)

# macOS TIOCMBIS / TIOCM_DTR / TIOCM_RTS constants for CDC ACM DTR assertion
TIOCMBIS = 0x8004746C
TIOCM_DTR = 0x0002
TIOCM_RTS = 0x0004


def detect_k70_usb_debug():
    """Check macOS ioreg for our XNU CDC ACM debug console (VID 0x1209, PID 0x0001)."""
    rc, buf, _ = invoke(['/usr/sbin/ioreg', '-a', '-r', '-c', 'IOUSBHostDevice', '-l', '-w0'], 5)
    if rc or not buf:
        return None
    try:
        tree = plistlib.loads(buf)
    except Exception:
        return None

    def walk(nodes):
        for item in nodes:
            if item.get('idVendor') == 0x1209 and item.get('idProduct') == 0x0001:
                yield dict(
                    vendor=hex(item.get('idVendor', 0)),
                    product=hex(item.get('idProduct', 0)),
                    serial=item.get('USB Serial Number') or item.get('kUSBSerialNumberString') or '',
                    product_name=item.get('USB Product Name') or item.get('kUSBProductString') or '',
                    link_bps=item.get('UsbLinkSpeed'),
                )
            yield from walk(item.get('IORegistryEntryChildren', ()))

    hits = list(walk(tree))
    return hits[0] if hits else None


def find_cdc_tty(baseline_ttys):
    """Locate the /dev/cu.usbmodem* node for K70DBG004 (or newly appeared usbmodem)."""
    exact = sorted(glob.glob('/dev/cu.usbmodem*K70DBG004*'))
    if exact:
        return exact[0]
    current_ttys = sorted(glob.glob('/dev/cu.usbmodem*'))
    added = [p for p in current_ttys if p not in baseline_ttys]
    return added[0] if added else None


def open_cdc_raw(tty_path):
    """Open CDC ACM tty in raw nonblocking mode and assert DTR+RTS."""
    fd = os.open(tty_path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    # Raw 115200 8N1
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[3] = 0
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    try:
        fcntl.ioctl(fd, TIOCMBIS, struct.pack('I', TIOCM_DTR | TIOCM_RTS))
    except OSError:
        pass
    return fd


def night_preflight(dest=None):
    data = route(target(), read=full_phone_read, usb_only=True, allow_fastboot=False)
    if data.get('state') != 'KSU_READ':
        print('NIGHT_PREFLIGHT_NOT_READY:', json.dumps(data, ensure_ascii=False), flush=True)
        return None
    check_phone(data)
    require(data['battery_percent'] >= 50, f"overnight battery gate (>=50%): {data['battery_percent']}%")
    if data['battery_temp_deci_c'] > 0:
        require(data['battery_temp_deci_c'] < 400, f"overnight temp gate (<40.0C): {data['battery_temp_deci_c']/10:.1f}C")
    if dest is not None:
        save(dest, data)
    print(
        f"PASS night preflight: {data['time']} battery={data['battery_percent']}% "
        f"temp={data['battery_temp_deci_c']/10:.1f}C uptime={data['uptime_exact_s']:.2f}s "
        f"hashes=14/14 GPT=sda+sde OK",
        flush=True,
    )
    return data


def run_probe(variant_name, tag):
    require(variant_name in ('p1-bsd', 'p2-smp'), 'unknown variant: ' + variant_name)
    require(bool(re.fullmatch(r'[a-z0-9-]+', tag)), 'bad tag')
    build_rep_path = REPORT / f'night-{variant_name}-build.json'
    build = load(build_rep_path)
    img_path = ROOT / build['file']
    require(not img_path.is_symlink() and img_path.is_file() and not (img_path.stat().st_mode & 0o222),
            'image must be read-only regular file')
    require(sha(img_path) == build['sha256'] and img_path.stat().st_size == build['bytes'], 'image sha mismatch')
    require(not build['allow_flash'] and not build['internal_storage_enabled']
            and not build['userspace_supported'] and build['host_verified'], 'unsafe image metadata')

    prefix = f'night-{tag}'
    before_path = REPORT / f'{prefix}-before.json'
    boot_path = REPORT / f'{prefix}-boot.json'
    watch_path = REPORT / f'{prefix}-watch.json'
    after_path = REPORT / f'{prefix}-after.json'
    dmesg_path = REPORT / f'{prefix}-xnu-dmesg.log'
    summary_path = REPORT / f'{prefix}-summary.json'
    for p in (before_path, boot_path, watch_path, after_path, summary_path):
        require(not p.exists(), f'tag already exists: {p.name}')

    expected_digest = target()
    baseline_ttys = set(glob.glob('/dev/cu.usbmodem*'))
    before = night_preflight(before_path)
    require(before is not None, 'night preflight failed')

    begin_ts = now()
    requested_at, disc = trigger_reboot_bootloader(expected_digest)
    print(f'Reboot to bootloader requested at {requested_at} ({disc or "clean"}), waiting for Fastboot...', flush=True)
    fb_phone, fb_detected_at = wait_for_fastboot(expected_digest, timeout_s=45)

    try:
        gvars = read_fastboot_vars(fb_phone.serial)
        check_fastboot(gvars, build['bytes'])
    except Exception:
        print('FASTBOOT GATE FAILED — rebooting safely to HyperOS!', file=sys.stderr, flush=True)
        subprocess.run([str(FASTBOOT), '-s', fb_phone.serial, 'reboot'], timeout=15, check=False)
        raise

    fb_checked_at = now()
    t_send_begin = now()
    t_send_begin_mono = time.monotonic()
    # STRICTLY RAM-ONLY BOOT
    proc = subprocess.run([str(FASTBOOT), '-s', fb_phone.serial, 'boot', str(img_path)],
                          capture_output=True, text=True, timeout=60)
    t_send_end_mono = time.monotonic()
    t_send_end = now()
    fb_log = (proc.stderr + '\n' + proc.stdout).strip().replace(fb_phone.serial, '[redacted]')
    boot_rec = dict(
        tag=tag,
        variant=variant_name,
        begin=begin_ts,
        intent='authorized night RAM-only bsd_init/USB-debug/SMP diagnostic probe (zero persistent writes)',
        partition_writes=0,
        flash=False,
        change_slot=False,
        attempts=1,
        image_file=build['file'],
        sha256=build['sha256'],
        bytes=build['bytes'],
        menu=build['menu_title'],
        kernel_args=build['kernel_args'],
        smp_enabled=build['smp_enabled'],
        baseline_time=before['time'],
        charge_percent=before['battery_percent'],
        battery_temp_deci_c=before['battery_temp_deci_c'],
        requested_bootloader_at=requested_at,
        disconnect_on_reboot=disc,
        fastboot_detected=fb_detected_at,
        getvar=gvars,
        fastboot_checked_at=fb_checked_at,
        transfer_begin=t_send_begin,
        transfer_end=t_send_end,
        transfer_duration_s=round(t_send_end_mono - t_send_begin_mono, 3),
        fastboot_log=fb_log,
        fastboot_exit=proc.returncode,
        command_accepted=(
            proc.returncode == 0
            and 'Writing' not in fb_log
            and 'Booting' in fb_log
            and fb_log.count('OKAY') == 2
        ),
    )
    save(boot_path, boot_rec)
    print(f'FASTBOOT BOOT COMPLETE (exit={proc.returncode}, {boot_rec["transfer_duration_s"]}s):', flush=True)
    print(fb_log, flush=True)
    require(boot_rec['command_accepted'], 'fastboot boot failed')

    watch = []
    last_usb_state = None
    t_disconnect_mono = None
    t_first_zero_send = None
    t_first_zero_disc = None
    cdc_seen_info = None
    cdc_tty_used = None
    cdc_fd = None
    cdc_opened_mono = None
    cdc_queries_sent = False
    cdc_buf = bytearray()
    booted = False

    deadline = time.monotonic() + 210
    try:
        while time.monotonic() < deadline:
            elapsed = round(time.monotonic() - t_send_end_mono, 2)

            # Drain CDC ACM USB debug stream if open!
            if cdc_fd is not None:
                try:
                    rlist, _, _ = select.select([cdc_fd], [], [], 0.15)
                    if rlist:
                        chunk = os.read(cdc_fd, 8192)
                        if chunk:
                            cdc_buf.extend(chunk)
                        else:
                            print(f'[{elapsed:6.2f}s] CDC ACM EOF ({len(cdc_buf)} bytes captured)', flush=True)
                            os.close(cdc_fd)
                            cdc_fd = None
                    if cdc_fd is not None and not cdc_queries_sent and (time.monotonic() - cdc_opened_mono) >= 1.5:
                        try:
                            os.write(cdc_fd, b'ping\nstatus\ncpus\n')
                            cdc_queries_sent = True
                            print(f'[{elapsed:6.2f}s] Sent read-only USB queries (ping/status/cpus)', flush=True)
                        except OSError:
                            pass
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                        print(f'[{elapsed:6.2f}s] CDC ACM closed ({exc.errno}, {len(cdc_buf)} bytes captured)', flush=True)
                        try:
                            os.close(cdc_fd)
                        except OSError:
                            pass
                        cdc_fd = None
                continue_poll_usb = (int(elapsed * 4) % 4 == 0)
            else:
                continue_poll_usb = True

            if not continue_poll_usb:
                continue

            # Check for XNU CDC ACM debug console (VID 1209, PID 0001) while disconnected from K70 ADB/Fastboot
            if t_disconnect_mono is not None and cdc_fd is None and not booted:
                if cdc_seen_info is None:
                    info = detect_k70_usb_debug()
                    if info is not None:
                        cdc_seen_info = dict(info, detected_at=now(), elapsed_since_transfer_end_s=elapsed)
                        watch.append(dict(state='XNU_USB_DEBUG_ENUMERATED', **cdc_seen_info))
                        save(watch_path, watch)
                        print(f'[{elapsed:6.2f}s] *** XNU CDC ACM ENUMERATED: {info} ***', flush=True)
                if cdc_seen_info is not None and cdc_tty_used is None:
                    tty = find_cdc_tty(baseline_ttys)
                    if tty is not None:
                        try:
                            cdc_fd = open_cdc_raw(tty)
                            cdc_tty_used = tty
                            cdc_opened_mono = time.monotonic()
                            watch.append(dict(state='XNU_USB_DEBUG_OPENED', tty=tty, time=now(),
                                              elapsed_since_transfer_end_s=elapsed))
                            save(watch_path, watch)
                            print(f'[{elapsed:6.2f}s] *** OPENED {tty} (DTR+RTS asserted) — STREAMING XNU DMESG! ***', flush=True)
                            continue
                        except OSError as exc:
                            print(f'[{elapsed:6.2f}s] tty open retry ({tty}): {exc}', flush=True)

            phone = current(expected_digest)
            usb_state = 'disconnected' if phone is None else phone.mode
            if usb_state != last_usb_state:
                ev = dict(state=usb_state, time=now(), elapsed_since_transfer_end_s=elapsed)
                watch.append(ev)
                save(watch_path, watch)
                print(f'[{elapsed:6.2f}s] USB -> {usb_state}', flush=True)
                if usb_state == 'disconnected' and t_disconnect_mono is None:
                    t_disconnect_mono = time.monotonic()
                last_usb_state = usb_state

            if usb_state == 'adb':
                if cdc_fd is not None:
                    try:
                        os.close(cdc_fd)
                    except OSError:
                        pass
                    cdc_fd = None
                t_probe = time.monotonic()
                res = probe_starting_android(expected_digest, before['boot_id_sha256'])
                res['time'] = now()
                res['elapsed_since_transfer_end_s'] = round(t_probe - t_send_end_mono, 2)
                if res.get('state') in ('ANDROID_STARTING', 'ANDROID_BOOTED') and res.get('uptime_exact_s', -1) >= 0:
                    z_send = round((t_probe - res['uptime_exact_s']) - t_send_end_mono, 2)
                    res['android_kernel_zero_since_transfer_end_s'] = z_send
                    if t_first_zero_send is None:
                        t_first_zero_send = z_send
                    if t_disconnect_mono is not None:
                        z_disc = round((t_probe - res['uptime_exact_s']) - t_disconnect_mono, 2)
                        res['android_kernel_zero_since_disconnect_s'] = z_disc
                        if t_first_zero_disc is None:
                            t_first_zero_disc = z_disc
                    watch.append(res)
                    save(watch_path, watch)
                    print(
                        f"[{res['elapsed_since_transfer_end_s']:6.2f}s] {res['state']} "
                        f"uptime={res['uptime_exact_s']:.2f}s "
                        f"linux_t0_send={z_send:.2f}s linux_t0_disc={res.get('android_kernel_zero_since_disconnect_s')}s "
                        f"new_boot={res.get('new_boot')}",
                        flush=True,
                    )
                    if res['state'] == 'ANDROID_BOOTED' and res.get('new_boot'):
                        booted = True
                        break
                time.sleep(2.0)
            else:
                time.sleep(0.25 if cdc_fd is None else 0.05)
    finally:
        if cdc_fd is not None:
            try:
                os.close(cdc_fd)
            except OSError:
                pass
        if cdc_buf:
            # Redact real device serial just in case before saving!
            cleaned = cdc_buf.replace(fb_phone.serial.encode(), b'[redacted]')
            dmesg_path.write_bytes(cleaned)
            dmesg_path.chmod(0o600)
            print(f'SAVED XNU USB DMESG LOG: {dmesg_path.relative_to(ROOT)} ({len(cleaned)} bytes)', flush=True)

    require(booted, 'timed out waiting for HyperOS return (210s)!')

    after = None
    for attempt in range(5):
        time.sleep(4.0 if attempt == 0 else 3.0)
        after = night_preflight(after_path)
        if after is not None:
            break
    require(after is not None, 'post-return full read failed')
    require(after['boot_id_sha256'] != before['boot_id_sha256'], 'boot_id unchanged')
    require(after['hashes'] == before['hashes'], 'PARTITION HASHES CHANGED!')
    require(after['gpt_matches'] == before['gpt_matches'] == {'sda': True, 'sde': True}, 'GPT CHANGED!')
    require(after['android'] == before['android'], 'Android properties changed!')

    dmesg_text = dmesg_path.read_text(errors='replace') if dmesg_path.is_file() else ''
    summary = dict(
        tag=tag,
        variant=variant_name,
        smp_enabled=build['smp_enabled'],
        image_sha256=build['sha256'],
        android_returned=True,
        boot_id_changed=True,
        partitions_unchanged=14,
        gpt_unchanged=['sda', 'sde'],
        android_kernel_zero_since_transfer_end_s=t_first_zero_send,
        android_kernel_zero_since_disconnect_s=t_first_zero_disc,
        usb_debug_enumerated=(cdc_seen_info is not None),
        usb_debug_tty=cdc_tty_used,
        usb_debug_bytes=len(cdc_buf),
        usb_debug_log_file=str(dmesg_path.relative_to(ROOT)) if dmesg_path.is_file() else None,
        usb_debug_pong=('pong K70DBG004' in dmesg_text),
        bsd_init_reached=('K70 NIGHT: bsd_init subsystems complete' in dmesg_text),
        mountroot_reached=('K70 NIGHT MILESTONE: bsd_init & vfs_mountroot reached' in dmesg_text),
        post_bootreason=after['bootreason'],
        post_battery_percent=after['battery_percent'],
        post_temp_deci_c=after['battery_temp_deci_c'],
    )
    save(summary_path, summary)
    print('\n=== NIGHT PROBE SUMMARY ===', flush=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0


def main():
    args = sys.argv[1:]
    if args == ['check']:
        return 0 if night_preflight() is not None else 1
    if len(args) == 3 and args[0] == 'boot':
        return run_probe(args[1], args[2])
    print('usage: night_trial.py check | boot <p1-bsd|p2-smp> <tag>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(locked_main(main))
