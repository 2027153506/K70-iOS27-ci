"""Manage authorized iPhone test packages on the bound K70, never an arbitrary UDID.
All commands use the existing pairing and OS installer. No pair, settings,
mount, profile registration, network distribution, or device reboot is issued.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import plistlib
import re
import shutil
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.parsers.expat import ExpatError

from bridge import locked_main
from k70_ipa_package import (
    BUNDLE,
    Refused,
    command,
    inspect,
    local_profiles,
    need,
    norm,
    sha,
    upgrade_pair,
    verified_app,
)
from transport import usb_devices

ROOT = Path(__file__).resolve().parents[1]
ANCHOR = ROOT / "reports/d6-20261216-1622/port.json"
APP = ROOT / "ports/vermeer-v57ap-full/tests/D6Container"
DATA = ROOT / "private/k70-ipa"
PROBE_FILE = "Library/Application Support/D6Foreground.json"
MARKER_FILE = "Library/Application Support/D6ContainerVerification.json"


def event(what, **values):
    print(
        json.dumps(
            dict(
                at=datetime.datetime.now().astimezone().isoformat(timespec="milliseconds"),
                step=what,
                **values,
            ),
            ensure_ascii=False,
        ),
        flush=True,
    )


def same_id(actual, expected):
    return bool(actual and expected) and norm(actual) == norm(expected)


def udid_shape(value):
    # Syntax only. Neither a board serial nor a correctly formatted string
    # proves registration or that a profile authorizes this device.
    return bool(
        isinstance(value, str)
        and re.fullmatch(r"(?:[0-9a-fA-F]{40}|[a-fA-F0-9]{8}-?[a-fA-F0-9]{16})", value)
        and set(norm(value)) != {"0"}
    )


def inventory_version(value):
    # Only an empty inventory means absent. A row without a valid build is
    # inconclusive and must not allow overwriting or confirming removal.
    need(
        type(value) in (str, int) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", str(value)),
        "installed app has no comparable build number",
    )
    return str(value)


def inventory_release(entries, bundle):
    need(type(entries) is list and len(entries) <= 1, "ambiguous app list")
    if not entries:
        return None
    row = entries[0]
    need(
        type(row) is dict
        and row.get("CFBundleIdentifier") == bundle
        and row.get("ApplicationType") == "User",
        "unexpected installed application type",
    )
    return tuple(inventory_version(row.get(k)) for k in ("CFBundleShortVersionString", "CFBundleVersion"))


def registration_hash(row, bundle):
    """Recognize a replacement installation without retaining a filesystem path."""
    # Only the package directory's random identifier is relevant. This field
    # is application metadata, never a path for the host to open or traverse.
    path = row.get("Path")
    if path is None:
        return None
    need(type(path) is str and len(path) < 4096, "invalid application registration")
    match = re.fullmatch(
        r"(?:/private)?/var/(?:mobile/)?[Cc]ontainers/Bundle/Application/"
        r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})/[^/\x00]+\.app/?",
        path,
    )
    if not match:
        return None
    token = uuid.UUID(match[1])
    need(token.int != 0, "missing application registration")
    return hashlib.sha256((bundle + "/" + str(token)).encode()).hexdigest()


def compare_registration(previous, current):
    if previous is not None:
        need(
            type(previous) is str and re.fullmatch("[a-f0-9]{64}", previous) and previous == current,
            "test installation replaced or registration no longer visible",
        )


def core_registration(raw, bundle):
    """Compare the installed instance across both APIs without opening a device URL."""
    if raw is None:
        return None
    need(
        type(raw) is str and 0 < len(raw) < 8192 and raw.startswith("file:///"),
        "invalid CoreDevice registration",
    )
    parts = urlsplit(raw)
    need(not (parts.netloc or parts.query or parts.fragment), "unexpected installation URL")
    path = unquote(parts.path, errors="strict")
    # Different CoreDevice versions report file:///private or file:////private.
    if path.startswith("//private/"):
        path = path[1:]
    return registration_hash({"Path": path}, bundle)


def installed_by_core(result, bundle):
    """The install result must describe the requested application, not just a successful command."""
    rows = result.get("installedApplications") if type(result) is dict else None
    need(
        type(rows) is list
        and len(rows) == 1
        and type(rows[0]) is dict
        and rows[0].get("bundleID") == bundle,
        "missing or ambiguous CoreDevice installation receipt",
    )
    return core_registration(rows[0].get("installationURL"), bundle)


def installer_inventory(result, bundle, *, with_registration=False):
    # An error may be printed even when the CLI returns a plist and exits
    # successfully. In particular, don't turn an interrupted browse into
    # permission to replace an app, or accept it as proof of removal.
    need(
        result.returncode == 0 and not result.stderr.strip() and 0 < len(result.stdout) <= 256 * 1024,
        "inconclusive installer inventory response",
    )
    try:
        rows = plistlib.loads(result.stdout, fmt=plistlib.FMT_XML)
    except (plistlib.InvalidFileException, ExpatError, ValueError) as exc:
        raise Refused("invalid installer inventory XML") from exc
    release = inventory_release(rows, bundle)
    if not with_registration:
        return release
    return release, registration_hash(rows[0], bundle) if rows else None


def core_release(apps, bundle):
    need(type(apps) is list and len(apps) <= 1, "ambiguous CoreDevice lookup")
    if not apps:
        return None
    item = apps[0]
    need(type(item) is dict and item.get("bundleIdentifier") == bundle, "CoreDevice bundle mismatch")
    need(
        item.get("appClip") is not True and item.get("removable") is not False,
        "unexpected CoreDevice application type",
    )
    return inventory_version(item.get("version")), inventory_version(item.get("bundleVersion"))


def installer_complete(action, result):
    """Require the requested installation_proxy command's own Complete callback."""
    need(action in ("install", "upgrade", "uninstall"), "unknown installer operation")
    output = result.stdout + b"\n" + result.stderr
    reason = re.search(
        rb"\b(ApplicationVerificationFailed|PackageInspectionFailed|DeviceLocked|"
        rb"ApplicationAlreadyInstalled|MissingBundleIdentifier|0x[eE]800[0-9a-fA-F]{4})\b",
        output,
    )
    if result.returncode or reason or re.search(rb"\berror\s*:", output, re.I):
        event(action + "_rejected", exit=result.returncode, code=reason[0].decode() if reason else None)
        raise Refused("installer rejected or interrupted")
    command_name = action.capitalize().encode()
    updates = [
        line.strip() for line in result.stdout.splitlines() if line.strip().startswith(command_name + b":")
    ]
    # The installed 1.2.0 client may leave its wait loop before completion.
    # An upload progress percentage or a different command cannot satisfy this.
    need(
        updates and updates[-1] in (command_name + b": Complete", command_name + b": Complete (100%)"),
        "missing installer completion, reconcile inventory before retry",
    )
    event(action + "_service_complete", inventory_checked=False)


