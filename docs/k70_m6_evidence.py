"""Replay K70 M6 evidence offline. Only for the vermeer OS3.0.0.10.WNKCNXM snapshot.

From the project root: ./bin/host python -B docs/k70_m6_evidence.py
No device, network, disk extraction, project build, or execution of vendor code.
"""
import functools
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from verify_stock import CACHE, FOLDER, HANDSET, VERSION, metadata
from verify_recovery_kit import OTA, unpack_operation

LOG_SHA = {
    "m6-r1": "64959acd75aa88aafd28e682a503cc0a9c0ab556cbd2fe2cad730713e53258bb",
    "m6-r2": "f9770baee6da638b4a3e1d3d19004f021feb7db3183a12fe79a79d90ed2a407e",
    "m6-r3": "a48aad1f9d602104672931dbaca90a714dda0623705e02117dde1e920875f041",
    "perf120-r1": "456377024e2787baac0bc84949b797794e95ff8b189ea3fcce9fcd80d6b6a900",
    "dpu-cmd-r2": "04fc51d72ad4677330bb0684ef90cb935294c1553a151debbe10bb22b554713e",
}
MOD_SHA = {
    "wl2868c.ko": "488722917c4fa7b35d2aa4ad11c911e8a2d65dffa31de1a6ecc9f94ca81bc8c0",
    "frpc-adsprpc.ko": "48d8440db287ff4b4250c1fdaed6a3afa19d9c579c68ac1197b2377b97a1b1d5",
}
passed = []


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check(ok, label):
    require(ok, label)
    passed.append(label)
    print("OK", label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def command(argv, data=None):
    return subprocess.run(argv, input=data, stdout=subprocess.PIPE, check=True).stdout


def stock_modules(parts):
    raw = (FOLDER / "vendor_boot_b.img").read_bytes()
    info = parts["vendor_boot"].new_partition_info
    check(len(raw) == info.size and sha(raw) == info.hash.hex()
          == "39c154ca1906e462bd3cacd31ffe0797ea7fbeb924402a337dc81af5742aaa47",
          "vendor_boot_b matches signed vendor_boot " + sha(raw))
    require(raw[:8] == b"VNDRBOOT" and struct.unpack_from("<II", raw, 8) == (4, 4096),
            "unexpected vendor boot profile")
    length = struct.unpack_from("<I", raw, 24)[0]
    cpio = command(["lz4", "-dc"], raw[4096:4096 + length])
    modules = {}
    pos = 0
    while True:
        h = cpio[pos:pos + 110]
        require(re.fullmatch(rb"070701[0-9a-fA-F]{104}", h), "bad newc header")
        size, namesize = int(h[54:62], 16), int(h[94:102], 16)
        name = cpio[pos + 110:pos + 109 + namesize].decode()
        if name == "TRAILER!!!":
            break
        start = (pos + 110 + namesize + 3) & ~3
        require(namesize > 0 and start + size <= len(cpio), "truncated vendor ramdisk")
        if name in {"lib/modules/" + x for x in MOD_SHA}:
            modules[Path(name).name] = cpio[start:start + size]
        pos = (start + size + 3) & ~3
    for name, digest in MOD_SHA.items():
        check(sha(modules[name]) == digest, name + " " + digest)
    return modules


def verify_drivers(mods):
    def disasm(name):
        data = command(["llvm-objdump", "-dr", "--no-show-raw-insn", "--section=.text", "-"],
                       mods[name])
        return re.sub(r"[ \t]+", " ", data.decode())

    def ordered(dump, *tokens):
        pos = 0
        for token in tokens:
            index = dump.find(token, pos)
            require(index >= 0, "missing instruction or relocation " + token)
            pos = index + len(token)
        return True

    def rodata(name):
        sections = command(["llvm-readelf", "-SW", "-"], mods[name]).decode()
        match = re.search(r"\s+\.rodata\s+PROGBITS\s+[0-9a-f]+\s+([a-f0-9]+)\s+([a-f0-9]+)", sections)
        require(match, "no .rodata in " + name)
        start, length = (int(s, 16) for s in match.groups())
        return mods[name][start:start + length]

    wl = disasm("wl2868c.ko")
    strings = rodata("wl2868c.ko")
    check(strings[0x931:].startswith(b"wl2868c_enable\0")
          and strings[0x5ed:].startswith(b"wl2868c_disable\0")
          and ordered(wl, "288: mov x19, x0", ".rodata+0x931", "2bc: mov x22, x0",
                      ".rodata+0x5ed", "2dc: mov x1, x0", "2ec: R_AARCH64_CALL26 pinctrl_select_state",
                      "2f4: mov w0, #0x19", "2f8: R_AARCH64_CALL26 msleep",
                      "300: mov x1, x22", "304: R_AARCH64_CALL26 pinctrl_select_state",
                      "30c: mov w0, #0x19", "310: R_AARCH64_CALL26 msleep"),
          "WL2868C pin states disable 25 ms, enable 25 ms")
    check(ordered(wl, "318: mov w8, #0x2f", "330: strh w8, [x19, #0x2]",
                  "350: R_AARCH64_CALL26 __devm_regmap_init_i2c", "414: mov w1, wzr",
                  "418: R_AARCH64_CALL26 regmap_read"),
          "WL2868C client address 0x2f before regmap and register 0 read")
    check(ordered(wl, "10ec: mov w1, #0xe", "10f8: lsl w8, w9, w8",
                  "1104: mov w2, w21", "1108: mov w3, w21", "110c: R_AARCH64_CALL26 regmap_update_bits_base"),
          "WL2868C per-channel masked update of 0x0e")
    frpc = disasm("frpc-adsprpc.ko")
    jumps = struct.unpack_from("<4i", rodata("frpc-adsprpc.ko"), 0x4d94)
    check(0x73d4 + jumps[3] == 0x73e4
          and ordered(frpc, "73cc: R_AARCH64_ADR_PREL_PG_HI21 .rodata+0x4d94",
                      "73f8: mov x11, #0x1", "7400: mov w10, #0x4", "7404: movk x11, #0x1, lsl #48",
                      "7424: cmp w8, #0x3", "742c: mov w8, #0x2", "7430: str w8, [x19, #0xc8]",
                      "743c: mov w2, #0x1", "7440: R_AARCH64_CALL26 fastrpc_internal_invoke"),
          "FastRPC init flag 3, handle 1, sc 0x00010000, one 4-byte input, PD 2")
    check(ordered(frpc, "5d68: cmp w25, #0x1", "5d70: str wzr, [x20]",
                  "5d7c: ldrsw x9, [x28, #0xc8]", "5d84: orr x9, x8, x9",
                  "5d8c: str x9, [x22, #0xc0]", "5e14: mov w2, #0x28", "fastrpc_transport_send"),
          "FastRPC kernel attach path uses PID 0, ctx OR PD, 40-byte message")
    check(ordered(frpc, "37c0: adds x26, x28, #0x1e4", "3a58: add x9, x28, #0x263",
                  "3a60: and x9, x9, #0xffffffffffffff80"),
          "FastRPC metadata constant 484 and 128-byte alignment in this build")


class SnapshotFS:
    """Read just the plain/inline EROFS metadata and small text files used below."""

    def __init__(self, file, payload_base, partition):
        self.file, self.base, self.partition = file, payload_base, partition
        sb = self.read(1024, 128)
        require(sb[:4].hex() == "e2e1f5e0" and sb[12] == 12, "expected 4 KiB EROFS")
        self.root = struct.unpack_from("<H", sb, 14)[0]
        self.meta = struct.unpack_from("<I", sb, 40)[0] * 4096

    @functools.lru_cache(maxsize=10)
    def block(self, index):
        op = self.partition.operations[index]
        require(len(op.dst_extents) == 1 and op.dst_extents[0].start_block == 512 * index,
                "unsupported OTA operation layout")
        self.file.seek(self.base + op.data_offset)
        data = self.file.read(op.data_length)
        require(hashlib.sha256(data).digest() == op.data_sha256_hash, "OTA operation digest mismatch")
        return unpack_operation(op.type, data, op.dst_extents[0].num_blocks * 4096)

    def read(self, offset, n):
        require(0 <= offset <= offset + n <= self.partition.new_partition_info.size,
                "out-of-range partition read")
        out = bytearray()
        while len(out) < n:
            index, pos = divmod(offset + len(out), 2 << 20)
            chunk = self.block(index)[pos:pos + n - len(out)]
            require(chunk, "truncated OTA operation")
            out.extend(chunk)
        return bytes(out)

    def content(self, nid):
        off = self.meta + 32 * nid
        hdr = self.read(off, 64)
        fmt, attrs = struct.unpack_from("<HH", hdr)
        layout = (fmt >> 1) & 7
        n = struct.unpack_from("<Q" if fmt & 1 else "<I", hdr, 8)[0]
        require(layout in (0, 2) and n <= (1 << 20), "unsupported EROFS text/dir layout")
        start = struct.unpack_from("<I", hdr, 16)[0] * 4096
        tail = n % 4096 if layout == 2 else 0
        inline = off + (64 if fmt & 1 else 32) + (12 + 4 * (attrs - 1) if attrs else 0)
        plain = self.read(start, n - tail) if n > tail else b""
        return plain + self.read(inline, tail)

    @functools.lru_cache(maxsize=32)
    def entries(self, nid):
        directory = self.content(nid)
        result = {}
        for off in range(0, len(directory), 4096):
            buf = directory[off:off + 4096]
            first = struct.unpack_from("<H", buf, 8)[0]
            require(0 < first <= len(buf) and first % 12 == 0, "invalid directory")
            for i in range(0, first, 12):
                child, a = struct.unpack_from("<QH", buf, i)
                b = struct.unpack_from("<H", buf, i + 20)[0] if i + 12 < first else len(buf)
                require(first <= a < b <= len(buf), "invalid filename extent")
                result[buf[a:b].split(b"\0")[0].decode()] = child
        return result

    def find(self, path):
        nid = self.root
        for name in path.split("/"):
            nid = self.entries(nid)[name]
        return nid


def verify_ota(parts):
    with zipfile.ZipFile(OTA) as z:
        info = z.getinfo("payload.bin")
        require(info.compress_type == zipfile.ZIP_STORED, "payload.bin must be stored")
    with OTA.open("rb") as fp:
        fp.seek(info.header_offset)
        hdr = fp.read(30)
        require(hdr[:4] == b"PK\x03\x04", "bad local ZIP header")
        base = info.header_offset + 30 + sum(struct.unpack_from("<HH", hdr, 26))
        signed = (CACHE / "payload-metadata.bin").read_bytes()
        fp.seek(base)
        require(fp.read(len(signed)) == signed, "local OTA and signed metadata differ")
        vendor = SnapshotFS(fp, base + len(signed), parts["vendor"])
        odm = SnapshotFS(fp, base + len(signed), parts["odm"])
        rc = vendor.content(vendor.find("etc/init/vendor.sensors.sscrpcd.rc"))
        check(b"service vendor.sensors /vendor/bin/sscrpcd sensorspd" in rc,
              "vendor.sensors starts sscrpcd sensorspd")
        conf = vendor.content(vendor.find("etc/sensors/sns_reg_config")).splitlines()
        check(b"version=14" in conf and b"file=output=/mnt/vendor/persist/sensors/registry/registry" in conf,
              "sns_reg_config v14 output /mnt/vendor/persist/sensors/registry/registry")
        attrs = [x.split(b"=")[1].decode() for x in conf if b"/sys/devices/soc0/" in x]
        check(set(attrs) == {"hw_platform", "platform_subtype", "platform_subtype_id",
                             "platform_version", "soc_id", "revision"}, "soc0 keys " + " ".join(attrs))
        files = odm.entries(odm.find("etc/sensors/config"))
        wanted = ["sm8550_" + x + ".json" for x in
                  ("lsm6dsv_0", "qmc6308_0", "tcs3720_fb", "default_sensors", "power_0", "irq")]
        check(all(x in files for x in wanted), "ODM filenames " + " ".join(wanted))
        cameras = odm.entries(odm.find("lib64/camera"))
        check(all(any("sensormodule.vermeer_" in f and x in f and f.endswith(".bin")
                      for f in cameras) for x in ("ovx8000", "ov16a1q", "gc16b3", "imx355", "gc02m1")),
              "ODM camera candidates include two front sensor families")


def verify_tree():
    dt = HANDSET / "live.dtb"
    check(sha(dt.read_bytes()) == "e7f3fa7c98a7e767ff54d24988c144d719752642a9c3faa7eb16b7e50ea9c2f7",
          "saved live.dtb hash")

    def query(node, key, kind="s"):
        return command(["fdtget", "-t", kind, str(dt), "/soc/" + node, key]).decode().strip()

    pmic = "qcom,qupv3_i2c_geni_se@9c0000/i2c@98c000/onsemi,ldo@35"
    check(query(pmic, "reg", "x") == "35" and query(pmic, "compatible") == "onsemi,fan53870"
          and query(pmic, "pinctrl-names") == "wl2868c_enable wl2868c_disable"
          and all(query("pinctrl@f000000/wl2868c_enable_" + state + "/config", "pins") == "gpio126"
                  for state in ("active", "suspend")), "DT declaration 0x35, pinctrl GPIO126")
    slot = "qcom,cci0@ac15000/qcom,cam-sensor2"
    check(query(slot, "cci-master", "u") == "1" and query(slot, "csiphy-sd-index", "u") == "2"
          and query(slot, "clock-rates", "u") == "19200000"
          and query(slot, "rgltr-min-voltage", "u") == query(slot, "rgltr-max-voltage", "u")
          == "2700000 1800000 1200000 0", "slot 2 CCI0/M1 PHY2 19.2 MHz, DT nominal VANA/VIO/VDIG")
    check("qcom,csiphy-v2.1.2" in query("qcom,csiphy2@ace8000", "compatible").split()
          and query("qcom,csid0@acb7000", "compatible") == "qcom,csid780"
          and query("qcom,ife0@ac62000", "compatible") == "qcom,vfe780",
          "board contains CSIPHY 2.1.2 and CSID/VFE 780")


def verify_history():
    records = {}
    for tag, digest in LOG_SHA.items():
        raw = (ROOT / "reports" / f"full-{tag}-xnu-dmesg.log").read_bytes()
        require(sha(raw) == digest, tag + " archived log changed")
        text = raw.decode("utf-8", errors="replace")
        n = text.count("[k70-cam-pmic] I2C @0x35 read ID failed")
        check(n == {"m6-r1": 0, "m6-r2": 1, "m6-r3": 2, "dpu-cmd-r2": 2, "perf120-r1": 2}[tag]
              and ("GCC I2C hub clocks stuck" in text if not n else "m_irq=0x40000409" in text)
              and "create sensorspd rpc_rc=0 ret=0x80000484" in text
              and "tx=0 rsp=0 ind=0 suid_mask=0x0" in text,
              f"{tag} archived log verified, 0x35 ID failures={n}, create ret=0x80000484, SSC tx/rsp/ind=0")
        records[tag] = (len(raw), text)
    for tag, digest in {
        "dpu-cmd-r2": "935ad549fcd79656cfc5791cf37c3ec1e111a1877488e891dba4b99f6a6f6a5e",
        "perf120-r1": "a244b2590cf946ac9b7127433d4b3a2f25aff87aa3e0d0ed44a93dc95a27c530",
    }.items():
        summary = (ROOT / "reports" / f"full-{tag}-summary.json").read_bytes()
        require(sha(summary) == digest, tag + " archived summary changed")
        result = json.loads(summary)
        flags = result["checks"]
        size, text = records[tag]
        check(result["captured_bytes"] == size and flags["cam_cci_ready"]
              and text.count("0x10070000(rst=1)") >= 3 and "mask=0x0 rear=0x0000" in text
              and not flags["cam_pmic_wl2868c_ack"] and not flags["sensors_ssc_service_found"]
              and not flags["sensors_live_samples"] and flags["fp_ldob9_and_gpio_probed"]
              and "edge=1 tz_fw(modem:gfvermeer)=15012KiB" in text,
              f"{tag} CCI reset and fingerprint edge only, no camera or SSC success")


def main():
    manifest, _ = metadata()
    check(VERSION == "OS3.0.0.10.WNKCNXM" and manifest.block_size == 4096,
          "signed vermeer metadata for " + VERSION)
    parts = {p.partition_name: p for p in manifest.partitions}
    verify_drivers(stock_modules(parts))
    verify_tree()
    verify_ota(parts)
    verify_history()
    print(f"Offline evidence checks: {len(passed)} passed, 0 failed. No new device test.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        sys.exit(f"STOP after {len(passed)} checks, {type(error).__name__}: {error}")
