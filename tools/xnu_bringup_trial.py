"""Safe RAM-only K70 XNU bring-up preflight and single-shot fastboot boot harness.

Strictly RAM-only (`fastboot boot` only):
  - Never flashes partitions, changes slots, modifies GPT, wipes userdata, or
    enables internal UFS.
  - Never touches any sealed report or manifest.
  - Verifies USB serial digest, 14 partition hashes, GPT, battery, temperature,
    all 12 Fastboot getvar invariants, and full post-return integrity.
  - Measures sub-second timing from fastboot transfer_end and USB disconnect to
    Android Linux kernel uptime=0 to independently classify outcomes:
      * ~18-32s -> UEFI / early reset (before XNU panic or console)
      * ~45-58s -> XNU panic screen (25s hold + PSCI SYSTEM_RESET)
      * ~65-78s -> XNU console checkpoint [K70-T45] (45s hold + PSCI SYSTEM_RESET)
"""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from bridge import REPORT, locked_main, now, save, target
from ksu_check import PATCHED, VERSION, baseline, capture as ksu_capture, FOLDER
from mac_usb import direct as mac_adb
from migration_guard import check_fastboot, check_phone
from transport import FASTBOOT, current, route
from validate import ROOT, digest, require
from vermeer_map import load, sha
from xnu_bringup import IMAGE, OUT as BRINGUP_OUT, RESULT as BUILD_REPORT


def read_extra_telemetry(run, serial):
    """Read battery temperature (deci-C), bootreason, and fractional uptime."""
    rc, raw, _ = run([
        'exec-out',
        'cat /sys/class/power_supply/battery/temp 2>/dev/null || echo -1; '
        'echo ---; '
        'getprop ro.boot.bootreason; '
        'echo ---; '
        'cut -d" " -f1 /proc/uptime; '
        'echo ---; '
        'su -c "cat /sys/kernel/boot_kpi/kpi_values 2>/dev/null | head -n 5" 2>/dev/null || true'
    ], 15)
    require(rc == 0, 'failed extra telemetry read')
    parts = raw.decode(errors='replace').replace(serial, '[redacted]').split('---\n')
    temp_str = parts[0].strip().splitlines()[0] if parts else '-1'
    temp = int(temp_str) if re.fullmatch(r'-?\d+', temp_str) else -1
    reason = parts[1].strip() if len(parts) > 1 else ''
    uptime_s = float(parts[2].strip()) if len(parts) > 2 and re.fullmatch(r'[0-9.]+', parts[2].strip()) else -1.0
    return dict(battery_temp_deci_c=temp, bootreason=reason, uptime_exact_s=uptime_s)


def full_phone_read(run, serial):
    data = ksu_capture(run, serial)
    data.update(read_extra_telemetry(run, serial))
    data['verified'] = (
        data['changed_from_stock'] == ['init_boot_b']
        and data['hashes']['init_boot_b'] == PATCHED
        and all(data['gpt_matches'].values())
        and data['hashes'] == baseline(load(FOLDER / 'manifest.json'))
    )
    return data


def preflight_read(dest=None):
    data = route(target(), read=full_phone_read, usb_only=True, allow_fastboot=False)
    if data.get('state') != 'KSU_READ':
        print('PREFLIGHT_NOT_READY:', json.dumps(data, ensure_ascii=False), flush=True)
        return None
    check_phone(data)
    require(data['battery_percent'] >= 40, f"battery too low: {data['battery_percent']}%")
    if data['battery_temp_deci_c'] > 0:
        require(data['battery_temp_deci_c'] < 430, f"battery too hot: {data['battery_temp_deci_c']} deci-C")
    if dest is not None:
        save(dest, data)
    print(
        f"PASS phone preflight: {data['time']} battery={data['battery_percent']}% "
        f"temp={data['battery_temp_deci_c']/10:.1f}C bootreason={data['bootreason']!r} "
        f"uptime={data['uptime_exact_s']:.2f}s hashes=14/14 GPT=sda+sde OK",
        flush=True,
    )
    return data


def read_fastboot_vars(serial):
    keys = [
        'product', 'is-userspace', 'unlocked', 'secure', 'current-slot',
        'slot-successful:b', 'slot-unbootable:b', 'battery-soc-ok',
        'max-download-size', 'partition-size:init_boot_b',
        'partition-size:boot_b', 'partition-size:userdata',
    ]
    out = {}
    for k in keys:
        p = subprocess.run([str(FASTBOOT), '-s', serial, 'getvar', k],
                           capture_output=True, text=True, timeout=10)
        require(p.returncode == 0, f'fastboot getvar {k} failed')
        txt = (p.stderr + '\n' + p.stdout).replace(serial, '[redacted]')
        m = re.search(rf'(?m)^{re.escape(k)}:\s*(.+?)\s*$', txt)
        require(m is not None, f'fastboot getvar {k} missing value: {txt}')
        out[k] = m.group(1)
    return out


