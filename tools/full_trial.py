"""K70 Full Peripheral Bring-Up Real-Device Trial Harness (Rule 7 Compliant).

Enforces strictly:
  - Explicit /opt/homebrew/bin/adb and /opt/homebrew/bin/fastboot (NEVER fastboot flash).
  - Pre-boot & post-return verification against reports/full-phone-baseline.json:
    device identity, active _b slot, KernelSU 32680, all 14 boot partition digests,
    post-repartition sda/sde GPT header & entries digests, userdata & unixnu geometry.
  - Refuses sheng-data-reset=1 images in regular regressions.
  - Saves independent reports/full-<tag>-{before,boot,watch,after,summary}.json + full-<tag>-xnu-dmesg.log.
  - Streams live USB CDC ACM dmesg, executes scripted USB queries, distinguishes clean APFS unmount
    reboot (PE_halt_restart + syncing disks + MACH Reboot) from forced watchdog reset (unclean).
  - Zero real serial numbers printed; umask 077.
"""
import errno
import fcntl
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import sys
import termios
import time

from k70_evidence import parse as parse_evidence
from bridge import REPORT, now, save
from validate import ROOT, require
from vermeer_map import load, sha

ADB = '/opt/homebrew/bin/adb'
FASTBOOT = '/opt/homebrew/bin/fastboot'
BASELINE_PATH = REPORT / 'full-phone-baseline.json'
TIOCMBIS = 0x8004746C
TIOCM_DTR = 0x0002
TIOCM_RTS = 0x0004


def adb_run(args, timeout=30):
    res = subprocess.run([ADB, *args], capture_output=True, text=True, timeout=timeout)
    return res.returncode, res.stdout, res.stderr


def su_read(script, timeout=45):
    rc, out, err = adb_run(['shell', 'su', '-c', script], timeout=timeout)
    require(rc == 0, f'su command failed rc={rc}: {err.strip()}')
    return out


def capture_phone_state(reader=su_read):
    """Read live identity, KSU, 14 boot partition hashes, post-repartition GPT & storage geometry."""
    script = r"""
echo "===PROPS==="
for k in ro.product.device ro.product.model ro.build.version.incremental ro.boot.slot_suffix ro.boot.vbmeta.device_state ro.boot.flash.locked sys.boot_completed; do
  echo "$k=$(getprop $k)"
done
echo "selinux=$(getenforce)"
echo "ksu=$(su -V 2>/dev/null)"
echo "boot_id=$(cat /proc/sys/kernel/random/boot_id)"
echo "uptime=$(cat /proc/uptime)"
echo "battery=$(cat /sys/class/power_supply/battery/capacity 2>/dev/null)"
echo "temp=$(cat /sys/class/power_supply/battery/temp 2>/dev/null)"
echo "bootreason=$(getprop sys.boot.reason)"
echo "===PART_HASHES==="
for p in boot_a boot_b init_boot_a init_boot_b vendor_boot_a vendor_boot_b dtbo_a dtbo_b vbmeta_a vbmeta_b vbmeta_system_a vbmeta_system_b recovery_a recovery_b; do
  dev="/dev/block/by-name/$p"
  if [ -e "$dev" ]; then
    h=$(sha256sum "$dev" | awk '{print $1}')
    echo "$p=$h"
  fi
done
echo "===GPT==="
for d in sda sde; do
  hdr=$(dd if=/dev/block/$d bs=4096 skip=1 count=1 2>/dev/null | sha256sum | awk '{print $1}')
  ent=$(dd if=/dev/block/$d bs=4096 skip=2 count=4 2>/dev/null | sha256sum | awk '{print $1}')
  echo "${d}_hdr=$hdr"
  echo "${d}_ent=$ent"
done
echo "===STORAGE==="
for p in sda29 sda30; do
  st=$(cat /sys/block/sda/$p/start)
  sz=$(cat /sys/block/sda/$p/size)
  echo "$p=$st:$sz"
done
"""
    raw = reader(script, timeout=60)
    sections = {}
    cur = None
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith('===') and line.endswith('==='):
            cur = line.strip('=')
            sections[cur] = {}
        elif cur and '=' in line:
            k, v = line.split('=', 1)
            sections[cur][k] = v

    props = sections.get('PROPS', {})
    boot_id_raw = props.get('boot_id', '')
    boot_id_sha = hashlib.sha256(boot_id_raw.encode()).hexdigest() if boot_id_raw else ''
    up_parts = props.get('uptime', '0 0').split()
    uptime_s = float(up_parts[0]) if up_parts else -1.0
    ksu_raw = props.get('ksu', '')
    ksu_match = re.search(r'(\d{4,})', ksu_raw)
    ksu_ver = ksu_match.group(1) if ksu_match else ksu_raw

    gpt = {}
    for d in ('sda', 'sde'):
        gpt[d] = dict(
            header_sha256=sections.get('GPT', {}).get(f'{d}_hdr', ''),
            entries_sha256=sections.get('GPT', {}).get(f'{d}_ent', ''),
        )

    storage = {}
    for name, dev in (('userdata', 'sda29'), ('unixnu', 'sda30')):
        pair = sections.get('STORAGE', {}).get(dev, '0:0').split(':')
        st, sz = int(pair[0]), int(pair[1])
        storage[name] = dict(dev=dev, start_512=st, size_512=sz, bytes=sz * 512)

    return dict(
        time=now(),
        identity=dict(
            device=props.get('ro.product.device', ''),
            model=props.get('ro.product.model', ''),
            incremental=props.get('ro.build.version.incremental', ''),
            slot_suffix=props.get('ro.boot.slot_suffix', ''),
            vbmeta_device_state=props.get('ro.boot.vbmeta.device_state', ''),
            flash_locked=props.get('ro.boot.flash.locked', ''),
            sys_boot_completed=props.get('sys.boot_completed', ''),
            selinux=props.get('selinux', ''),
            ksu_version=ksu_ver,
            boot_id_sha256=boot_id_sha,
        ),
        uptime_s=uptime_s,
        battery_percent=int(props.get('battery') or 0),
        battery_temp_deci_c=int(props.get('temp') or 0),
        bootreason=props.get('bootreason', ''),
        boot_partition_hashes=sections.get('PART_HASHES', {}),
        gpt_post_repartition=gpt,
        storage_partitions=storage,
    )


