"""Verify a separate K70 reader against QcomGeniSpi and a simulated peripheral on macOS."""
import os
import subprocess
import re
from vermeer_input import B, CLT, D, G, OBJ, revision
from vermeer_map import HANDSET, REPORT, SRC, load, nodes, require, save, sha

GENI = SRC / 'UniXNU/drivers/QcomGeniSpi'
LIB = B / 'libk70-touch-lab.a'


def check_inputs():
    board = load(REPORT / 'vermeer-board.json')
    node = nodes(HANDSET / 'live.dtb')[board['touch']['path']]
    require(node.strings('compatible') == ['xiaomi,vermeer-spi'] and node.scalar('reg') == 0
            and node.scalar('spi-max-frequency') == 15000000 and not board['touch']['active_in_xnu'],
            'wrong board or active SPI in diagnostic')
    require(revision(GENI) == 'eac47baefe6a5d2368a70351e6ad1b6361bedbe2'
            and revision(G) == 'd92dbc093c08af885d8a808a170a715c1c024312', 'SPI sources changed')
    protocol = G / 'qcom/opensource/touch-drivers/goodix_berlin_driver_9916'
    sources = [GENI/'GeniSpi.c', GENI/'GeniSpi.h', GENI/'Test/geni-spi.c',
               protocol/'goodix_brl_spi.c', protocol/'goodix_brl_hw.c', protocol/'goodix_ts_utils.c']
    for repo in (G, GENI):
        paths = [str(p.relative_to(repo)) for p in sources if p.is_relative_to(repo)]
        subprocess.run(['git','-C',repo,'diff','--exit-code','--quiet','HEAD','--',*paths],check=True)
    spi, hw, utils = (p.read_text() for p in sources[3:])
    require('strstr(name_tmp, "spi")' in utils and 'ret = IC_TYPE_BERLIN_D;' in utils
            and 'spi->mode = SPI_MODE_0;' in spi and 'spi->bits_per_word = 8;' in spi
            and 'xfers.len = SPI_READ_PREFIX_LEN - 1 + len;' in spi, 'Berlin D framing')
    for macro, value in [('FW_VERSION_INFO_ADDR',0x10014), ('GOODIX_IC_INFO_ADDR',0x10070),
                         ('GOODIX_IC_INFO_MAX_LEN',1024), ('IRQ_EVENT_HEAD_LEN',8),
                         ('BYTES_PER_POINT',8), ('COOR_DATA_CHECKSUM_SIZE',2)]:
        match = re.search(r'(?m)^#define\s+' + macro + r'\s+(\w+)', hw)
        require(match and int(match[1],0) == value, 'protocol changed ' + macro)
    return sources


def main():
    os.umask(0o077)
    sources = check_inputs()
    B.mkdir(exist_ok=True,parents=True)
    flags = ['-std=c11','-Wall','-Wextra','-Werror','-I',GENI]
    exe = B / 'test-reader'
    tests = [D/'goodix_9916r.c', D/'reader_9916r.c', D/'test_reader_9916r.c']
    subprocess.run([CLT+'/usr/bin/clang','-isysroot',CLT+'/SDKs/MacOSX.sdk',*flags,
                    '-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all',
                    GENI/'GeniSpi.c',*tests,'-o',exe],check=True)
    result = subprocess.check_output([exe],text=True,timeout=25).strip()
    require('20 PIO lengths' in result and 'PASS 843 synthetic info lengths' in result, 'missing test output')
    sdk = subprocess.check_output(['xcrun','--sdk','iphoneos','--show-sdk-path'],text=True).strip()
    objects = []
    for src in (D/'reader_9916r.c', D/'goodix_9916r.c', GENI/'GeniSpi.c'):
        out = B / (src.stem + '.arm64e.o')
        subprocess.run(['clang',*flags,'-Os','-ffreestanding','-fno-stack-protector','-fno-builtin',
                        '-mkernel','-mgeneral-regs-only','-isysroot',sdk,'-target','arm64e-apple-ios27.0',
                        '-c',src,'-o',out],check=True)
        objects.append(out)
    require(OBJ == objects[1] and sha(OBJ) == load(REPORT/'vermeer-goodix.json')['arm64e_sha256'],
            'decoder differs from the standalone decoder build')
    subprocess.run(['libtool','-static','-D','-o',LIB,*objects],check=True)
    syms = subprocess.check_output(['nm','-g',LIB],text=True)
    imports = set(re.findall(r'(?m)^ +U (\S+)$',syms))
    exports = set(re.findall(r'(?m)^[0-9a-f]+ T (\S+)$',syms))
    require(len(imports) == 6 and imports <= exports and len(exports) == 13 and
            {'_k70_reader_probe','_k70_reader_sample','_geni_spi_transfer'} <= exports,
            'unresolved SPI archive symbols')
    inputs = sources + tests + [D/'goodix_9916r.h',D/'reader_9916r.h']
    save(REPORT/'vermeer-spi.json',dict(host_result=result.splitlines(),arm64e_archive_sha256=sha(LIB),
         sources={p.name:sha(p) for p in inputs},protocol_revision=revision(G),geni_revision=revision(GENI),
         interface='Berlin D, SPI mode 0, CS0, 8-bit full duplex, polling FIFO',max_hz=15000000,
         synthetic_info_lengths=843,synthetic_contact_counts=list(range(11)),corruptions_rejected=90,
         event_prefix_bytes=26,max_contact_bytes=90,asan=True,ubsan=True,spi_model=True,
         connected_hardware=False,linked_reader_in_xnu=False,real_touch_frames=0,
         irq_acknowledgement=False,sensor_writes=False,hid_delivery=False,thp_decoder=False))
    print(result)
    print('PASS arm64e SPI lab archive, 13 definitions, no unresolved references outside archive')


if __name__ == '__main__':
    main()
