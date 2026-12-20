"""Live RAM-only fastboot boot + real-time USB CDC ACM dmesg streamer for K70 native iOS 27.0.1."""
import fcntl
import glob
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import termios
import time

TIOCMBIS = 0x8004746C
TIOCM_DTR = 0x0002
TIOCM_RTS = 0x0004

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / 'reports'
FASTBOOT = '/opt/homebrew/bin/fastboot'


def open_cdc_tty(path):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0  # iflag
    attrs[1] = 0  # oflag
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL | termios.HUPCL
    attrs[3] = 0  # lflag
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    try:
        fcntl.ioctl(fd, TIOCMBIS, struct.pack('i', TIOCM_DTR | TIOCM_RTS))
    except OSError:
        pass
    return fd


def main():
    os.umask(0o077)
    if len(sys.argv) < 3:
        raise SystemExit('usage: day_boot_ios27.py <build-report.json> <tag> [max_wait_s] [reboot_after_s]')
    build_rep = json.loads((REPORT / sys.argv[1]).read_text())
    tag = sys.argv[2]
    max_wait_s = int(sys.argv[3]) if len(sys.argv) > 3 else 240
    reboot_after_s = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    image = ROOT / build_rep['file']
    assert image.is_file(), f'missing image: {image}'

    # Verify fastboot device is ready (or wait up to 20s)
    fb_out = subprocess.check_output([FASTBOOT, 'devices'], text=True).strip()
    if not fb_out:
        raise SystemExit('No device in fastboot mode!')
    print(f'Fastboot device ready; booting {image.name} ({image.stat().st_size} bytes, sha256={build_rep["sha256"][:16]}...)', flush=True)

    t0 = time.monotonic()
    res = subprocess.run([FASTBOOT, 'boot', str(image)], capture_output=True, text=True, timeout=60)
    print(f'FASTBOOT BOOT (exit={res.returncode}, {time.monotonic()-t0:.2f}s):\n{res.stdout}{res.stderr}'.strip(), flush=True)
    if res.returncode != 0:
        raise SystemExit(res.returncode)

    t_boot = time.monotonic()
    tty_path = None
    fd = None
    captured = bytearray()
    log_path = REPORT / f'day-{tag}-xnu-dmesg.log'
    queries_sent = False
    reboot_sent = False
    last_print = t_boot
    last_adb_poll = t_boot
    adb_returned_s = None
    android_kernel_zero_s = None
    ADB = '/opt/homebrew/bin/adb'
    milestones = {
        'usb_enumerated': False,
        'usb_pong': False,
        'data_disk_started': False,
        'ufs_started': False,
        'legacy_display_published': False,
        'user_client_opened': False,
        'frame_copies': 0,
        'iokit_quiet': False,
        'panic_seen': False,
    }

    try:
        while time.monotonic() - t_boot < max_wait_s:
            elapsed = time.monotonic() - t_boot
            if fd is None:
                cands = sorted(glob.glob('/dev/cu.usbmodemK70DBG*'))
                if cands:
                    tty_path = cands[0]
                    try:
                        fd = open_cdc_tty(tty_path)
                        milestones['usb_enumerated'] = True
                        print(f'[{elapsed:6.2f}s] *** OPENED {tty_path} — STREAMING LIVE iOS 27 DMESG! ***', flush=True)
                        t_open = time.monotonic()
                    except OSError:
                        fd = None
                elif elapsed >= 18.0 and time.monotonic() - last_adb_poll >= 2.0:
                    last_adb_poll = time.monotonic()
                    try:
                        out = subprocess.check_output([ADB, 'devices'], text=True, timeout=3)
                        if '\tdevice' in out:
                            adb_returned_s = round(elapsed, 2)
                            up = subprocess.check_output([ADB, 'shell', 'cat', '/proc/uptime'], text=True, timeout=3).strip()
                            up_s = float(up.split()[0])
                            android_kernel_zero_s = round(elapsed - up_s, 2)
                            print(f'[{elapsed:6.2f}s] ADB returned (HyperOS uptime={up_s:.2f}s -> android_kernel_zero={android_kernel_zero_s:.2f}s); stopping wait.', flush=True)
                            break
                    except Exception:
                        pass
                time.sleep(0.15)
                continue

            rlist, _, _ = select.select([fd], [], [], 0.25)
            if rlist:
                try:
                    chunk = os.read(fd, 8192)
                except OSError as exc:
                    print(f'[{elapsed:6.2f}s] CDC ACM closed ({exc.errno}, {len(captured)} bytes captured)', flush=True)
                    break
                if not chunk:
                    print(f'[{elapsed:6.2f}s] CDC ACM EOF ({len(captured)} bytes captured)', flush=True)
                    break
                captured.extend(chunk)
                # Flush incrementally to disk so log is never lost
                log_path.write_bytes(captured)
                text_chunk = chunk.decode('utf-8', 'replace')
                for line in text_chunk.splitlines():
                    if any(k in line for k in (
                        'K70-FB:', 'SourceStorage:', 'NativeUfs:', '[k70-ios27',
                        'K70 IOS27', 'VERMEER DEBUG:', 'fuxi-aes:', 'fuxi-netstack:',
                        'sheng-exit:', 'sheng-exc', 'panic', 'PANIC', 'AMFI:',
                        'root mount', 'Early boot', 'launchd', 'SpringBoard', 'backboardd',
                        'data-persist', 'cs_text_fixup', 'text-fixup',
                    )):
                        print(f'[{elapsed:6.2f}s] | {line}', flush=True)

            if not queries_sent and time.monotonic() - t_open >= 2.0:
                queries_sent = True
                try:
                    os.write(fd, b'ping\nstatus\ncpus\n')
                    print(f'[{elapsed:6.2f}s] Sent live USB queries (ping/status/cpus)', flush=True)
                except OSError:
                    pass

            if reboot_after_s > 0 and not reboot_sent and time.monotonic() - t_open >= reboot_after_s:
                reboot_sent = True
                try:
                    os.write(fd, b'status\nreboot\n')
                    print(f'[{elapsed:6.2f}s] Sent live USB reboot command -> verifying clean return to HyperOS', flush=True)
                except OSError:
                    pass

            if time.monotonic() - last_print >= 20.0:
                last_print = time.monotonic()
                print(f'[{elapsed:6.2f}s] ... streaming ({len(captured)} bytes captured so far)', flush=True)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if captured:
            log_path.write_bytes(captured)

    full_text = captured.decode('utf-8', 'replace')
    milestones['usb_pong'] = 'VERMEER DEBUG: pong K70DBG004' in full_text
    milestones['data_disk_started'] = 'SourceStorage: Data disk started' in full_text
    milestones['ufs_started'] = 'SourceStorage: UFS started through public IOStorageFamily interface' in full_text
    milestones['legacy_display_published'] = 'K70-FB: NativeLegacyDisplay published OK' in full_text
    milestones['user_client_opened'] = 'K70-FB: userClient #' in full_text
    milestones['frame_copies'] = full_text.count('K70-FB: copy #')
    milestones['iokit_quiet'] = 'iokit(busy=0' in full_text
    milestones['panic_seen'] = ('panic(' in full_text.lower() or 'debugger called' in full_text.lower())

    summary = dict(
        tag=tag,
        build_report=sys.argv[1],
        image_sha256=build_rep['sha256'],
        usb_tty=tty_path,
        captured_bytes=len(captured),
        log_file=str(log_path.relative_to(ROOT)),
        adb_returned_s=adb_returned_s,
        android_kernel_zero_s=android_kernel_zero_s,
        milestones=milestones,
    )
    (REPORT / f'day-{tag}-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('\n=== K70 NATIVE iOS 27.0.1 BOOT SUMMARY ===')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