def verify_against_baseline(state, baseline):
    bi = baseline['identity']
    si = state['identity']
    for k in ('device', 'model', 'incremental', 'slot_suffix', 'vbmeta_device_state',
              'flash_locked', 'sys_boot_completed', 'selinux', 'ksu_version'):
        require(si.get(k) == bi.get(k), f'identity mismatch {k}: got={si.get(k)!r} want={bi.get(k)!r}')
    require(state['boot_partition_hashes'] == baseline['boot_partition_hashes'],
            'boot partition SHA-256 mismatch vs baseline!')
    for d in ('sda', 'sde'):
        require(state['gpt_post_repartition'][d]['header_sha256'] == baseline['gpt_post_repartition'][d]['header_sha256'],
                f'{d} GPT header SHA-256 mismatch!')
        require(state['gpt_post_repartition'][d]['entries_sha256'] == baseline['gpt_post_repartition'][d]['entries_sha256'],
                f'{d} GPT entries SHA-256 mismatch!')
    for p in ('userdata', 'unixnu'):
        require(state['storage_partitions'][p]['start_512'] == baseline['storage_partitions'][p]['start_512']
                and state['storage_partitions'][p]['size_512'] == baseline['storage_partitions'][p]['size_512'],
                f'{p} partition geometry mismatch!')
    require(state['battery_percent'] >= 30, f"battery gate (<30%): {state['battery_percent']}%")
    if state['battery_temp_deci_c'] > 0:
        require(state['battery_temp_deci_c'] < 450, f"temp gate (>=45C): {state['battery_temp_deci_c']/10:.1f}C")


def read_fastboot_vars(serial=None):
    vars_wanted = (
        'product', 'is-userspace', 'current-slot', 'unlocked', 'secure',
        'slot-successful:b', 'slot-unbootable:b', 'battery-soc-ok',
        'max-download-size', 'partition-size:boot_b', 'partition-size:init_boot_b',
        'partition-size:userdata',
    )
    out = {}
    for k in vars_wanted:
        res = subprocess.run([FASTBOOT, *(['-s',serial] if serial else []), 'getvar', k], capture_output=True, text=True, timeout=10)
        text = res.stderr + '\n' + res.stdout
        m = re.search(rf'^{re.escape(k)}:\s*(.+)$', text, re.M)
        out[k] = m.group(1).strip() if m else ''
    return out