def trigger_reboot_bootloader(expected_digest):
    phone = current(expected_digest)
    require(phone is not None and phone.mode == 'adb', 'phone not in USB ADB mode')
    disc = None
    requested_at = now()
    with mac_adb(phone) as (adb, name):
        try:
            adb(['-s', name, 'exec-out', 'su -c "reboot bootloader"'], timeout=12)
        except Exception as exc:
            disc = type(exc).__name__
    return requested_at, disc


def wait_for_fastboot(expected_digest, timeout_s=45):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        phone = current(expected_digest)
        if phone is not None and phone.mode == 'fastboot':
            return phone, now()
        time.sleep(0.5)
    raise RuntimeError('timed out waiting for K70 Fastboot USB interface')


def probe_starting_android(expected_digest, old_boot_id):
    def read(run, serial):
        rc, raw, _ = run([
            'exec-out',
            'getprop ro.boot.slot_suffix; '
            'getprop ro.boot.vbmeta.device_state; '
            'getprop ro.build.version.incremental; '
            'getprop sys.boot_completed; '
            'getprop ro.adb.secure; '
            'getprop ro.boot.bootreason; '
            'getenforce; '
            'cut -d" " -f1 /proc/uptime; '
            'cat /proc/sys/kernel/random/boot_id; '
            'su -c "id -u" 2>/dev/null || id -u'
        ], 10)
        if rc != 0:
            return {'state': 'ADB_NOT_READY'}
        lines = raw.decode(errors='replace').replace(serial, '[redacted]').splitlines()
        if len(lines) < 10:
            return {'state': 'ADB_PARTIAL'}
        slot, dev_state, inc, boot_done, adb_sec, reason, se, up_s, bid, uid = lines[:10]
        bid_hash = digest(bid.strip().encode())
        try:
            up_val = float(up_s.strip())
        except ValueError:
            up_val = -1.0
        return dict(
            state='ANDROID_BOOTED' if boot_done.strip() == '1' else 'ANDROID_STARTING',
            slot=slot.strip(),
            device_state=dev_state.strip(),
            os=inc.strip(),
            boot_completed=boot_done.strip(),
            adb_secure=adb_sec.strip(),
            bootreason=reason.strip(),
            selinux=se.strip(),
            uptime_exact_s=up_val,
            new_boot=(bid_hash != old_boot_id),
            boot_id_sha256=bid_hash,
            uid=uid.strip(),
        )
    return route(expected_digest, read=read, usb_only=True, allow_fastboot=False)


