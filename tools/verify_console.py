"""Verify our K70 text console call sequence before and after prelink, without executing XNU."""
import bisect
import re
import struct
import sys
from diagnostic_kernel import STAGE, NATIVE
from iphone import KIT
from vermeer_map import PORT, REPORT, ROOT, load, require, save, sha
from handoff import CODE

HEADERS = STAGE / '.cache/xnu-work/pexpert/pexpert'
SYMBOLS = ('_kernel_bootstrap_thread', '_initialize_screen', '_switch_to_video_console', '_vcputc')


def console_switch(body, pc, screen, switch):
    """Match the two screen mode arguments as well as the direct calls between them."""
    require(len(body) % 4 == 0, 'partial instruction in bootstrap thread')
    words = [x[0] for x in struct.iter_unpack('<I', body)]
    calls = {}
    for i, word in enumerate(words):
        if word >> 26 == 0b100101:  # AArch64 BL with a signed, word-scaled displacement
            imm = word & 0x3ffffff
            if imm & 0x2000000:
                imm -= 0x4000000
            calls[i] = pc + (i + imm) * 4
    sites = [i for i, target in calls.items() if target == switch]
    require(len(sites) == 1, 'missing or duplicate video console switch')
    site = sites[0]
    require(site >= 3 and calls.get(site - 1) == calls.get(site + 3) == screen,
            'missing acquire or text-mode call')
    # mov x0, #0 and mov w1, #mode for initialize_screen(NULL, mode).
    require(words[site-3:site-1] == [0xd2800000, 0x52800081] and
            words[site+1:site+3] == [0xd2800000, 0x52800061], 'unexpected console modes')
    return 4 * site


def check_image(path, fileset):
    sys.path.insert(0, str(KIT))
    from kc_image import Image
    data = path.read_bytes()
    image = Image(data)
    require(bool(image.entries) == fileset, 'wrong kernel image type')
    if fileset:
        image = Image(data, image.entries['com.apple.kernel'][1])
    symbols = image.symbols()
    starts = image.function_starts()
    addrs = []
    for name in SYMBOLS:
        matches = [addr for addr, names in symbols.items() if name in names]
        require(len(matches) == 1 and matches[0] in starts, 'missing console function ' + name)
        addrs.append(matches[0])
    entry, screen, switch, _ = addrs
    end = starts[bisect.bisect_right(starts, entry)]
    offset = console_switch(image.read(entry, end - entry), entry, screen, switch)
    return {'image_sha256': sha(path), 'bootstrap_switch_offset': hex(offset),
            'switch_call_address': hex(entry + offset), 'checked_symbols': list(SYMBOLS)}


def verify():
    prelink = load(REPORT / 'iphone-prelink-diagnostic.json')
    loader = load(REPORT / 'vermeer-loader.json')
    require(loader['abi_fields'] == 18 and loader['abi_compile_targets'] == ['macOS','arm64e-apple-ios27.0']
            and loader['xnu_abi_sha256'] == sha(HEADERS / 'arm64/boot.h')
            and loader['loader_abi_sha256'] == sha(CODE / 'BootArgs.h')
            and loader['abi_test_sha256'] == sha(PORT / 'host-boot-abi.h')
            and loader['test_sha256'] == sha(PORT / 'host-darwinboot.c'), 'retest the paired boot headers')
    constants = (HEADERS / 'pexpert.h').read_text()
    modes = {'kPEAcquireScreen': 4, 'kPETextScreen': 3}
    for name, value in modes.items():
        require(re.search(r'(?m)^#define\s+' + name + r'\s+' + str(value) + r'\s*$', constants),
                'PExpert mode changed')
    before = check_image(NATIVE, False)
    after = check_image(ROOT / prelink['candidate'], True)
    require(before['image_sha256'] == prelink['native_sha256'] and after['image_sha256'] == prelink['sha256']
            and before['bootstrap_switch_offset'] == after['bootstrap_switch_offset'], 'prelink mismatch')
    result = dict(bootstrap_thread='kernel_bootstrap_thread', modes=modes, native=before, fileset=after,
                  abi_fields=loader['abi_fields'], static_call_sequence_verified=True, host_only=True,
                  hardware_log_observed=False, earlier_stage_output_verified=False,
                  boot_args_sha256=loader['xnu_abi_sha256'])
    save(REPORT / 'vermeer-console.json', result)
    return result