def verify_fastboot_vars(gvars, image_bytes, baseline):
    for k, want in (
        ('product', 'vermeer'), ('is-userspace', 'no'), ('current-slot', 'b'),
        ('unlocked', 'yes'), ('secure', 'yes'), ('slot-successful:b', 'yes'),
        ('slot-unbootable:b', 'no'), ('battery-soc-ok', 'yes'),
    ):
        require(gvars.get(k) == want, f'fastboot getvar {k}: got={gvars.get(k)!r} want={want!r}')
    max_dl = int(gvars['max-download-size'], 0)
    require(0 < image_bytes <= max_dl, f'image {image_bytes} exceeds max-download-size {max_dl}')
    require(int(gvars['partition-size:boot_b'], 0) == baseline['boot_partition_sizes']['boot_b'], 'boot_b size mismatch')
    require(int(gvars['partition-size:init_boot_b'], 0) == baseline['boot_partition_sizes']['init_boot_b'], 'init_boot_b size mismatch')
    require(int(gvars['partition-size:userdata'], 0) == baseline['storage_partitions']['userdata']['bytes'],
            f"userdata fastboot size mismatch: {gvars['partition-size:userdata']}")


def open_cdc_tty(path):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL | termios.HUPCL
    attrs[3] = 0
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


def wait_for_fastboot(timeout_s=45):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        res = subprocess.run([FASTBOOT, 'devices'], capture_output=True, text=True, timeout=5)
        lines = [l.strip() for l in res.stdout.splitlines() if len(l.split()) >= 2 and l.split()[1] == 'fastboot']
        if len(lines) == 1:
            return now(), lines[0].split()[0]
        time.sleep(0.5)
    raise SystemExit('Timed out waiting for single Fastboot device')


def wait_for_adb_booted(old_boot_id_sha, timeout_s=90):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        rc, out, _ = adb_run(['devices'], timeout=5)
        if rc == 0 and '\tdevice' in out:
            rc2, comp, _ = adb_run(['shell', 'getprop', 'sys.boot_completed'], timeout=5)
            if rc2 == 0 and comp.strip() == '1':
                rc3, bid, _ = adb_run(['shell', 'cat', '/proc/sys/kernel/random/boot_id'], timeout=5)
                if rc3 == 0 and bid.strip():
                    bid_sha = hashlib.sha256(bid.strip().encode()).hexdigest()
                    if bid_sha != old_boot_id_sha:
                        return now()
        time.sleep(1.5)
    raise SystemExit('Timed out waiting for HyperOS B-slot clean return')


