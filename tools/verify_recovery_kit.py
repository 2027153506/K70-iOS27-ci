"""Offline verification of this K70's stock backups and exact-build full OTA.

All reconstruction is streamed into digests on the Mac. No flashing, USB, network,
device data collection, image export, or execution of downloaded code.
"""
import argparse
import base64
import bz2
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import lzma
import os
from pathlib import Path
import struct
import zipfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, utils
from cryptography.hazmat.primitives.serialization.pkcs7 import load_der_pkcs7_certificates
from pyasn1.codec.der.decoder import decode
from pyasn1_modules import rfc5652

from boot_snapshot import ALLOWED, sha
from bridge import PRIVATE, REPORT, now, save
from migration_guard import check_phone
from verify_stock import (CACHE, CERT, FOLDER, HANDSET, ROOT, URL, VERSION, load,
                          metadata, recover_gpt, require, verify_copies)

CAPTURE = REPORT / 'recovery-phone-20261215.json'
CAPTURE_SHA = '7745b2a06ef206227c8812d5fefe1b896d2cb891086378025d690efd3f0a727a'
OTA = CACHE / 'offline' / URL.rsplit('/', 1)[-1]
RECEIPT = REPORT / 'recovery-full-20261215.json'
META = 'META-INF/com/android/metadata'
OTACERT = 'META-INF/com/android/otacert'
EXPECTED_MEMBERS = {META, META + '.pb', OTACERT, 'apex_info.pb', 'care_map.pb',
                    'payload.bin', 'payload_properties.txt'}
MAX_OP = 2 << 20


def stock_audit(manifest):
    require(sha(CAPTURE) == CAPTURE_SHA, 'wrong K70 capture')
    phone = load(CAPTURE)
    check_phone(phone)
    backup = load(FOLDER / 'manifest.json')
    images = verify_copies(manifest)
    tables = recover_gpt()
    require(set(tables) == {'sda', 'sde'} and all(phone['gpt_matches'][d] for d in tables),
            'inconsistent partition table history')
    require(not backup['user_files_copied'] and not backup['restore_tested'],
            'check the scope of the original snapshot')
    patch = PRIVATE / 'kernel-su' / VERSION / 'ksu-3.3.1-init_boot_b.img'
    require(sha(patch) == phone['hashes']['init_boot_b'], 'local KernelSU image differs')
    for name, data in images.items():
        data['backup_sha256'] = backup['images'][name]['sha256']
        data['matches_current_readback'] = phone['hashes'][name] == data['backup_sha256']
        require(data['matches_current_readback'] == (name != 'init_boot_b'),
                'unexpected difference in ' + name)
    trial = load(REPORT / 'vermeer-boot-trial.json')
    return {
        'device': 'vermeer', 'model': phone['android']['ro.product.model'], 'build': VERSION,
        'captured_at': phone['time'], 'capture_sha256': CAPTURE_SHA, 'active_slot': 'b',
        'root': phone['su_version'], 'selinux': phone['selinux'],
        'live_init_boot_b_sha256': phone['hashes']['init_boot_b'],
        'stock_backup_bytes': sum(ALLOWED.values()), 'original_images': images,
        'gpt_primary_and_secondary_verified': sorted(tables),
        'last_fastboot_slot_check': {
            'time': trial['fastboot_query_at'],
            'slot_successful': {s: trial['getvar']['slot-successful:' + s] for s in 'ab'}
        },
        'user_data_in_backup': False, 'restore_tested': False,
        'verified_same_build_fastboot_tgz': False,
    }


def trusted_cert():
    with zipfile.ZipFile(HANDSET / 'vendor/otacerts.zip') as z:
        require(len(z.infolist()) == 1, 'wrong device keystore')
        cert = x509.load_pem_x509_certificate(z.read(z.infolist()[0]))
    require(cert.fingerprint(hashes.SHA256()).hex() == CERT, 'key differs from K70 OTA pin')
    return cert


def read_exact(f, n):
    require(0 < n <= 8 << 20, 'unexpected read size')
    data = f.read(n)
    require(len(data) == n, 'truncated input')
    return data


def signapk_footer(f, size):
    f.seek(size - 6)
    back, marker, length = struct.unpack('<HHH', read_exact(f, 6))
    require(marker == 65535 and 6 < back <= length <= size - 22, 'SignApk footer')
    f.seek(size - 22 - length)
    end = read_exact(f, length + 22)
    require(end.startswith(b'PK\x05\x06') and b'PK\x05\x06' not in end[4:]
            and end[22:-back] == b'signed by SignApk\0', 'ambiguous archive end')
    return size - length - 2, end[-back:-6]


