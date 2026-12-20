"""Rebuild the nonbooting RELEASE/LTO symbol reference under a separate compiler, same sources."""
from iphone import ROOT,IOS,TREE,PROFILE,link,digest,require
import os, subprocess, sys, json
from pathlib import Path
from prelink_phone import build
from bridge import save

def main():
    out=ROOT/'build/iphone-release-clt'
    clt=Path('/Library/Developer/CommandLineTools/usr/bin')
    for name in ('corecrypto-2023','libpthread-kernel','armdt-platform','armcpu'):
        link(out/'build'/name,TREE/'build'/name)
    link(out/'.cache',TREE/'.cache')
    env=dict(os.environ,CC=str(clt/'clang'),CXX=str(clt/'clang++'),NM=str(clt/'nm'),
             UNIXNU_XNU_TARGET='ios',UNIXNU_IOS_VERSION=PROFILE['os']['ios_version'],
             UNIXNU_XNU_DARWIN=PROFILE['os']['darwin'],UNIXNU_XNU_VERSION=PROFILE['os']['xnu_version'],
             ZERO_AR_DATE='1')
    # Keep the installed iPhone SDK and compiler selection local to this make invocation.
    cmd=[sys.executable,IOS/'scripts/build-fileset-release-reference.py','--tree',out,'--lto']
    subprocess.run(cmd,env=env,check=True)
    p=out/'build/xnu/fileset-reference/mach.release.bcm2837.unstripped.noctf'
    log=next(p.parent.glob('lto-*/lto-obj/RELEASE_ARM64_BCM2837/osfmk/RELEASE/startup.o.json'))
    require(env['CC'] in log.read_text(),'compiler selection was ignored')
    save(out/'toolchain.json',{'cc':env['CC'],'version':subprocess.check_output([env['CC'],'--version'],text=True),'reference_sha256':digest(p.read_bytes())})
    build(reference=p,tag='clt')
if __name__=='__main__':main()
