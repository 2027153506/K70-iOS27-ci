"""Host-only rejection tests. No transport, signing, pairing or app installation."""

import contextlib
import dataclasses
import io
import plistlib
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import k70_ipa as cli
from k70_ipa import (
    check_probe,
    core_release,
    installer_complete,
    installer_inventory,
    inventory_release,
    inventory_version,
    same_id,
    udid_shape,
)
from k70_ipa_package import (
    BUNDLE,
    Package,
    Refused,
    allowed_bundle,
    covers,
    device_in,
    inspect_zip,
    numeric_version,
    upgrade_pair,
)


class FileTests(unittest.TestCase):
    def test_lifecycle_must_be_consistent_before_removal(self):
        # Pure parser inputs for a host unit test. Never serialized as device evidence.
        first = Package(Path("local"), "first", BUNDLE, "1", "1.0", "16.6", "t", "id", frozenset({"a"}))
        second = dataclasses.replace(first, digest="second", build="2")
        token = str(uuid.uuid4())

        def launch(pid, count, build):
            return dict(pid=pid, installation=token, firstBuild=1, latestBuild=build, launches=count)

        def step(op, pkg, history):
            return dict(operation=op, build=pkg.build, digest=pkg.digest, dual=True, history=history)

        cold = launch(31, 1, 1)
        restart = launch(32, 2, 1)
        revised = launch(33, 3, 2)
        rows = [
            step("install", first, None),
            step("launch", first, cold),
            step("launch", first, restart),
            step("upgrade", second, restart.copy()),
            step("launch", second, revised),
        ]
        verify = cli.check_cycle_before_removal
        self.assertEqual(verify(first, second, rows)["builds"], [1, 1, 2])
        for bad in (rows[:-1], rows[::-1], rows + [rows[-1]]):
            with self.assertRaises(Refused):
                verify(first, second, bad)
        for index, change in (
            (0, dict(history=cold)),
            (0, dict(dual=False)),
            (3, dict(history=cold)),
            (2, dict(digest="second")),
            (4, dict(build="1")),
            (4, dict(history=revised | dict(installation=str(uuid.uuid4())))),
            (4, dict(history=revised | dict(pid=cold["pid"]))),
            (4, dict(history=revised | dict(latestBuild=1))),
            (4, dict(history=revised | dict(launches=1))),
        ):
            bad = rows.copy()
            bad[index] = bad[index] | change
            with self.assertRaises(Refused):
                verify(first, second, bad)

    def test_physical_installer_selection(self):
        for op in ("install", "cycle", "upgrade", "uninstall"):
            args = ["one.ipa"] + (["two.ipa"] if op in ("upgrade", "cycle") else [])
            self.assertEqual(cli.parse([op, *args]).installer, "ideviceinstaller")
            self.assertEqual(cli.parse([op, "--installer", "devicectl", *args]).installer, "devicectl")
        with self.assertRaises(Refused):
            cli.Device("unavailable")

    def test_core_application_receipt(self):
        directory = str(uuid.uuid4())
        path = "/private/var/containers/Bundle/Application/" + directory + "/My App.app/"
        reference = cli.registration_hash({"Path": path}, BUNDLE)
        for leading in ("file://", "file:///"):
            row = dict(bundleID=BUNDLE, installationURL=leading + path.replace(" ", "%20"))
            self.assertEqual(cli.installed_by_core({"installedApplications": [row]}, BUNDLE), reference)
        for bad in (
            None,
            {},
            {"installedApplications": None},
            {"installedApplications": []},
            {"installedApplications": [row, row]},
            {"installedApplications": [None]},
            {"installedApplications": [{"bundleID": "other"}]},
        ):
            with self.assertRaises(Refused):
                cli.installed_by_core(bad, BUNDLE)
        for url in ("https://example.com/app", "file://other" + path, "file://" + path + "?query", True):
            with self.assertRaises(Refused):
                cli.core_registration(url, BUNDLE)
        with self.assertRaises(Refused):
            cli.compare_registration(
                reference,
                cli.core_registration("file://" + path.replace(directory, str(uuid.uuid4())), BUNDLE),
            )

    def test_launch_has_no_unintended_app_arguments(self):
        output = Path("result.json")
        cmd = cli.core_command(
            ["device", "process", "launch"], 35, output, ["--device", "id", "--activate", BUNDLE]
        )
        self.assertEqual(cmd[:5], ["xcrun", "devicectl", "device", "process", "launch"])
        self.assertEqual(cmd[cmd.index("--json-output") + 1], output)
        self.assertEqual(cmd[cmd.index("--timeout") + 1], "35")
        self.assertEqual(cmd[-2:], ["--activate", BUNDLE])

    def test_same_version_reinstall_is_not_the_original_test(self):
        root = "/var/containers/Bundle/Application/"
        instance = str(uuid.uuid4())
        pathname = root + instance + "/Example.app"
        digest = cli.registration_hash({"Path": pathname}, BUNDLE)
        self.assertRegex(digest, "^[0-9a-f]{64}$")
        self.assertNotIn(instance, digest)
        self.assertIsNone(cli.registration_hash({}, BUNDLE))
        self.assertIsNone(cli.registration_hash({"Path": "/System/Applications/Example.app"}, BUNDLE))
        cli.compare_registration(digest, cli.registration_hash({"Path": "/private" + pathname}, BUNDLE))
        cli.compare_registration(
            digest, cli.registration_hash({"Path": pathname.replace(instance, instance.upper())}, BUNDLE)
        )
        for item in (
            None,
            cli.registration_hash({"Path": pathname}, "other.bundle"),
            cli.registration_hash({"Path": pathname.replace(instance, str(uuid.uuid4()))}, BUNDLE),
        ):
            with self.assertRaises(Refused):
                cli.compare_registration(digest, item)

    def test_marker_must_survive_before_upgrade_launch(self):
        token = uuid.uuid4()
        prior = dict(firstBuild=1, latestBuild=1, launches=2, installation=str(token))
        expected = dict(count=2, first=1, latest=1, installation=token)
        self.assertEqual(cli.check_marker(prior, **expected), token)
        for row in (
            None,
            {},
            prior | dict(installation=str(uuid.uuid4())),
            prior | dict(firstBuild=True),
            prior | dict(latestBuild=2),
            prior | dict(launches=1),
        ):
            with self.assertRaises(Refused):
                cli.check_marker(row, **expected)

    def test_inventory_error_cannot_prove_absence(self):
        empty = plistlib.dumps([])
        good = subprocess.CompletedProcess([], 0, empty, b"")
        self.assertIsNone(installer_inventory(good, BUNDLE))
        for result in (
            subprocess.CompletedProcess([], 1, empty, b""),
            subprocess.CompletedProcess([], 0, empty, b"ERROR: service interrupted"),
            subprocess.CompletedProcess([], 0, empty, b"connection closed"),
            subprocess.CompletedProcess([], 0, empty[:-8], b""),
            subprocess.CompletedProcess([], 0, b"", b""),
            subprocess.CompletedProcess([], 0, b" " * (256 * 1024) + empty, b""),
        ):
            with self.assertRaises(Refused):
                installer_inventory(result, BUNDLE)

    def test_private_record_scope(self):
        # Only filesystem operations. This object has no device transport.
        class Scope:
            key = "host-test"

        who = Scope()
        pkg = Package(Path("local"), "digest", BUNDLE, "1", "1.0", "16.6", "t", "id", frozenset({"a"}))
        old = cli.DATA
        with tempfile.TemporaryDirectory() as d:
            cli.DATA = Path(d) / "private"
            try:
                cli.prepare_leases()
                cli.ensure_settled(who, pkg)
                cli.record_completion(who, pkg, "install")
                self.assertFalse(cli.lease_path(who, pkg).exists())
                with self.assertRaises(Refused):
                    cli.ensure_settled(who, pkg)
                with self.assertRaises(Refused):
                    cli.reconcile(who, dataclasses.replace(pkg, digest="changed"))
                with self.assertRaises(Refused):
                    cli.record_completion(who, pkg, "upgrade")
                pending = cli.pending_path(who, pkg)
                record = cli.read_record(pending)
                cli.save_record(pending, record | dict(acknowledged=False))
                with self.assertRaises(Refused):
                    cli.reconcile(who, pkg)
                pending.chmod(0o644)
                with self.assertRaises(Refused):
                    cli.read_record(pending)
                pending.chmod(0o600)
                link = Path(d) / "link"
                link.symlink_to(pending)
                with self.assertRaises(Refused):
                    cli.read_record(link)
                self.assertFalse(cli.lease_path(who, pkg).exists())
            finally:
                cli.DATA = old

    def test_dual_release(self):
        data = dict(
            bundleIdentifier=BUNDLE, version="2.4.0", bundleVersion="1", appClip=False, removable=True
        )
        self.assertEqual(core_release([data], BUNDLE), ("2.4.0", "1"))
        self.assertIsNone(core_release([], BUNDLE))
        for invalid in (
            None,
            {},
            [None],
            [data, data],
            [data | dict(appClip=True)],
            [data | dict(removable=False)],
            [data | dict(bundleIdentifier="other")],
            [data | dict(version=None)],
            [data | dict(bundleVersion="")],
        ):
            with self.subTest(rows=invalid), self.assertRaises(Refused):
                core_release(invalid, BUNDLE)

    def test_termination_is_command_specific(self):
        # Host-only parser tests. Keep synthetic command responses off the device logs.
        with contextlib.redirect_stdout(io.StringIO()):
            for action in ("install", "upgrade", "uninstall"):
                prefix = action.capitalize().encode() + b": "
                ok = prefix + b"Complete"
                for msg in (ok, b"\r" + prefix + b"ValidatingApplication (75%)\r" + ok + b" (100%)\n"):
                    installer_complete(action, subprocess.CompletedProcess([], 0, msg, b""))
                for rc, msg, err in (
                    (0, b"", b""),
                    (1, ok, b""),
                    (0, ok, b"ERROR: failed"),
                    (0, b"Upload: Complete", b""),
                    (0, prefix + b"ExtractingPackage (100%)", b""),
                    (0, ok + b" (50%)", b""),
                    (0, ok + b"\n" + prefix + b"Starting", b""),
                    (0, ok, b"ApplicationVerificationFailed"),
                    (0, ok, b"0xe8000001"),
                    (0, b"", ok),
                    (0, b"Not" + ok, b""),
                ):
                    with self.subTest(action=action, output=msg), self.assertRaises(Refused):
                        installer_complete(action, subprocess.CompletedProcess([], rc, msg, err))
            with self.assertRaises(Refused):
                installer_complete("upgrade", subprocess.CompletedProcess([], 0, b"Install: Complete", b""))

    def test_version_proof_includes_release_and_build(self):
        row = dict(
            CFBundleIdentifier=BUNDLE,
            CFBundleVersion="1",
            CFBundleShortVersionString="2.3.0",
            ApplicationType="User",
        )
        self.assertEqual(inventory_release([row], BUNDLE), ("2.3.0", "1"))
        self.assertNotEqual(inventory_release([row], BUNDLE), ("2.4.0", "1"))
        self.assertIsNone(inventory_release([], BUNDLE))
        for bad in (
            None,
            {},
            [row, row],
            [None],
            [row | dict(CFBundleShortVersionString=None)],
            [row | dict(CFBundleVersion="")],
            [row | dict(CFBundleIdentifier="other")],
            [row | dict(ApplicationType="System")],
        ):
            with self.subTest(invalid=bad), self.assertRaises(Refused):
                inventory_release(bad, BUNDLE)

    def test_malformed_row_is_never_absent(self):
        for value in (None, "", False, -1, [], "?", "1/2", "1.2.3.4"):
            with self.subTest(value=value), self.assertRaises(Refused):
                inventory_version(value)
        self.assertEqual(inventory_version(2), "2")
        self.assertEqual(inventory_version("2.0"), "2.0")

    def bad_entry(self, bad):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Payload/Own.app/Info.plist", b"")
            z.writestr(bad, b"X")
        with zipfile.ZipFile(buf) as z:
            with self.assertRaises(Refused):
                inspect_zip(z)

    def test_paths(self):
        for name in (
            "../probe",
            "/absolute",
            "Payload/Own.app/..//bad",
            "Payload/Own.app//bad",
            "\\device",
            "Payload/Own.app/info.plist",
            "Payload/Other.app/Info.plist",
            "Payload/Elsewhere/item",
            "payload/Other.app/Info.plist",
            "PAYLOAD/Own.app/hidden-file",
            "Payload",
        ):
            with self.subTest(name=name):
                self.bad_entry(name)

    def test_special(self):
        for typ in (stat.S_IFLNK, stat.S_IFCHR, stat.S_IFIFO):
            item = zipfile.ZipInfo("Payload/Own.app/file")
            item.external_attr = (typ | 0o600) << 16
            self.bad_entry(item)

    def test_ids(self):
        for value in (None, "", "board-test", "0" * 40, "0" * 8 + "-" + "0" * 16, "b" * 39, "z" * 40):
            self.assertFalse(udid_shape(value))
        self.assertTrue(udid_shape("a" * 8 + "-" + "b" * 16))
        self.assertTrue(udid_shape("a" * 40))
        self.assertFalse(same_id("", ""))
        self.assertFalse(same_id("known", "unknown"))
        self.assertFalse(device_in({"ProvisionedDevices": ["A1"]}, None))
        self.assertFalse(device_in({"ProvisionedDevices": ["A1"]}, "A2"))
        self.assertTrue(device_in({"ProvisionedDevices": ["A1"]}, "a1"))
        self.assertFalse(
            allowed_bundle(
                dict(Entitlements={"application-identifier": "T.a.*"}, ApplicationIdentifierPrefix=["T"]),
                BUNDLE,
            )
        )

    def test_grants(self):
        self.assertFalse(covers({"scope": True}, {"scope": 1}))
        self.assertFalse(covers({"scope": ["old", "other"]}, {"scope": ["old"]}))
        self.assertFalse(covers({"unexpected": True}, {}))
        self.assertFalse(covers("team.a", "team*b*"))
        self.assertTrue(covers({"id": "team.app"}, {"id": "team.*"}))

    def test_upgrade(self):
        one = Package(Path("host-only"), "a", BUNDLE, "1", "1.0", "16.6", "t", "id", frozenset({"a"}))
        two = dataclasses.replace(one, digest="b", build="2")
        upgrade_pair(one, two)
        upgrade_pair(one, dataclasses.replace(two, version="2.0", build="1"))
        upgrade_pair(two, dataclasses.replace(one, version="1.1"))
        for d in (
            dict(version="0.9", build="900"),
            dict(version="1.0.0", build="1"),
            dict(build="1"),
            dict(build="1.0"),
            dict(team="u"),
            dict(bundle="other"),
            dict(app_id="z"),
            dict(devices=frozenset({"b"})),
            dict(development=True),
            dict(digest="a"),
        ):
            with self.subTest(variant=d), self.assertRaises(Refused):
                upgrade_pair(one, dataclasses.replace(two, **d))
        for bad in ("", "foo", "1/2", "-1", "1.2.3.4", "2beta"):
            with self.assertRaises(Refused):
                numeric_version(bad)

    def test_replay(self):
        test_id = uuid.uuid4()
        mark = dict(installation=str(test_id), firstBuild=1, latestBuild=2, launches=3)
        request = uuid.uuid4()
        receipt = dict(
            marker=mark,
            previousBuild=1,
            pid=31,
            active=True,
            launchRequest=str(request).upper(),
            executable=cli.executable_id(2),
        )

        def check(m, r):
            return check_probe(
                m, r, pid=31, count=3, first=1, latest=2, previous=1, installation=test_id, request=request
            )

        self.assertEqual(check(mark, receipt), test_id)
        for wrong in (cli.executable_id(1), None, True, ""):
            with self.assertRaises(Refused):
                check(mark, receipt | dict(executable=wrong))
        for stale in (None, str(uuid.uuid4()), "", True):
            with self.assertRaises(Refused):
                check(mark, receipt | dict(launchRequest=stale))
        for d in (dict(pid=30), dict(active=False), dict(active=1), dict(previousBuild=2), dict(marker={})):
            with self.subTest(variant=d), self.assertRaises(Refused):
                check(mark, receipt | d)
        for d in (
            dict(installation=str(uuid.uuid4())),
            dict(firstBuild=2),
            dict(launches=1),
            dict(latestBuild=1),
            dict(launches=True),
        ):
            with self.subTest(variant=d), self.assertRaises(Refused):
                check(mark | d, receipt | dict(marker=mark | d))


if __name__ == "__main__":
    unittest.main(verbosity=2)