def envelope_signature(der, cert):
    pkcs7 = '1.2.840.113549.1.7.'
    outer, residue = decode(der, asn1Spec=rfc5652.ContentInfo())
    require(not residue and str(outer['contentType']) == pkcs7 + '2', 'wrong CMS type')
    sd, residue = decode(outer['content'].asOctets(), asn1Spec=rfc5652.SignedData())
    content = sd['encapContentInfo']
    require(not residue and len(sd['signerInfos']) == 1 and len(sd['digestAlgorithms']) == 1
            and str(content['eContentType']) == pkcs7 + '1' and not content['eContent'].isValue,
            'expected one detached signature')
    signer = sd['signerInfos'][0]
    embedded = load_der_pkcs7_certificates(der)
    require(len(embedded) == 1 and embedded[0].fingerprint(hashes.SHA256()).hex() == CERT
            and signer['sid'].getName() == 'issuerAndSerialNumber'
            and int(signer['sid']['issuerAndSerialNumber']['serialNumber']) == cert.serial_number,
            'untrusted SignApk signer')
    # Legacy Android envelope on this specific release. Both payload signatures
    # and all reconstructed partition digests are verified separately with SHA-256.
    require(str(signer['digestAlgorithm']['algorithm']) == '1.3.14.3.2.26'
            and str(sd['digestAlgorithms'][0]['algorithm']) == '1.3.14.3.2.26'
            and str(signer['signatureAlgorithm']['algorithm']) == '1.2.840.113549.1.1.1'
            and not signer['signedAttrs'].isValue and not signer['unsignedAttrs'].isValue,
            'unexpected SignApk signer layout')
    return signer['signature'].asOctets()


def envelope(path, cert):
    size = path.stat().st_size
    require(size == 7692323097 == load(CACHE / 'location.json')['size'], 'wrong OTA size')
    whole = hashlib.sha256()
    legacy = hashlib.sha1()
    with path.open('rb') as f:
        n, der = signapk_footer(f, size)
        signature = envelope_signature(der, cert)
        f.seek(0)
        while n:
            data = read_exact(f, min(n, 8 << 20))
            whole.update(data)
            legacy.update(data)
            n -= len(data)
        whole.update(f.read(65538))
        require(f.tell() == size and not f.read(1), 'OTA length changed')
    cert.public_key().verify(signature, legacy.digest(), padding.PKCS1v15(),
                             utils.Prehashed(hashes.SHA1()))
    return whole.hexdigest()


def unpack_operation(kind, data, length):
    require(0 < length <= MAX_OP and 0 < len(data) <= MAX_OP, 'unexpected operation size')
    if kind == 0:
        raw = data
    else:
        require(kind in (1, 8), 'not a full-image replacement')
        d = bz2.BZ2Decompressor() if kind == 1 else lzma.LZMADecompressor(memlimit=128 << 20)
        raw = d.decompress(data, max_length=length + 1)
        require(d.eof and not d.unused_data, 'truncated, excessive or trailing compressed bytes')
    require(len(raw) == length, 'operation size mismatch')
    return raw


def verify_boot_span(h, written, capacity, expected):
    """Match the complete saved block range, including any bytes outside the OTA image."""
    require(0 < written <= capacity <= 192 << 20, 'unexpected slot size')
    full = h.copy()
    pad = capacity - written
    zero = bytes(1 << 20)
    left = pad
    while left:
        n = min(left, len(zero))
        full.update(zero[:n])
        left -= n
    require(full.hexdigest() == expected, 'OTA plus zero tail differs from stock backup')
    return {'zero_tail_bytes': pad, 'full_bytes': capacity, 'full_sha256': expected}


def reconstruct(src, manifest, whole, signed, workers):
    partitions = {}
    offset = 0
    originals = load(FOLDER / 'manifest.json')['images']
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for part in manifest.partitions:
            name = part.partition_name
            info = part.new_partition_info
            require(name not in partitions and info.size and len(info.hash) == 32, 'partition info')
            h = hashlib.sha256()
            pending = deque()
            written = 0
            for op in part.operations:
                require(op.data_offset == offset and 0 < op.data_length <= MAX_OP
                        and not op.src_extents and len(op.dst_extents) == 1, 'unexpected op layout')
                dest = op.dst_extents[0]
                length = dest.num_blocks * manifest.block_size
                require(dest.start_block * manifest.block_size == written
                        and 0 < length <= min(MAX_OP, info.size - written), 'gap/overlap/bounds')
                data = read_exact(src, op.data_length)
                require(hashlib.sha256(data).digest() == op.data_sha256_hash, 'bad op hash: ' + name)
                whole.update(data)
                signed.update(data)
                pending.append(pool.submit(unpack_operation, op.type, data, length))
                if len(pending) >= 2 * workers:
                    h.update(pending.popleft().result())
                offset += len(data)
                written += length
            while pending:
                h.update(pending.popleft().result())
            require(written == info.size and h.digest() == info.hash, 'bad signed image: ' + name)
            partitions[name] = {'bytes': written, 'sha256': h.hexdigest(),
                                'operations': len(part.operations)}
            slot = name + '_b'
            if slot in ALLOWED:
                partitions[name]['original_b'] = verify_boot_span(
                    h, written, ALLOWED[slot], originals[slot]['sha256'])
            print('Verified', name, written, flush=True)
    require(offset == manifest.signatures_offset, 'incorrect signed data boundary')
    return partitions