def run_trial(build_report_name, tag, max_wait_s=240, usb_script=None, reuse_before_in_fastboot=False):
    require(bool(re.fullmatch(r'[a-z0-9-]+', tag)), f'invalid tag: {tag}')
    baseline = load(BASELINE_PATH)
    build = load(REPORT / build_report_name)
    if build.get('variant','').startswith('r2-'):
        require(not any(b'wscan' in packet.split() for _,packet,_ in (usb_script or [])), 'autojoin profile forbids explicit RF scan')
    img_path = ROOT / build['file']
    require(not img_path.is_symlink() and img_path.is_file(), f'missing image: {img_path}')
    require(sha(img_path) == build['sha256'] and img_path.stat().st_size == build['bytes'], 'image sha/size mismatch')
    require(not build['allow_flash'] and build['host_verified'], 'unsafe image metadata')
    require(build.get('allow_regression') is True, 'requires an approved timed profile')
    keys=[arg.partition('=')[0] for arg in build['kernel_args'].split()]
    require(len(keys)==len(set(keys)) and len(build['kernel_args'].encode())<=950, 'invalid cmdline')
    require('sheng-data-reset=' not in build['kernel_args'], 'sheng-data-reset image forbidden in full_trial!')
    require('vermeer-root-partition=unixnu' in build['kernel_args'], 'missing unixnu partition arg')

    prefix = f'full-{tag}'
    before_path = REPORT / f'{prefix}-before.json'
    boot_path = REPORT / f'{prefix}-boot.json'
    after_path = REPORT / f'{prefix}-after.json'
    dmesg_path = REPORT / f'{prefix}-xnu-dmesg.log'
    summary_path = REPORT / f'{prefix}-summary.json'
    for p in (boot_path, after_path, summary_path,dmesg_path):
        require(not p.exists(), f'tag already exists: {p.name}')

    if reuse_before_in_fastboot:
        require(before_path.is_file(), f'missing before snapshot: {before_path.name}')
        before = load(before_path)
        verify_against_baseline(before, baseline)
        print(f'=== [BEFORE] Reusing verified snapshot {before_path.name} (already in fastboot) ===', flush=True)
        t_req = before['time']
        fb_detected, fb_serial = wait_for_fastboot(15)
    else:
        require(not before_path.exists(), f'tag already exists: {before_path.name}')
        print(f'=== [BEFORE] Verifying K70 baseline for trial {tag} ===', flush=True)
        before = capture_phone_state()
        verify_against_baseline(before, baseline)
        save(before_path, before)
        print(f"PASS before check: battery={before['battery_percent']}% temp={before['battery_temp_deci_c']/10:.1f}C "
              f"slot={before['identity']['slot_suffix']} ksu={before['identity']['ksu_version']} 14/14 parts + sda/sde GPT OK",
              flush=True)

        t_req = now()
        subprocess.run([ADB, 'reboot', 'bootloader'], timeout=15, check=False)
        print(f'Reboot to bootloader requested at {t_req}; waiting for fastboot...', flush=True)
        fb_detected, fb_serial = wait_for_fastboot(45)

    gvars = read_fastboot_vars()
    try:
        verify_fastboot_vars(gvars, build['bytes'], baseline)
    except Exception:
        print('FASTBOOT GATE FAILED — rebooting safely back to HyperOS!', file=sys.stderr, flush=True)
        subprocess.run([FASTBOOT, 'reboot'], timeout=15, check=False)
        raise

    t_send0 = time.monotonic()
    res = subprocess.run([FASTBOOT, 'boot', str(img_path)], capture_output=True, text=True, timeout=60)
    t_send1 = time.monotonic()
    fb_log = (res.stdout + '\n' + res.stderr).strip().replace(fb_serial, '[redacted]')
    accepted = (res.returncode == 0 and 'Writing' not in fb_log and 'Booting' in fb_log and fb_log.count('OKAY') == 2)
    boot_rec = dict(
        tag=tag,
        build_report=build_report_name,
        image_file=build['file'],
        image_sha256=build['sha256'],
        image_bytes=build['bytes'],
        kernel_args=build['kernel_args'],
        requested_bootloader_at=t_req,
        fastboot_detected=fb_detected,
        getvar=gvars,
        transfer_duration_s=round(t_send1 - t_send0, 3),
        fastboot_exit=res.returncode,
        fastboot_log=fb_log,
        command_accepted=accepted,
        flash=False,
        partition_writes=0,
    )
    save(boot_path, boot_rec)
    print(f'FASTBOOT BOOT (exit={res.returncode}, {boot_rec["transfer_duration_s"]}s): {fb_log}', flush=True)
    require(accepted, 'fastboot boot rejected')

    # Schedule of (delay_after_usb_open_s, command_bytes, label)
    script_events = usb_script or [
        (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
        (35.0, b'm1\n', 'M1 status after settle'),
        (42.0, b'bl 400\n', 'Backlight DCS test -> 400'),
        (46.0, b'bl 1800\n', 'Backlight DCS test -> 1800'),
        (50.0, b'hap\n', 'PM8550B Haptics test tap + diag'),
        (56.0, b'm1\nprocs\n', 'M1 recheck + live process snapshot'),
    ]
    script_done = [False] * len(script_events)

    t_boot = time.monotonic()
    tty_path = None
    fd = None
    t_open = None
    disconnect_since = None
    clean_reboot_sent = False
    reopen_count = 0
    captured = bytearray()
    last_print = t_boot
    last_adb_poll = t_boot
    adb_seen_early = False

    try:
        while time.monotonic() - t_boot < max_wait_s:
            elapsed = time.monotonic() - t_boot
            if fd is None:
                cands = sorted(glob.glob('/dev/cu.usbmodemK70DBG*'))
                if cands:
                    tty_path = cands[0]
                    try:
                        fd = open_cdc_tty(tty_path)
                        if t_open is None:
                            t_open = time.monotonic()
                            print(f'[{elapsed:6.2f}s] *** OPENED {tty_path} — STREAMING LIVE iOS 27 DMESG ***', flush=True)
                        else:
                            reopen_count += 1
                            disconnect_since = None
                            print(f'[{elapsed:6.2f}s] *** RE-OPENED {tty_path} (#{reopen_count}) — RESUMED LIVE iOS 27 DMESG ***', flush=True)
                    except OSError:
                        fd = None
                elif disconnect_since is not None and time.monotonic() - disconnect_since >= 30.0:
                    print(f'[{elapsed:6.2f}s] CDC ACM did not re-enumerate within 30s; proceeding to ADB return wait.', flush=True)
                    break
                elif elapsed >= 20.0 and time.monotonic() - last_adb_poll >= 2.0:
                    last_adb_poll = time.monotonic()
                    rc, out, _ = adb_run(['devices'], timeout=3)
                    if rc == 0 and '\tdevice' in out:
                        adb_seen_early = True
                        print(f'[{elapsed:6.2f}s] ADB returned while USB CDC closed; stopping wait.', flush=True)
                        break
                time.sleep(0.15)
                continue

            rlist, _, _ = select.select([fd], [], [], 0.25)
            if rlist:
                closed_reason = None
                try:
                    chunk = os.read(fd, 8192)
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                        closed_reason = f'errno={exc.errno}'
                    chunk = b''
                if closed_reason is None and chunk == b'' and rlist:
                    closed_reason = 'EOF'
                if closed_reason is not None:
                    print(f'[{elapsed:6.2f}s] CDC ACM closed ({closed_reason}, {len(captured)} B captured)', flush=True)
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    fd = None
                    if clean_reboot_sent:
                        break
                    disconnect_since = time.monotonic()
                    print(f'[{elapsed:6.2f}s] Transient CDC ACM disconnect before clean_reboot — awaiting re-enumeration...', flush=True)
                    time.sleep(0.5)
                    continue
                if chunk:
                    captured.extend(chunk)
                    dmesg_path.write_bytes(captured)
                    for line in chunk.decode('utf-8', 'replace').splitlines():
                        if any(k in line for k in (
                            'K70-', '[k70-', '[fuxi-', 'VERMEER DEBUG:', 'VERMEER DIAG:', 'VERMEER USB:', 'K70 CLEAN REBOOT:',
                            'K70 WATCHDOG:', 'SourceStorage:', 'NativeUfs:', 'nx_mount',
                            'syncing disks', 'MACH Reboot', 'panic', 'PANIC', 'SpringBoard',
                            'backboardd', 'Early boot', 'root mount', 'unclean',
                            'AGX', 'GMU', 'SMMU', 'NativeAdreno', 'ngpu', 'addon', 'Iris', 'VideoToolbox',
                            '[bluetooth', 'wifi:', 'wifi-net:', 'WCN', 'bluetoothd', 'BlueTool',
                        )):
                            print(f'[{elapsed:6.2f}s] | {line}', flush=True)

            since_open = time.monotonic() - t_open
            for idx, (delay_s, cmd_bytes, label) in enumerate(script_events):
                if not script_done[idx] and since_open >= delay_s:
                    script_done[idx] = True
                    if b'clean_reboot' in cmd_bytes or b'force_reboot' in cmd_bytes:
                        clean_reboot_sent = True
                    try:
                        os.write(fd, cmd_bytes)
                        print(f'[{elapsed:6.2f}s] >>> USB TX ({label})', flush=True)
                    except OSError as exc:
                        print(f'[{elapsed:6.2f}s] USB TX failed ({label}): {exc}', flush=True)

            if time.monotonic() - last_print >= 25.0:
                last_print = time.monotonic()
                print(f'[{elapsed:6.2f}s] ... streaming ({len(captured)} B captured)', flush=True)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if captured:
            dmesg_path.write_bytes(captured)
            os.chmod(dmesg_path, 0o600)

    print('Waiting for clean return to HyperOS B-slot...', flush=True)
    returned_at = wait_for_adb_booted(before['identity']['boot_id_sha256'], timeout_s=180)
    after = None
    for attempt in range(5):
        try:
            after = capture_phone_state()
            break
        except Exception as exc:
            if attempt == 4:
                raise
            print(f'Transient post-boot su read retry {attempt + 1}/5: {exc}', flush=True)
            time.sleep(2.5)
    verify_against_baseline(after, baseline)
    require(after['identity']['boot_id_sha256'] != before['identity']['boot_id_sha256'], 'boot_id did not change!')
    save(after_path, after)
    print(f"PASS after check ({returned_at}): battery={after['battery_percent']}% temp={after['battery_temp_deci_c']/10:.1f}C "
          f"bootreason={after['bootreason']} 14/14 parts + sda/sde GPT UNCHANGED", flush=True)

    text = captured.decode('utf-8', 'replace')
    text_dedup = re.sub(r'(.)\1', r'\1', text)
    text_lo = text.lower()
    text_dedup_lo = text_dedup.lower()
    checks = dict(
        usb_enumerated=(tty_path is not None),
        usb_pong=('VERMEER DEBUG: pong K70DBG004' in text),
        unixnu_guard_active=('unixnu-only guard' in text),
        data_disk_resumed=('data(st=2 hdr=0' in text),
        apfs_clean_mount_flag_set=('cleanly-unmounted flag set' in text_lo),
        apfs_unclean_unmount_seen=('unclean unmount' in text_lo),
        legacy_display_published=('K70-FB: NativeLegacyDisplay published OK' in text),
        frame_copies=text.count('K70-FB: copy #'),
        springboard_live=('SpringBoard[' in text),
        backboardd_live=('backboardd[' in text),
        touch_probed=('[k70-touch]' in text),
        buttons_armed=('[k70-buttons] armed:' in text),
        backlight_published=('[k70-backlight] published' in text),
        backlight_cmds_sent=text.count('[k70-backlight] level '),
        haptics_ready=('[k70-haptics] PM8550B HAP525_HV ready:' in text),
        hid_loaded=('[k70-hid] load=0' in text),
        dpu_direct_active=('[k70-dpu] direct active' in text),
        gpu_m2_status_seen=('[k70-m2] gpu(' in text),
        gpu_zap_z9=('zap=9/' in text or 'Z9/4' in text),
        vpu_probed=('[k70-video] Iris3 probe ok=1' in text),
        vtpv_attached=('[k70-video] VideoToolbox paravirt attach=1' in text),
        vpu_selftest_ok=('[k70-video] selftest rc=0' in text),
        adsp_fw_mounted_b=('[k70-adsp-fw] mounted modem_b' in text),
        adsp_ready=('[k70-adsp] ready in' in text or 'adsp(st=13' in text or 'adsp(st=12' in text),
        qrtr_hello=('qrtr(st=3' in text or '[k70-qrtr] st=3' in text),
        battery_published=('[k70-battery] published:' in text or 'battery(st=4' in text or '[k70-battery] st=4' in text),
        thermal_sampled=('thermal(st=2' in text or '[fuxi-thermal] n=' in text),
        cpufreq_active=('cpufreq(st=2 edge_init=1' in text or 'cpufreq(st=4 edge_init=1' in text or '[fuxi-cpufreq] w' in text),
        wifi_pcie_link=('ep_id=0x110717cb' in text),
        wifi_fw_ready=('wifi-net: en0 is up' in text or bool(re.search(r'nw_st=[4-9]', text))),
        wifi_supplicant_connected=(
            bool(re.search(r'wifi-ctl\([^)]*opens=[1-9]\d*', text))
            or bool(re.search(r'control owner [1-9]\d* opens [1-9]\d*', text))
            or '[k70-m4] controlConnect OK' in text
        ),
        wifi_scan_bsses=bool(re.search(r'\[k70-m4\] wifi\([^)]*(?:bss_held=[1-9]\d*|bss_seen=[1-9]\d*)', text)),
        bt_fw_loaded=('[bluetooth] power=1 result=0' in text or 'bt(st=2 err=0 step=7 baud=3200000' in text),
        bt_daemons_seen=('bluetoothd[' in text or bool(re.search(r'btd=[1-9]\d*/', text))),
        bt_hci_traffic=bool(re.search(r'\[k70-m4\] bt\([^)]*rx=[2-9]\d{3,}', text)),
        bt_scan_reports=bool(re.search(r'\[k70-m4\] bt-disc\([^)]*(?:inq|le|le_ext)=[1-9]\d*', text)),
        audio_hal_mounted=('audio: plug-in mount stage 5 status 0' in text),
        audio_aw88261_both_id=('ch0(0x34 id=0x2113' in text and 'ch1(0x35 id=0x2113' in text),
        audio_aw88261_pll_locked=bool(re.search(r'\[k70-m5\] audio\([^)]*pll=0x3\b', text)),
        audio_dsp_periods_sent=bool(re.search(r'\[k70-m5\] audio\([^)]*sent=[1-9]\d* ret=[1-9]\d*', text)),
        audio_service_opened=bool(re.search(r'fuxi audio svc: state 1 ahs 1 open [1-9]\d*', text)),
        audio_mic_wcd938x_ready=bool(re.search(r'\[k70-m5\] mic\(st=[5-9]\d*', text)),
        audio_mic_pcm_nonzero=bool(re.search(r'cap\(st=[6-9]\d*[^)]*peak=[1-9]\d*[^)]*nz=[1-9]\d*', text)),
        clean_reboot_started=('K70 CLEAN REBOOT: starting graceful reboot_kernel' in text),
        syncing_disks_seen=('syncing disks...' in text),
        pe_halt_restart_reached=('K70 CLEAN REBOOT: PE_halt_restart' in text),
        forced_watchdog_reset=('FORCED WATCHDOG RESET' in text),
        panic_seen=(
            'panic(' in text_lo
            or 'debugger called' in text_lo
            or 'panic(' in text_dedup_lo
            or 'vnode_rele_ext' in text_lo
            or 'vnode_rele_ext' in text_dedup_lo
            or 'please go to https://panic.apple.com' in text_dedup_lo
            or 'nested panic' in text_lo
            or 'nested panic' in text_dedup_lo
        ),
        adb_seen_early=adb_seen_early,
    )

    evidence=parse_evidence(text,tag,build['kernel_args'])
    evidence['panic_seen'] |= checks['panic_seen']
    if evidence['panic_seen']:
        evidence['apfs']['closed']=False
        evidence['bench_complete']=False
    checks.update(evidence)
    summary = dict(
        tag=tag,
        build_report=build_report_name,
        image_sha256=build['sha256'],
        captured_bytes=len(captured),
        dmesg_log=(str(dmesg_path.relative_to(ROOT)) if captured else None),
        before_file=str(before_path.relative_to(ROOT)),
        boot_file=str(boot_path.relative_to(ROOT)),
        after_file=str(after_path.relative_to(ROOT)),
        baseline_verified_before=True,
        baseline_verified_after=True,
        post_bootreason=after['bootreason'],
        post_battery_percent=after['battery_percent'],
        post_temp_deci_c=after['battery_temp_deci_c'],
        checks=checks,
    )
    save(summary_path, summary)
    print('\n=== K70 FULL TRIAL SUMMARY ===', flush=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return summary


def main():
    os.umask(0o077)
    args = sys.argv[1:]
    if len(args) >= 3 and args[0] == 'boot':
        max_wait = int(args[3]) if len(args) >= 4 else 240
        run_trial(args[1], args[2], max_wait_s=max_wait)
    elif len(args) >= 4 and args[0] in ('boot-clean', 'boot-clean-fb'):
        max_wait = int(args[3])
        clean_at = int(args[4]) if len(args) >= 5 else 140
        late_check = max(60, clean_at - 12)
        script = [
            (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
            (35.0, b'm1\n', 'M1 early status'),
            (42.0, b'bl 400\n', 'Backlight DCS test -> 400'),
            (46.0, b'bl 1800\n', 'Backlight DCS test -> 1800'),
            (50.0, b'hap\n', 'PM8550B Haptics test tap'),
            (float(late_check), b'm1\nprocs\n', 'M1 + live SpringBoard/backboardd snapshot'),
            (float(clean_at), b'clean_reboot\n', 'Graceful clean_reboot (APFS unmount)'),
        ]
        run_trial(args[1], args[2], max_wait_s=max_wait, usb_script=script,
                  reuse_before_in_fastboot=(args[0] == 'boot-clean-fb'))
    elif len(args) >= 4 and args[0] == 'boot-m2':
        max_wait = int(args[3])
        clean_at = int(args[4]) if len(args) >= 5 else 145
        late_check = max(75, clean_at - 15)
        script = [
            (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
            (40.0, b'm1\nm2\n', 'M1+M2 early GPU/DPU/VPU status'),
            (105.0, b'm2\n', 'M2 Metal/DPU steady-state before VPU selftest'),
            (110.0, b'vpu\n', 'K70 Iris3 VPU30 OEM-signed firmware hardware selftest'),
            (122.0, b'm2\n', 'M2 status after VPU selftest'),
            (float(late_check), b'm1\nm2\nprocs\n', 'M1+M2 + live SpringBoard/backboardd/Metal snapshot'),
            (float(clean_at), b'clean_reboot\n', 'Graceful clean_reboot (APFS unmount)'),
        ]
        run_trial(args[1], args[2], max_wait_s=max_wait, usb_script=script)
    elif len(args) >= 4 and args[0] == 'boot-m3':
        max_wait = int(args[3])
        clean_at = int(args[4]) if len(args) >= 5 else 145
        late_check = max(85, clean_at - 15)
        script = [
            (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
            (45.0, b'diag\nm1\nm2\nm3\n', 'M1+M2+M3 early diag+status (ADSP/QRTR/Battery/CPUFreq/Thermal)'),
            (95.0, b'diag\nm3\n', 'M3 steady-state diag+check (ADSP/Battery/CPUFreq governor/Thermal)'),
            (110.0, b'vpu\n', 'M2 Iris3 VPU30 non-regression selftest'),
            (float(late_check), b'diag\nm1\nm2\nm3\nprocs\n', 'M1+M2+M3 + live SpringBoard/backboardd snapshot'),
            (float(clean_at), b'clean_reboot\n', 'Graceful clean_reboot (APFS unmount)'),
        ]
        run_trial(args[1], args[2], max_wait_s=max_wait, usb_script=script)
    elif len(args) >= 4 and args[0] == 'boot-m4':
        max_wait = int(args[3])
        clean_at = int(args[4]) if len(args) >= 5 else 155
        late_check = max(95, clean_at - 15)
        script = [
            (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
            (45.0, b'diag\nm4\n', 'M4 early WCN7850 Wi-Fi/BT status'),
            (55.0, b'wscan\n', 'M4 trigger real WCN7850 2.4+5GHz RF scan'),
            (80.0, b'm4\n', 'M4 post-wscan Wi-Fi BSSes & BT discovery check'),
            (95.0, b'wscan\n', 'M4 second RF scan check'),
            (115.0, b'm3\nm4\n', 'M3+M4 steady-state check'),
            (float(late_check), b'diag\nm1\nm2\nm3\nm4\nprocs\n', 'M1-M4 + live SpringBoard/wifid/bluetoothd snapshot'),
            (float(clean_at), b'clean_reboot\n', 'Graceful clean_reboot (APFS unmount)'),
        ]
        run_trial(args[1], args[2], max_wait_s=max_wait, usb_script=script)
    elif len(args) >= 4 and args[0] == 'boot-m5':
        max_wait = int(args[3])
        clean_at = int(args[4]) if len(args) >= 5 else 155
        late_check = max(95, clean_at - 15)
        script = [
            (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
            (45.0, b'diag\nm5\n', 'M5 early AW88261 + AudioReach + WCD938x mic status'),
            (65.0, b'wscan\nm5\n', 'M4 non-regression Wi-Fi scan + M5 audio HAL check'),
            (105.0, b'm4\nm5\n', 'M4+M5 steady-state check'),
            (float(late_check), b'diag\nm1\nm2\nm3\nm4\nm5\nprocs\n', 'M1-M5 + live SpringBoard/audiomxd/wifid/bluetoothd snapshot'),
            (float(clean_at), b'clean_reboot\n', 'Graceful clean_reboot (APFS unmount)'),
        ]
        run_trial(args[1], args[2], max_wait_s=max_wait, usb_script=script)
    elif len(args) >= 4 and args[0] == 'boot-m6':
        max_wait = int(args[3])
        clean_at = int(args[4]) if len(args) >= 5 else 155
        late_check = max(95, clean_at - 15)
        script = [
            (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
            (45.0, b'diag\nm5\nm6\n', 'M5+M6 early camera/sensors/fingerprint probe status'),
            (65.0, b'wscan\nm6\n', 'M4 Wi-Fi scan + M6 steady-state camera/sensors/fp check'),
            (105.0, b'vpu\n', 'M2 Iris3 VPU30 non-regression selftest'),
            (122.0, b'm2\nm4\nm5\nm6\n', 'M2+M4+M5+M6 combined status check'),
            (float(late_check), b'diag\nm1\nm2\nm3\nm4\nm5\nm6\nprocs\n', 'M1-M6 + live SpringBoard/cameracaptured/audiomxd/wifid/bluetoothd snapshot'),
            (float(clean_at), b'clean_reboot\n', 'Graceful clean_reboot (APFS unmount)'),
        ]
        run_trial(args[1], args[2], max_wait_s=max_wait, usb_script=script)
    elif len(args) >= 4 and args[0] == 'boot-full':
        max_wait = int(args[3])
        clean_at = int(args[4]) if len(args) >= 5 else 175
        late_check = max(110, clean_at - 18)
        script = [
            (2.0, b'ping\nstatus\ncpus\n', 'initial ping/status/cpus'),
            (40.0, b'bl 400\n', 'M1 Backlight DCS test -> 400'),
            (44.0, b'bl 1800\n', 'M1 Backlight DCS test -> 1800'),
            (48.0, b'hap\n', 'M1 PM8550B Haptics test tap'),
            (55.0, b'diag\nm1\nm5\nm6\n', 'M1+M5+M6 hardware probe status'),
            (70.0, b'wscan\n', 'M4 WCN7850 2.4+5GHz RF scan'),
            (100.0, b'vpu\n', 'M2 Iris3 VPU30 PAS9 hardware selftest'),
            (118.0, b'wscan\nm2\nm3\nm4\nm5\nm6\n', 'Full M2-M6 steady-state verification'),
            (float(late_check), b'diag\nm1\nm2\nm3\nm4\nm5\nm6\nprocs\n', 'Full M1-M6 + live SpringBoard/backboardd/all daemons snapshot'),
            (float(clean_at), b'clean_reboot\n', 'Graceful clean_reboot (APFS unmount)'),
        ]
        run_trial(args[1], args[2], max_wait_s=max_wait, usb_script=script)
    else:
        raise SystemExit('usage: full_trial.py [boot|boot-clean|boot-clean-fb|boot-m2|boot-m3|boot-m4|boot-m5|boot-m6|boot-full] <build-report.json> <tag> [max_wait_s] [clean_at_s]')


if __name__ == '__main__':
    main()
