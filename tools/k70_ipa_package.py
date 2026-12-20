"""Inspect authorized iPhone test packages. No network, signing, device or account changes."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from cryptography import x509

BUNDLE = "local.vermeer.D6Container"
ROOTS = "/System/Library/Keychains/SystemRootCertificates.keychain"
LIMIT = 512 * 1024 * 1024


class Refused(RuntimeError):
    """A short diagnostic without paths, device IDs, entitlement values or account names."""


def need(condition, reason):
    if not condition:
        raise Refused(reason)


def command(argv, *, data=None, limit=30, check=True):
    try:
        r = subprocess.run(
            list(map(str, argv)),
            input=data,
            capture_output=True,
            timeout=limit,
            env={k: v for k, v in os.environ.items() if not k.startswith("DEVICECTL_CHILD_")},
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(Path(argv[0]).name + " unavailable or timed out") from e
    if check:
        need(r.returncode == 0, Path(argv[0]).name + " failed (" + str(r.returncode) + ")")
    return r


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def norm(s):
    return str(s or "").lower().replace("-", "")


def provision(raw: bytes):
    # Validate the CMS chain against Apple roots from the OS, not identities in
    # the user's login keychain. Apple's on-device policy remains authoritative.
    need(0 < len(raw) <= 4 * 1024**2, "profile size")
    with tempfile.TemporaryDirectory() as d:
        ca = Path(d) / "apple.pem"
        signer = Path(d) / "signer.pem"
        ca.write_bytes(
            command(
                ["/usr/bin/security", "find-certificate", "-a", "-p", "-c", "Apple Root CA", ROOTS]
            ).stdout
        )
        need(b"BEGIN CERTIFICATE" in ca.read_bytes(), "Apple system roots unavailable")
        out = command(
            [
                "/usr/bin/openssl",
                "smime",
                "-verify",
                "-inform",
                "DER",
                "-purpose",
                "any",
                "-CAfile",
                ca,
                "-signer",
                signer,
            ],
            data=raw,
            check=False,
        )
        need(out.returncode == 0 and signer.is_file(), "profile CMS verification failed")
        certs = x509.load_pem_x509_certificates(signer.read_bytes())
        need(len(certs) == 1, "unexpected CMS signers")
        names = certs[0].subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
        need(
            len(names) == 1 and names[0].value == "Apple iPhone OS Provisioning Profile Signing",
            "not an iOS test profile signer",
        )
        profile = plistlib.loads(out.stdout)
    now = dt.datetime.now(dt.UTC).replace(tzinfo=None)
    need(isinstance(profile, dict) and "iOS" in profile.get("Platform", []), "not iOS provisioning")
    need(profile["CreationDate"] <= now < profile["ExpirationDate"], "profile not current")
    need(
        profile.get("ProvisionedDevices") and not profile.get("ProvisionsAllDevices"),
        "this tool requires device-specific provisioning",
    )
    need(
        len(profile.get("TeamIdentifier", [])) == 1 and profile.get("DeveloperCertificates"),
        "profile signer list",
    )
    return profile


def covers(actual, grant):
    if type(actual) is not type(grant):
        return False
    if isinstance(actual, str):
        return actual == grant or (
            grant.endswith("*") and grant.count("*") == 1 and actual.startswith(grant[:-1])
        )
    if isinstance(actual, list):
        return all(any(covers(v, g) for g in grant) for v in actual)
    if isinstance(actual, dict):
        return all(k in grant and covers(v, grant[k]) for k, v in actual.items())
    return actual == grant


def allowed_bundle(profile, bundle):
    app = profile.get("Entitlements", {}).get("application-identifier")
    return any(
        covers(prefix + "." + bundle, app) for prefix in profile.get("ApplicationIdentifierPrefix", [])
    )


def device_in(profile, udid):
    return bool(udid) and any(norm(u) == norm(udid) for u in profile["ProvisionedDevices"])


def numeric_version(v):
    need(
        isinstance(v, str) and re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){0,2}", v),
        "invalid numeric version",
    )
    parts = list(map(int, v.split(".")))
    return tuple(parts + [0] * (3 - len(parts)))


def inspect_zip(z):
    items = z.infolist()
    need(0 < len(items) <= 12000 and sum(i.file_size for i in items) <= LIMIT, "package expansion limit")
    seen = set()
    for i in items:
        name = i.filename[:-1] if i.filename.endswith("/") else i.filename
        key = unicodedata.normalize("NFC", name).casefold()
        need(
            i.orig_filename == i.filename
            and key not in seen
            and name
            and "\\" not in name
            and ":" not in name
            and not any(ord(c) < 32 for c in name)
            and not set(name.split("/")) & {"", ".", ".."},
            "unsafe or duplicate archive path",
        )
        if key.split("/", 1)[0] == "payload":
            need(i.filename.startswith("Payload/"), "ambiguous payload directory")
        seen.add(key)
        kind = stat.S_IFMT(i.external_attr >> 16)
        need(
            not (i.flag_bits & 1)
            and i.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
            and kind in (0, stat.S_IFDIR if i.is_dir() else stat.S_IFREG),
            "unsupported archive entry",
        )
    apps = [i.filename[:-11] for i in items if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", i.filename)]
    need(len(apps) == 1, "expected one application")
    need(
        all(
            i.filename == "Payload/"
            or not i.filename.startswith("Payload/")
            or i.filename.startswith(apps[0] + "/")
            for i in items
        ),
        "unexpected second payload",
    )
    return apps[0]


def extract(z, tmp):
    app = inspect_zip(z)
    for i in z.infolist():
        if i.is_dir() or not i.filename.startswith(app + "/"):
            continue
        p = tmp / i.filename
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with z.open(i) as src, p.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        need(p.stat().st_size == i.file_size, "short archive member")
        p.chmod(0o700 if (i.external_attr >> 16) & 0o111 else 0o600)
    return tmp / app


@dataclass(frozen=True)
class Package:
    path: Path
    digest: str
    bundle: str
    build: str
    version: str
    minimum: str
    team: str = field(repr=False)
    app_id: str = field(repr=False)
    devices: frozenset[str] = field(repr=False)
    profiles: int = 1
    development: bool = False

    @property
    def release(self):
        return self.version, self.build

    def public(self, udid=None):
        return dict(
            sha256=self.digest,
            bundle=self.bundle,
            build=self.build,
            version=self.version,
            minimum_ios=self.minimum,
            profiles_verified=self.profiles,
            development=self.development,
            common_devices=len(self.devices),
            target_covered=None if not udid else norm(udid) in self.devices,
            profile_apple_root=True,
            code_signature_strict=True,
            device_install_verified=False,
        )


def check_bundle(app, cert_dir):
    info = plistlib.loads((app / "Info.plist").read_bytes())
    bundle = info["CFBundleIdentifier"]
    exe = info["CFBundleExecutable"]
    need(
        re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", bundle) and len(bundle) <= 255,
        "invalid bundle identifier",
    )
    need(
        isinstance(exe, str) and exe not in ("", ".", "..") and "/" not in exe and (app / exe).is_file(),
        "application executable",
    )
    platforms = info["CFBundleSupportedPlatforms"]
    families = info["UIDeviceFamily"]
    need(
        type(platforms) is list
        and "iPhoneOS" in platforms
        and type(families) is list
        and all(type(f) is int for f in families)
        and 1 in families,
        "requires iPhone build",
    )
    need(numeric_version(info["MinimumOSVersion"]) <= numeric_version("27.0.1"), "minimum iOS too high")
    arch = command(["xcrun", "lipo", "-archs", app / exe]).stdout.split()
    build = command(["xcrun", "vtool", "-show-build", app / exe]).stdout
    need(
        b"arm64" in arch and re.search(rb"\bplatform\s+IOS\s", build) and b"IOSSIMULATOR" not in build,
        "requires iOS arm64",
    )
    need((app / "embedded.mobileprovision").is_file(), "missing device profile")
    prof = provision((app / "embedded.mobileprovision").read_bytes())
    need(allowed_bundle(prof, bundle), "profile bundle mismatch")
    command(["/usr/bin/codesign", "--verify", "--strict", "--deep", "-R=anchor apple generic", app])
    cert_dir.mkdir()
    command(["/usr/bin/codesign", "-d", "--extract-certificates=" + str(cert_dir / "leaf-"), app])
    leaf = (cert_dir / "leaf-0").read_bytes()
    need(leaf in prof["DeveloperCertificates"], "code signer not in profile")
    cert = x509.load_der_x509_certificate(leaf)
    need(
        cert.not_valid_before_utc <= dt.datetime.now(dt.UTC) < cert.not_valid_after_utc,
        "expired signing certificate",
    )
    team = prof["TeamIdentifier"][0]
    need(
        any(
            x.value == team
            for x in cert.subject.get_attributes_for_oid(x509.NameOID.ORGANIZATIONAL_UNIT_NAME)
        ),
        "team not in signing certificate",
    )
    ent = plistlib.loads(command(["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", app]).stdout)
    app_id = ent["application-identifier"]
    need(
        any(pre + "." + bundle == app_id for pre in prof["ApplicationIdentifierPrefix"]),
        "signed bundle mismatch",
    )
    need(ent.get("com.apple.developer.team-identifier") == team, "code signing team mismatch")
    need(covers(ent, prof["Entitlements"]), "unsupported entitlement or profile mismatch")
    return (
        info,
        team,
        app_id,
        frozenset(map(norm, prof["ProvisionedDevices"])),
        bool(ent.get("get-task-allow")),
    )


@contextmanager
def verified_app(path):
    """Keep the exact bundle verified below available for a single CoreDevice submission."""
    path = Path(path)
    need(
        path.is_file()
        and not path.is_symlink()
        and 0 < path.stat().st_size <= LIMIT
        and path.suffix.lower() == ".ipa",
        "IPA must be a local regular file",
    )
    digest = sha(path)
    with tempfile.TemporaryDirectory() as d, zipfile.ZipFile(path) as z:
        tmp = Path(d)
        app = extract(z, tmp)
        need(not list(app.rglob("*.app")), "nested apps require separate review")
        info, team, app_id, devices, dev = check_bundle(app, tmp / "main-signer")
        need(info.get("CFBundlePackageType") == "APPL", "not an iOS application")
        plugins = list(app.rglob("*.appex"))
        for i, extension in enumerate(plugins):
            e, et, _, other, ed = check_bundle(extension, tmp / ("ext-" + str(i)))
            need(
                e["CFBundleIdentifier"].startswith(info["CFBundleIdentifier"] + ".")
                and et == team
                and ed == dev,
                "extension differs in scope",
            )
            devices = devices.intersection(other)
        need(devices and digest == sha(path), "no common authorized devices or archive changed")
        numeric_version(info["CFBundleVersion"])
        numeric_version(info["CFBundleShortVersionString"])
        package = Package(
            path,
            digest,
            info["CFBundleIdentifier"],
            info["CFBundleVersion"],
            info["CFBundleShortVersionString"],
            info["MinimumOSVersion"],
            team,
            app_id,
            devices,
            1 + len(plugins),
            dev,
        )
        yield package, app


def inspect(path):
    with verified_app(path) as (package, _):
        return package


def upgrade_pair(first, second):
    need(
        first.team == second.team and first.bundle == second.bundle and first.app_id == second.app_id,
        "different signed application",
    )
    # An iOS release may restart its build counter. Compare release first,
    # then build within the same release. The installer query verifies both.
    old = tuple(map(numeric_version, first.release))
    new = tuple(map(numeric_version, second.release))
    need(first.digest != second.digest and old < new, "version and build did not advance")
    need(
        first.development == second.development and bool(first.devices & second.devices),
        "incompatible distribution",
    )


def local_profiles(bundle=BUNDLE, udid=None):
    ids = command(["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"]).stdout
    ids = {v.lower().decode() for v in re.findall(rb"\b[a-fA-F0-9]{40}\b", ids)}
    dirs = (
        "Library/MobileDevice/Provisioning Profiles",
        "Library/Developer/Xcode/UserData/Provisioning Profiles",
    )
    counts = dict(
        identities=len(ids), local=0, verified=0, bundle=0, with_identity=0, target=None if not udid else 0
    )
    choices = []
    for d in dirs:
        for file in sorted((Path.home() / d).glob("*.mobileprovision")):
            if file.is_symlink() or not file.is_file() or file.stat().st_size > 4 * 1024**2:
                continue
            counts["local"] += 1
            try:
                profile = provision(file.read_bytes())
            except (Refused, ValueError, KeyError, TypeError):
                continue
            counts["verified"] += 1
            if not allowed_bundle(profile, bundle):
                continue
            counts["bundle"] += 1
            matched = [c for c in profile["DeveloperCertificates"] if hashlib.sha1(c).hexdigest() in ids]
            if not matched:
                continue
            counts["with_identity"] += 1
            if not device_in(profile, udid):
                continue
            counts["target"] += 1
            for cert in matched:
                choices.append((profile, hashlib.sha1(cert).hexdigest()))
    return counts, choices


if __name__ == "__main__":
    import argparse

    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ipa", type=Path, nargs="?")
    args = cli.parse_args()
    try:
        result = inspect(args.ipa).public() if args.ipa else local_profiles()[0]
        print(json.dumps(result, indent=2))
    except Refused as e:
        raise SystemExit(str(e)) from None
    except (KeyError, ValueError, TypeError, OSError, zipfile.BadZipFile) as e:
        raise SystemExit(type(e).__name__ + " malformed package") from None