def run_trial(tag, short=False):
    require(bool(re.fullmatch(r'[a-z0-9-]+', tag)), 'tag must match [a-z0-9-]+')
    img_path = BRINGUP_OUT / 'vermeer-xnu-bringup-c12.img' if short else IMAGE
    rep_path = REPORT / 'xnu-bringup-build-c12.json' if short else BUILD_REPORT
    build = load(rep_path)
    require(not img_path.is_symlink() and img_path.is_file() and not (img_path.stat().st_mode & 0o222),
            'bring-up image must exist as read-only regular file')
    require(sha(img_path) == build['sha256'] and img_path.stat().st_size == build['bytes'],
            'bring-up image digest mismatch vs build report')
    require(not build['allow_flash'] and not build['internal_storage_enabled']
            and not build['userspace_supported'] and build['host_verified'],
            'bring-up image failed safety invariants')

    prefix = f'xnu-bringup-{tag}'
    before_path = REPORT / f'{prefix}-before.json'
    boot_path = REPORT / f'{prefix}-boot.json'
    watch_path = REPORT / f'{prefix}-watch.json'
    after_path = REPORT / f'{prefix}-after.json'
    for p in (before_path, boot_path, watch_path, after_path):
        require(not p.exists(), f'trial tag already exists: {p.name}')

    expected_digest = target()
    before = preflight_read(before_path)
    require(before is not None, 'device not ready for preflight')

    begin_ts = now()
    requested_at, disc = trigger_reboot_bootloader(expected_digest)
    print(f'Reboot to bootloader requested at {requested_at} ({disc or "clean"}), waiting for Fastboot...', flush=True)
    fb_phone, fb_detected_at = wait_for_fastboot(expected_digest, timeout_s=45)

    try:
        gvars = read_fastboot_vars(fb_phone.serial)
        check_fastboot(gvars, build['bytes'])
    except Exception:
        print('FASTBOOT GATE FAILED — rebooting safely back to HyperOS!', file=sys.stderr, flush=True)
        subprocess.run([str(FASTBOOT), '-s', fb_phone.serial, 'reboot'], timeout=15, check=False)
        raise

    fb_checked_at = now()
    t_send_begin = now()
    t_send_begin_mono = time.monotonic()
    # STRICTLY RAM-ONLY BOOT: NEVER flash, erase, set_active, or unlock/lock.
    proc = subprocess.run([str(FASTBOOT), '-s', fb_phone.serial, 'boot', str(img_path)],
                          capture_output=True, text=True, timeout=60)
    t_send_end_mono = time.monotonic()
    t_send_end = now()
    fb_log = (proc.stderr + '\n' + proc.stdout).strip().replace(fb_phone.serial, '[redacted]')
    boot_rec = dict(
        tag=tag,
        begin=begin_ts,
        intent='authorized single RAM-only XNU bring-up diagnostic boot without persistent changes',
        partition_writes=0,
        flash=False,
        change_slot=False,
        attempts=1,
        image_file=build['file'],
        sha256=build['sha256'],
        bytes=build['bytes'],
        menu=build['menu_title'],
        kernel_args=build['kernel_args'],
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
    require(boot_rec['command_accepted'], 'fastboot boot did not succeed cleanly')

    # Watch USB transitions until HyperOS Android returns (up to 180 seconds).
    watch = []
    last_usb_state = None
    t_disconnect_mono = None
    t_first_android_zero_from_send = None
    t_first_android_zero_from_disc = None
    deadline = time.monotonic() + 180
    booted = False
    while time.monotonic() < deadline:
        elapsed_from_send = round(time.monotonic() - t_send_end_mono, 2)
        phone = current(expected_digest)
        usb_state = 'disconnected' if phone is None else phone.mode
        if usb_state != last_usb_state:
            ev = dict(state=usb_state, time=now(), elapsed_since_transfer_end_s=elapsed_from_send)
            watch.append(ev)
            save(watch_path, watch)
            print(f'[{elapsed_from_send:6.2f}s] USB -> {usb_state}', flush=True)
            if usb_state == 'disconnected' and t_disconnect_mono is None:
                t_disconnect_mono = time.monotonic()
            last_usb_state = usb_state
        if usb_state == 'adb':
            t_probe_mono = time.monotonic()
            res = probe_starting_android(expected_digest, before['boot_id_sha256'])
            res['time'] = now()
            res['elapsed_since_transfer_end_s'] = round(t_probe_mono - t_send_end_mono, 2)
            if res.get('state') in ('ANDROID_STARTING', 'ANDROID_BOOTED') and res.get('uptime_exact_s', -1) >= 0:
                zero_from_send = round((t_probe_mono - res['uptime_exact_s']) - t_send_end_mono, 2)
                res['android_kernel_zero_since_transfer_end_s'] = zero_from_send
                if t_first_android_zero_from_send is None:
                    t_first_android_zero_from_send = zero_from_send
                if t_disconnect_mono is not None:
                    zero_from_disc = round((t_probe_mono - res['uptime_exact_s']) - t_disconnect_mono, 2)
                    res['android_kernel_zero_since_disconnect_s'] = zero_from_disc
                    if t_first_android_zero_from_disc is None:
                        t_first_android_zero_from_disc = zero_from_disc
                watch.append(res)
                save(watch_path, watch)
                print(
                    f"[{res['elapsed_since_transfer_end_s']:6.2f}s] {res['state']} "
                    f"uptime={res['uptime_exact_s']:.2f}s "
                    f"linux_t0_since_send={zero_from_send:.2f}s "
                    f"linux_t0_since_disc={res.get('android_kernel_zero_since_disconnect_s')}s "
                    f"bootreason={res.get('bootreason')!r} new_boot={res.get('new_boot')}",
                    flush=True,
                )
                if res['state'] == 'ANDROID_BOOTED' and res.get('new_boot'):
                    booted = True
                    break
            time.sleep(2.0)
        else:
            time.sleep(0.5)

    require(booted, 'timed out waiting for HyperOS Android return (180s) — inspect device screen!')

    # Wait for Android USB gadget to settle, then run full 14-partition + GPT post-check (with retries).
    after = None
    for attempt in range(5):
        time.sleep(4.0 if attempt == 0 else 3.0)
        after = preflight_read(after_path)
        if after is not None:
            break
    require(after is not None, 'post-return full read failed')
    require(after['boot_id_sha256'] != before['boot_id_sha256'], 'boot_id did not change!')
    require(after['hashes'] == before['hashes'], 'PARTITION HASHES CHANGED!')
    require(after['gpt_matches'] == before['gpt_matches'] == {'sda': True, 'sde': True}, 'GPT CHANGED!')
    require(after['android'] == before['android'], 'Android properties changed!')

    summary = dict(
        tag=tag,
        image_sha256=build['sha256'],
        android_returned=True,
        boot_id_changed=True,
        partitions_unchanged=14,
        gpt_unchanged=['sda', 'sde'],
        android_kernel_zero_since_transfer_end_s=t_first_android_zero_from_send,
        android_kernel_zero_since_disconnect_s=t_first_android_zero_from_disc,
        post_bootreason=after['bootreason'],
        post_battery_percent=after['battery_percent'],
        post_temp_deci_c=after['battery_temp_deci_c'],
    )
    save(REPORT / f'{prefix}-summary.json', summary)
    print('\n=== TRIAL SUMMARY ===', flush=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0


def main():
    args = sys.argv[1:]
    if args == ['check']:
        res = preflight_read(REPORT / 'xnu-bringup-preflight.json')
        return 0 if res is not None else 1
    if len(args) == 2 and args[0] == 'boot':
        return run_trial(args[1], short=False)
    if len(args) == 3 and args[0] == 'boot' and args[1] == '--short':
        return run_trial(args[2], short=True)
    print('usage: xnu_bringup_trial.py check | boot [--short] <tag>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(locked_main(main))