def payload(path, manifest, cert, workers):
    import update_metadata_pb2 as ota  # imported and checked by verify_stock.metadata()
    props = dict(s.split('=', 1) for s in (CACHE / 'payload_properties.txt').read_text().splitlines())
    blob = (CACHE / 'payload-metadata.bin').read_bytes()
    whole = hashlib.sha256(blob)
    signed = hashlib.sha256(blob[:int(props['METADATA_SIZE'])])
    with zipfile.ZipFile(path) as z:
        require(len(z.infolist()) == len(EXPECTED_MEMBERS) and set(z.namelist()) == EXPECTED_MEMBERS,
                'unknown or duplicate members')
        for item in z.infolist():
            if item.filename != 'payload.bin':
                require(item.file_size <= 1 << 20 and len(z.read(item)) == item.file_size, 'ZIP member')
        require(z.read(META) == (CACHE / 'ota-metadata.txt').read_bytes()
                and z.read('payload_properties.txt') == (CACHE / 'payload_properties.txt').read_bytes(),
                'download differs from the previously verified metadata')
        key = x509.load_pem_x509_certificate(z.read(OTACERT))
        require(key.fingerprint(hashes.SHA256()).hex() == CERT, 'wrong OTA key')
        pi = z.getinfo('payload.bin')
        require(pi.compress_type == zipfile.ZIP_STORED
                and pi.file_size == int(props['FILE_SIZE']) == 7692314606
                and pi.file_size == len(blob) + manifest.signatures_offset + manifest.signatures_size,
                'wrong payload boundaries')
        with z.open(pi) as f:
            require(read_exact(f, len(blob)) == blob, 'wrong payload header or metadata signature')
            partitions = reconstruct(f, manifest, whole, signed, workers)
            tail = read_exact(f, manifest.signatures_size)
            require(not f.read(1), 'payload trailer')
            whole.update(tail)
    require(whole.digest() == base64.b64decode(props['FILE_HASH'], validate=True), 'payload SHA-256')
    sigs = ota.Signatures.FromString(tail).signatures
    require(len(sigs) == 1 and len(sigs[0].data) == sigs[0].unpadded_signature_size == 256,
            'payload signature structure')
    cert.public_key().verify(sigs[0].data, signed.digest(), padding.PKCS1v15(),
                             utils.Prehashed(hashes.SHA256()))
    require(len(partitions) == 36 and sum(p['operations'] for p in partitions.values()) == 4981
            and sum('original_b' in p for p in partitions.values()) == 7,
            'unexpected partition/operation count')
    return dict(payload_sha256=whole.hexdigest(), payload_bytes=pi.file_size,
                payload_rsa_sha256_verified=True, reconstructed=partitions,
                reconstructed_bytes=sum(p['bytes'] for p in partitions.values()))


def run(path, workers):
    require(1 <= workers <= 6, 'worker limit')
    manifest, metadata_sha = metadata()
    result = stock_audit(manifest)
    cert = trusted_cert()
    require(path in (OTA, Path(str(OTA) + '.part')) and path.is_file() and not path.is_symlink()
            and not Path(str(path) + '.aria2').exists(), 'missing or incomplete download')
    before = path.stat()
    digest = envelope(path, cert)
    print('Verified SignApk and stock backup, checking full SHA-256 payload', flush=True)
    checks = payload(path, manifest, cert, workers)
    require(os.path.samestat(before, path.stat()) and before.st_mtime_ns == path.stat().st_mtime_ns,
            'file changed during verification')
    result['full_ota'] = {
        'kind': 'full A/B recovery OTA zip', 'url': URL, 'file': str(OTA.relative_to(ROOT)),
        'bytes': before.st_size, 'sha256': digest, 'cert_sha256': CERT,
        'signapk_rsa_sha1_verified': True, 'metadata_rsa_sha256_verified': True,
        'metadata_sha256': metadata_sha, **checks,
    }
    result['verified_at'] = now()
    return result


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--accept-download', action='store_true',
                        help='publish the verified local .part and save its receipt without overwriting')
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    if args.accept_download:
        temp = Path(str(OTA) + '.part')
        require(not OTA.exists() and not RECEIPT.exists(), 'already published')
        audit = run(temp, args.workers)
        os.link(temp, OTA)
        save(RECEIPT, audit)
        temp.unlink()
    else:
        audit = run(OTA, args.workers)
        previous = load(RECEIPT)
        audit['verified_at'] = previous['verified_at']
        require(audit == previous, 'verified material differs from saved receipt')
    print('PASS: exact K70 full OTA, 36 images, 14 backup files and two GPT pairs. No restore test.')