def lines(args):
    return [i.strip() for i in command(args, limit=10).stdout.decode().splitlines() if i.strip()]


def pinned_socket():
    need(ANCHOR.is_file() and not ANCHOR.is_symlink(), "no K70 physical binding")
    pin = json.loads(ANCHOR.read_bytes())["digest"]
    tree = plistlib.loads(
        command(["/usr/sbin/ioreg", "-a", "-r", "-c", "IOUSBHostDevice", "-l", "-w0"], limit=6).stdout
    )
    matches = [
        v
        for v in usb_devices(tree)
        if v.get("locationID") and hashlib.sha256(str(v["locationID"]).encode()).hexdigest() == pin
    ]
    need(len(matches) == 1, "no unique target on K70 USB port")
    return matches[0]


def usb_target():
    dev = pinned_socket()
    need(dev.get("idVendor") == 0x05AC, "K70 USB management transport absent")
    serial = dev.get("USB Serial Number") or dev.get("kUSBSerialNumberString")
    u = lines(["idevice_id", "-l"])
    need(len(u) == 1 and same_id(u[0], serial), "no unique USB management identity on bound K70 port")
    need(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{1,63}", u[0]), "unexpected USB locator")
    return u[0], dev["IORegistryEntryID"]


def core_command(action, seconds, output, args=()):
    # Process launch accepts arbitrary application arguments after its
    # identifier. Keep all devicectl options ahead of that positional value.
    return [
        "xcrun",
        "devicectl",
        *action,
        "--quiet",
        "--timeout",
        str(seconds),
        "--json-output",
        output,
        *args,
    ]


def coredev(action, seconds=15, *, args=()):
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "result.json"
        r = command(
            core_command(action, seconds, out, args),
            limit=seconds + 8,
            check=False,
        )
        need(
            out.is_file() and out.stat().st_size < 8 * 1024**2,
            "CoreDevice did not return a bounded JSON response",
        )
        data = json.loads(out.read_bytes())
        if r.returncode or data.get("info", {}).get("outcome") != "success":
            code = data.get("error", {}).get("code")
            raise Refused(
                "CoreDevice failed, exit "
                + str(r.returncode)
                + " code "
                + (str(code) if type(code) is int else "unknown")
            )
        if action == ["device", "uninstall", "app"]:
            # Some versions provide only an outcome for this verb. Two
            # independent inventory reads below are still mandatory.
            return data.get("result")
        return data["result"]


def signed_info(udid, key):
    need(key in ("BuildVersion", "ProductVersion", "UniqueDeviceID"), "unsupported device query")
    v = lines(["ideviceinfo", "-u", udid, "-k", key])
    need(len(v) == 1, "device information unavailable")
    return v[0]


def identity(udid):
    return hashlib.sha256(b"k70-ipa-device-v1:" + norm(udid).encode()).hexdigest()


def known_k70(udid):
    # Only the real transition that followed a verified, K70-bound boot may
    # associate a management UDID. Never learn a new identity in this CLI.
    key = identity(udid)
    socket = json.loads(ANCHOR.read_bytes())["digest"]
    for f in ANCHOR.parent.parent.glob("full-" + ANCHOR.parent.name + "-*-device-management.json"):
        proof = json.loads(f.read_bytes())
        if proof.get("identity") != key or proof.get("socket_digest") != socket:
            continue
        tag = proof["tag"]
        if f.name != "full-" + tag + "-management.json":
            continue
        boot = json.loads(f.with_name("full-" + tag + "-boot.json").read_bytes())
        if (
            boot.get("image_sha256") != proof["image"]
            or not boot.get("command_accepted")
            or boot.get("flash") is not False
        ):
            continue
        args = boot["kernel_args"].split()
        if "k6usb=2" in args and "vermeer_usb=0" in args:
            return True
    return False


class Device:
    def __init__(self, installer="ideviceinstaller"):
        need(installer in ("ideviceinstaller", "devicectl"), "unexpected installer")
        self.use_core = installer == "devicectl"
        self.locator, self.entry = usb_target()
        need(known_k70(self.locator), "no prior bound K70 management transition")
        event("usb", bound=True, locator_has_udid_format=udid_shape(self.locator))
        paired = lines(["idevicepair", "list"])
        need(any(same_id(v, self.locator) for v in paired), "no existing pair, owner trust required")
        command(["idevicepair", "-u", self.locator, "validate"], limit=12)
        self.assert_target()
        # Authorize against the paired device's own identifier. The USB
        # descriptor seen in bringup mode may only be a hardware serial.
        self.udid = signed_info(self.locator, "UniqueDeviceID")
        need(
            udid_shape(self.udid)
            and (not udid_shape(self.locator) or same_id(self.locator, self.udid))
            and signed_info(self.locator, "BuildVersion") == "24A446"
            and signed_info(self.locator, "ProductVersion") == "27.0.1",
            "unexpected paired identity or OS version",
        )
        self.assert_target()
        if self.use_core or not same_id(self.udid, self.locator):
            self.xcode()
        event("pair", existing_session_validated=True, build="24A446")
        self.key = identity(self.udid)

    def assert_target(self):
        need(usb_target() == (self.locator, self.entry), "K70 connection changed")

    def xcode(self):
        self.assert_target()
        devices = coredev(["list", "devices"])["devices"]
        rows = [d for d in devices if same_id(d.get("hardwareProperties", {}).get("udid"), self.udid)]
        need(len(rows) == 1, "no unique CoreDevice match")
        attrs = rows[0].get("connectionProperties", {})
        need(attrs.get("pairingState") == "paired", "CoreDevice pairing not active")
        if not same_id(self.udid, self.locator):
            need(
                same_id(rows[0]["hardwareProperties"].get("serialNumber"), self.locator)
                and attrs.get("tunnelState") == "connected",
                "unconfirmed serial to UDID association",
            )
        self.core = rows[0]["identifier"]
        need(re.fullmatch(r"[0-9a-fA-F-]{36}", self.core), "CoreDevice identifier unavailable")
        mode = rows[0].get("deviceProperties", {}).get("developerModeStatus")
        self.developer_mode = mode == "enabled" if mode in ("enabled", "disabled") else None
        event(
            "CoreDevice",
            matched=True,
            tunnel=attrs.get("tunnelState") == "connected",
            developer_mode=self.developer_mode,
        )

    def request(self, action, args, seconds=18):
        self.assert_target()
        result = coredev(["device", *action], seconds, args=["--device", self.core, *args])
        self.assert_target()
        return result

    def eligible(self, pkg):
        need(norm(self.udid) in pkg.devices, "profile does not include this target")
        need(sha(pkg.path) == pkg.digest, "package changed")

    def lookup(self, bundle, *, with_registration=False):
        self.assert_target()
        # Require a valid plist for absence. An empty stdout, lost connection
        # or failed lookup is never evidence that uninstall succeeded.
        r = command(
            [
                "ideviceinstaller",
                "-u",
                self.locator,
                "list",
                "--all",
                "--xml",
                "-b",
                bundle,
                "-a",
                "CFBundleIdentifier",
                "-a",
                "CFBundleVersion",
                "-a",
                "CFBundleShortVersionString",
                "-a",
                "ApplicationType",
                "-a",
                "Path",
            ],
            limit=22,
        )
        value = installer_inventory(r, bundle, with_registration=with_registration)
        self.assert_target()
        return value

    def core_lookup(self, bundle):
        res = self.request(
            ["info", "apps"], ["--bundle-id", bundle, "--include-default-apps", "--include-removable-apps"]
        )
        release = core_release(res["apps"], bundle)
        observed = core_registration(res["apps"][0].get("url"), bundle) if release else None
        return release, observed

    def expect(self, bundle, release, dual=False, *, previous=None):
        # Query the app by identifier, never collect unrelated apps or their data.
        version, build = release if release is not None else (None, None)
        dual = dual or self.use_core
        for attempt in range(4):
            actual, registration = self.lookup(bundle, with_registration=True)
            if actual == release and previous is not None and not registration:
                dual = True
            if actual == release and dual:
                if not hasattr(self, "core"):
                    self.xcode()
                core_version, core_id = self.core_lookup(bundle)
                if core_id and registration:
                    compare_registration(core_id, registration)
                registration = registration or core_id
            if actual == release and (not dual or core_version == release):
                compare_registration(previous, registration)
                event(
                    "inventory",
                    bundle=bundle,
                    version=version,
                    build=build,
                    present=build is not None,
                    instance_checked=previous is not None,
                    instance_available=registration is not None,
                    checked="installer+CoreDevice" if dual else "installer",
                )
                return registration
            if attempt < 3:
                time.sleep(1)
        raise Refused("postcondition not satisfied by app inventory")

    def install(self, pkg, upgrade=False):
        self.eligible(pkg)
        verb = "upgrade" if upgrade else "install"
        self.assert_target()
        fields = dict(bundle=pkg.bundle, sha256=pkg.digest, version=pkg.version, build=pkg.build)
        if self.use_core:
            with verified_app(pkg.path) as (current, app):
                need(current == pkg, "staged app differs from the authorized input")
                self.eligible(current)
                exe = plistlib.loads((app / "Info.plist").read_bytes())["CFBundleExecutable"]
                need(os.access(app / exe, os.X_OK), "missing bundle executable permission")
                event(verb + "_requested", installer="devicectl", **fields)
                # CoreDevice performs an in-place upgrade using its install verb.
                # Never uninstall an old build or retry through another client.
                result = self.request(["install", "app"], [app], 170)
                registration = installed_by_core(result, pkg.bundle)
                event(verb + "_service_complete", installer="devicectl", inventory_checked=False)
                return registration
        event(verb + "_requested", installer="ideviceinstaller", **fields)
        r = command(["ideviceinstaller", "-u", self.locator, verb, pkg.path], limit=170, check=False)
        installer_complete(verb, r)
        return None

    def remove(self, pkg):
        self.assert_target()
        if self.use_core:
            event("uninstall_requested", installer="devicectl", bundle=pkg.bundle)
            self.request(["uninstall", "app"], [pkg.bundle], 55)
            event("uninstall_service_complete", installer="devicectl", inventory_checked=False)
            return
        event("uninstall_requested", installer="ideviceinstaller", bundle=pkg.bundle)
        r = command(
            ["ideviceinstaller", "-u", self.locator, "uninstall", pkg.bundle], limit=55, check=False
        )
        installer_complete("uninstall", r)

    def launch(self, bundle, *, restart=False, request=None):
        args = ["--terminate-existing"] if restart else []
        if request is not None:
            need(
                bundle == BUNDLE and type(request) is uuid.UUID and request.version == 4,
                "unexpected launch request",
            )
            args += ["--environment-variables", json.dumps({"K70_D6_FOREGROUND_REQUEST": str(request)})]
        args += ["--activate", bundle]
        result = self.request(["process", "launch"], args, 35)
        pid = result.get("process", {}).get("processIdentifier")
        need(type(pid) is int and pid > 1, "missing launch PID")
        event("launch_requested", bundle=bundle, pid=pid, restart=restart)
        return pid

    def read_probe(self, name):
        need(name in (PROBE_FILE, MARKER_FILE), "unauthorized app data path")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "value.json"
            self.request(
                ["copy", "from"],
                [
                    "--domain-type",
                    "appDataContainer",
                    "--domain-identifier",
                    BUNDLE,
                    "--source",
                    name,
                    "--destination",
                    p,
                ],
            )
            need(
                not p.is_symlink() and p.is_file() and 0 < p.stat().st_size < 2048, "unexpected marker file"
            )
            return json.loads(p.read_bytes())


def check_marker(marker, *, count, first, latest, installation):
    need(
        type(marker) is dict and set(marker) == {"installation", "launches", "firstBuild", "latestBuild"},
        "marker schema",
    )
    need(
        all(type(marker[k]) is int for k in ("firstBuild", "latestBuild", "launches"))
        and (marker["firstBuild"], marker["latestBuild"], marker["launches"]) == (first, latest, count),
        "marker values",
    )
    need(isinstance(marker["installation"], str), "invalid test installation")
    token = uuid.UUID(marker["installation"])
    need(token.version == 4 and (installation is None or installation == token), "installation changed")
    return token


def executable_id(build):
    need(str(build) in ("1", "2"), "unsupported test executable")
    return f"K70-D6-Executable-Release-{build}"


def check_probe(marker, receipt, *, pid, count, first, latest, previous, installation, request):
    token = check_marker(marker, count=count, first=first, latest=latest, installation=installation)
    need(
        type(receipt) is dict
        and set(receipt) <= set(("active", "marker", "previousBuild", "pid", "launchRequest", "executable"))
        and receipt.get("executable") == executable_id(latest)
        and type(request) is uuid.UUID
        and request.version == 4
        and type(receipt.get("launchRequest")) is str
        and receipt["launchRequest"].lower() == str(request)
        and receipt.get("active") is True
        and type(receipt.get("pid")) is int
        and receipt["pid"] == pid
        and receipt.get("marker") == marker
        and receipt.get("previousBuild") == previous
        and type(receipt.get("previousBuild")) is type(previous),
        "no matching foreground receipt",
    )
    return token


def read_foreground(device, pkg, *, count, first, previous, installation, request, pid):
    # The first launch can take longer than a warm start. Poll only the
    # foreground receipt, never send a second launch to disguise a failure.
    for attempt, delay in enumerate((1.3, 1.4, 2.0, 3.0)):
        time.sleep(delay)
        try:
            receipt = device.read_probe(PROBE_FILE)
        except Refused:
            device.assert_target()
            if attempt == 3:
                raise
            continue
        if type(receipt) is dict and str(receipt.get("launchRequest", "")).lower() == str(request):
            break
    else:
        raise Refused("no fresh foreground receipt")
    marker = device.read_probe(MARKER_FILE)
    token = check_probe(
        marker,
        receipt,
        pid=pid,
        count=count,
        first=first,
        latest=int(pkg.build),
        previous=previous,
        installation=installation,
        request=request,
    )
    event(
        "foreground_verified",
        build=pkg.build,
        pid=pid,
        launches=count,
        container_readback=True,
        current_launch_confirmed=True,
        executable_verified=True,
        installation_retained=installation is not None,
        previous_build=previous,
    )
    return token, pid


def private_copy(path, tmp, slot):
    need(path.is_file() and not path.is_symlink() and path.suffix.lower() == ".ipa", "regular IPA required")
    need(0 < path.stat().st_size <= 512 * 1024**2, "IPA too large")
    dst = tmp / (str(slot) + ".ipa")
    with path.open("rb") as src, dst.open("xb") as out:
        shutil.copyfileobj(src, out)
    return inspect(dst)


def lease_path(device, pkg):
    return DATA / (hashlib.sha256((device.key + "/" + pkg.bundle).encode()).hexdigest() + ".json")


def pending_path(device, pkg):
    return lease_path(device, pkg).with_suffix(".pending.json")


def ensure_settled(device, pkg):
    path = pending_path(device, pkg)
    need(not path.exists() and not path.is_symlink(), "unverified service receipt, run reconcile first")


def package_key(device, pkg):
    return dict(
        sha256=pkg.digest, bundle=pkg.bundle, version=pkg.version, build=pkg.build, device=device.key
    )


def read_record(path):
    need(path.is_file() and not path.is_symlink(), "no private test record")
    stat = path.stat()
    need(
        stat.st_uid == os.getuid()
        and stat.st_nlink == 1
        and not stat.st_mode & 0o077
        and 0 < stat.st_size < 4096,
        "untrusted test record permissions or size",
    )
    record = json.loads(path.read_bytes())
    need(type(record) is dict, "invalid test record")
    return record


def save_record(path, record):
    data = json.dumps(record, separators=(",", ":")).encode()
    need(len(data) < 4096, "oversize test record")
    with tempfile.NamedTemporaryFile(mode="wb", dir=DATA, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def prepare_leases():
    DATA.mkdir(mode=0o700, exist_ok=True)
    need(
        not DATA.is_symlink() and DATA.stat().st_uid == os.getuid() and not DATA.stat().st_mode & 0o077,
        "private test record permissions",
    )
    # A read-only or full host volume must not leave an untracked install.
    with tempfile.NamedTemporaryFile(mode="wb", dir=DATA) as trial:
        trial.write(bytes(8192))
        trial.flush()
        os.fsync(trial.fileno())


def owns(device, pkg):
    ensure_settled(device, pkg)
    receipt = read_record(lease_path(device, pkg))
    history = receipt.pop("launch", None)
    previous = receipt.pop("registration", None)
    need(receipt == package_key(device, pkg), "package differs from test install")
    device.expect(pkg.bundle, pkg.release, previous=previous)
    if history is not None:
        # Also check this before running the upgraded build. It must not be
        # able to silently create a replacement marker in an empty container.
        need(pkg.bundle == BUNDLE and pkg.development, "unexpected application history")
        device.xcode()
        check_marker(
            device.read_probe(MARKER_FILE),
            count=history["launches"],
            first=history["firstBuild"],
            latest=history["latestBuild"],
            installation=uuid.UUID(history["installation"]),
        )
        event(
            "existing_container_verified", launches=history["launches"], last_build=history["latestBuild"]
        )
    return history


def remember(device, pkg, history, registration):
    save_record(
        lease_path(device, pkg), dict(package_key(device, pkg), launch=history, registration=registration)
    )


def record_completion(device, pkg, action, history=None, **details):
    # This is written only after a real Complete callback or a launch PID.
    # It is not final proof. A lost connection during readback must not
    # cause a duplicate upgrade, launch or deletion on the next attempt.
    ensure_settled(device, pkg)
    save_record(
        pending_path(device, pkg),
        dict(
            package=package_key(device, pkg),
            operation=action,
            history=history,
            details=details,
            acknowledged=True,
        ),
    )


def reconcile(device, pkg, *, resume=False):
    """Retry only evidence reads. No installer mutation, relaunch, or pairing."""
    path = pending_path(device, pkg)
    record = read_record(path)
    action = record.get("operation")
    need(
        record.get("acknowledged") is True
        and record.get("package") == package_key(device, pkg)
        and action in ("install", "upgrade", "launch", "uninstall"),
        "unrecognized or unrelated service receipt",
    )
    details = record["details"]
    history = record["history"]
    dual = resume or action == "launch" or details.get("dual") is True
    if dual and (resume or not hasattr(device, "core")):
        device.xcode()
    registration = device.expect(
        pkg.bundle,
        None if action == "uninstall" else pkg.release,
        dual,
        previous=details.get("registration"),
    )
    if action == "uninstall":
        lease = lease_path(device, pkg)
        if lease.exists() or lease.is_symlink():
            previous = read_record(lease)
            previous.pop("launch", None)
            previous.pop("registration", None)
            need(previous == package_key(device, pkg), "local install changed")
            lease.unlink()
        event("uninstalled", bundle=pkg.bundle, absent=True)
    else:
        if action == "launch":
            need(
                pkg.bundle == BUNDLE and pkg.development and pkg.build.isdecimal(),
                "not the foreground test app",
            )
            first = history["firstBuild"] if history else int(pkg.build)
            n = history["launches"] + 1 if history else 1
            pid = details["pid"]
            need(
                type(pid) is int and pid > 1 and (not history or pid != history["pid"]),
                "same or invalid process",
            )
            token, pid = read_foreground(
                device,
                pkg,
                count=n,
                first=first,
                previous=history["latestBuild"] if history else None,
                installation=uuid.UUID(history["installation"]) if history else None,
                request=uuid.UUID(details["request"]),
                pid=pid,
            )
            history = dict(
                installation=str(token), launches=n, pid=pid, firstBuild=first, latestBuild=int(pkg.build)
            )
        remember(device, pkg, history, registration)
    path.unlink()
    event(
        "verified",
        operation=action,
        bundle=pkg.bundle,
        version=pkg.version,
        build=pkg.build,
        resumed=resume,
    )
    # Keep the private marker in memory until the cross-step checks finish.
    # Do not print raw installation or challenge identifiers.
    return dict(operation=action, build=pkg.build, digest=pkg.digest, dual=dual, history=history)


def start(device, pkg, *, dual=False):
    device.eligible(pkg)
    ensure_settled(device, pkg)
    device.expect(pkg.bundle, None, dual)
    prepare_leases()
    assigned = device.install(pkg)
    record_completion(device, pkg, "install", dual=dual or device.use_core, registration=assigned)
    return reconcile(device, pkg)


def advance(device, old, new, *, dual=False):
    upgrade_pair(old, new)
    device.eligible(new)
    history = owns(device, old)
    prepare_leases()
    assigned = device.install(new, upgrade=True)
    record_completion(device, new, "upgrade", history, dual=dual or device.use_core, registration=assigned)
    return reconcile(device, new)


def launch_individual(device, pkg, *, expected_count=None):
    history = owns(device, pkg)
    device.xcode()
    previous = read_record(lease_path(device, pkg)).get("registration")
    if pkg.bundle != BUNDLE or not pkg.development:
        device.expect(pkg.bundle, pkg.release, True, previous=previous)
        device.launch(pkg.bundle)
        event("launch_dispatch_only", foreground_and_functional_check=False)
        return
    need(pkg.build.isdecimal(), "D6Container requires an integer build")
    prepare_leases()
    n = history["launches"] + 1 if history else 1
    need(expected_count is None or n == expected_count, "unexpected host test history")
    current = device.expect(pkg.bundle, pkg.release, True, previous=previous)
    request = uuid.uuid4()
    pid = device.launch(pkg.bundle, restart=n > 1, request=request)
    record_completion(device, pkg, "launch", history, pid=pid, request=str(request), registration=current)
    return reconcile(device, pkg)


def remove(device, pkg, dual=False):
    owns(device, pkg)
    prepare_leases()
    device.remove(pkg)
    record_completion(device, pkg, "uninstall", dual=dual or device.use_core)
    return reconcile(device, pkg)


def check_cycle_before_removal(one, two, steps):
    """Cross-check independently read service receipts before removing the test container."""
    expected = (("install", one), ("launch", one), ("launch", one), ("upgrade", two), ("launch", two))
    need(len(steps) == len(expected), "incomplete lifecycle")
    for step, (op, pkg) in zip(steps, expected, strict=True):
        need(
            type(step) is dict
            and step["operation"] == op
            and step["digest"] == pkg.digest
            and step["build"] == pkg.build
            and step["dual"] is True,
            "unmatched lifecycle step",
        )
    launches = [s["history"] for s in steps if s["operation"] == "launch"]
    need(steps[0]["history"] is None and steps[3]["history"] == launches[1], "wrong upgrade source")
    need(
        all(isinstance(h, dict) and type(h["pid"]) is int and h["pid"] > 1 for h in launches),
        "invalid launch evidence",
    )
    pids = [h["pid"] for h in launches]
    need(len(set(pids)) == len(pids), "process reused during lifecycle")
    token = None
    for n, (h, build) in enumerate(zip(launches, (one.build, one.build, two.build), strict=True), 1):
        marker = {key: h[key] for key in ("installation", "launches", "firstBuild", "latestBuild")}
        token = check_marker(marker, count=n, first=int(one.build), latest=int(build), installation=token)
    return dict(
        active_launches=len(launches),
        launch_pids=pids,
        container_readbacks=launches[-1]["launches"],
        builds=[h["latestBuild"] for h in launches],
        install_digest=steps[0]["digest"],
        upgrade_digest=steps[3]["digest"],
        relaunch=pids[0] != pids[1],
        upgrade_preserved=launches[-1]["installation"] == launches[0]["installation"],
    )


def exercise(device, one, two):
    upgrade_pair(one, two)
    need(
        one.bundle == BUNDLE
        and one.build == "1"
        and two.build == "2"
        and one.development
        and two.development,
        "cycle needs both signed D6Container development builds",
    )
    device.eligible(one)
    device.eligible(two)
    device.xcode()
    need(device.developer_mode is True, "developer mode not confirmed for development test")
    result = [start(device, one, dual=True)]
    result.append(launch_individual(device, one, expected_count=1))
    result.append(launch_individual(device, one, expected_count=2))
    result.append(advance(device, one, two, dual=True))
    result.append(launch_individual(device, two, expected_count=3))
    proof = check_cycle_before_removal(one, two, result)
    final = remove(device, two, True)
    need(
        final["operation"] == "uninstall" and final["digest"] == two.digest and final["dual"] is True,
        "unverified removal",
    )
    ensure_settled(device, two)
    need(not lease_path(device, two).exists(), "local receipt still present")
    event("cycle_complete", **proof, uninstall_and_recheck=final["dual"])


def preflight(device, one, two):
    """Readiness for a fresh install and launch, without submitting the package."""
    packages = (one, two) if two is not None else (one,)
    for pkg in packages:
        event("coverage", **pkg.public(device.udid))
    for pkg in packages:
        device.eligible(pkg)
    ensure_settled(device, one)
    device.expect(one.bundle, None)
    device.xcode()
    if one.development:
        need(device.developer_mode is True, "developer mode not confirmed for development test")
    device.expect(one.bundle, None, True)
    event(
        "preflight_complete",
        bundle=one.bundle,
        packages=len(packages),
        inventory_checked=True,
        install_request_sent=False,
        installation_verified=False,
        launch_verified=False,
    )


def build_pair(device, dest):
    counts, choices = local_profiles(BUNDLE, device.udid)
    event("local_provisioning", **counts)
    options = [p for p in choices if p[0]["Entitlements"].get("get-task-allow") is True]
    need(
        len(options) == 1,
        "need one installed development profile and identity covering K70 and D6Container",
    )
    profile, cert = options[0]
    need(not dest.exists() and not dest.is_symlink(), "refusing to replace a build directory")
    dest.mkdir(mode=0o700, parents=True)
    result = []
    for v in ("1", "2"):
        device.assert_target()
        with tempfile.TemporaryDirectory() as work:
            staging = Path(work)
            derived = staging / "derived"
            command(
                [
                    "xcodebuild",
                    "-project",
                    APP / "D6Container.xcodeproj",
                    "-scheme",
                    "D6Container",
                    "-configuration",
                    "Release",
                    "-sdk",
                    "iphoneos",
                    "-destination",
                    "generic/platform=iOS",
                    "-derivedDataPath",
                    derived,
                    "-disableAutomaticPackageResolution",
                    "CODE_SIGN_STYLE=Manual",
                    "DEPLOYMENT_POSTPROCESSING=YES",
                    "STRIP_INSTALLED_PRODUCT=YES",
                    "STRIP_STYLE=debugging",
                    "SWIFT_ACTIVE_COMPILATION_CONDITIONS=D6_RELEASE_" + v,
                    "DEVELOPMENT_TEAM=" + profile["TeamIdentifier"][0],
                    "PROVISIONING_PROFILE_SPECIFIER=" + profile["UUID"],
                    "CODE_SIGN_IDENTITY=" + cert,
                    "CURRENT_PROJECT_VERSION=" + v,
                    "build",
                ],
                limit=210,
            )
            app = derived / "Build/Products/Release-iphoneos/D6Container.app"
            need(
                app.is_dir() and not any(f.is_symlink() for f in app.rglob("*")),
                "unexpected build products",
            )
            binary = (app / "D6Container").read_bytes()
            need(
                executable_id(v).encode() in binary and executable_id(3 - int(v)).encode() not in binary,
                "wrong compiled test version",
            )
            tmp = staging / "test.ipa"
            with zipfile.ZipFile(tmp, "x", compression=zipfile.ZIP_DEFLATED) as z:
                for f in sorted(app.rglob("*")):
                    if f.is_file():
                        z.write(f, str(Path("Payload") / f.relative_to(app.parent)))
            pkg = inspect(tmp)
            device.eligible(pkg)
            need(pkg.bundle == BUNDLE and pkg.build == v and pkg.development, "unexpected signed build")
            product = dest / ("D6Container-" + v + ".ipa")
            with product.open("xb") as out, tmp.open("rb") as src:
                shutil.copyfileobj(src, out)
            need(sha(product) == pkg.digest, "archive copy mismatch")
            result.append(pkg)
            event("signed_build", **pkg.public(device.udid))
    upgrade_pair(*result)


def parse(argv):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(required=True, dest="action")
    sub.add_parser("status", help="read only, never pair")
    check = sub.add_parser(
        "preflight",
        help="check paired K70, profile coverage and fresh-install eligibility without installing",
    )
    check.add_argument("ipa", type=Path)
    check.add_argument("new", type=Path, nargs="?")
    sub.add_parser("build-pair", help="manual Xcode signing with an eligible local profile").add_argument(
        "dest", type=Path
    )
    for op in (
        "inspect",
        "inspect-upgrade",
        "install",
        "launch",
        "upgrade",
        "uninstall",
        "cycle",
        "reconcile",
    ):
        parser = sub.add_parser(op)
        if op in ("install", "upgrade", "uninstall", "cycle"):
            parser.add_argument(
                "--installer",
                choices=("ideviceinstaller", "devicectl"),
                default="ideviceinstaller",
                help="use one explicit system client, no automatic retries",
            )
        parser.add_argument("ipa", type=Path)
        if op in ("inspect-upgrade", "upgrade", "cycle"):
            parser.add_argument("new", type=Path)
    return cli.parse_args(argv)


def run(args):
    if args.action == "status":
        profiles, _ = local_profiles()
        event("local_provisioning", **profiles)
        device = Device()
        event("profile_match", **local_profiles(BUNDLE, device.udid)[0])
        event("app_inventory", bundle=BUNDLE, installed=device.lookup(BUNDLE) is not None)
        device.xcode()
        return 0
    if args.action == "build-pair":
        build_pair(Device(), args.dest)
        return 0
    with tempfile.TemporaryDirectory() as root:
        a = private_copy(args.ipa, Path(root), 1)
        event("archive", **a.public())
        if args.action == "inspect":
            return 0
        b = None
        if args.action in ("inspect-upgrade", "upgrade", "cycle") or (
            args.action == "preflight" and args.new is not None
        ):
            b = private_copy(args.new, Path(root), 2)
            event("archive", **b.public())
            upgrade_pair(a, b)
            if args.action == "inspect-upgrade":
                event(
                    "offline_upgrade_pair",
                    bundle=a.bundle,
                    common_devices=len(a.devices & b.devices),
                    target_covered=None,
                    device_install_verified=False,
                )
                return 0
        device = Device(getattr(args, "installer", "ideviceinstaller"))
        if args.action == "preflight":
            preflight(device, a, b)
        elif args.action == "cycle":
            exercise(device, a, b)
        elif args.action == "install":
            start(device, a)
        elif args.action == "launch":
            launch_individual(device, a)
        elif args.action == "upgrade":
            advance(device, a, b)
        elif args.action == "uninstall":
            remove(device, a)
        elif args.action == "reconcile":
            prepare_leases()
            reconcile(device, a, resume=True)
    return 0


def main(argv):
    os.umask(0o077)
    args = parse(argv)
    try:
        return (
            run(args) if args.action in ("inspect", "inspect-upgrade") else locked_main(lambda: run(args))
        )
    except Refused as e:
        event("blocked", reason=str(e))
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OSError,
        zipfile.BadZipFile,
        RuntimeError,
    ) as e:
        event("inconclusive", reason=type(e).__name__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
