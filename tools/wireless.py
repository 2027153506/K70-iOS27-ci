"""Select the paired Pi and a single wireless target. No macOS ADB binary here."""
from contextlib import contextmanager
from pathlib import Path
import getpass
import ipaddress
import os
import pty
import re
import select
import shlex
import subprocess
import time

PI_ENTRY = Path.home()/'.local/bin/adb'
PI_PROFILE = Path.home()/'Library/Application Support/Pi4 ADB/pi4-adb.py'
PI_LOCAL_HOST = os.environ.get('K70_PI_LOCAL_HOST', 'pi4b.local')


def pi_user():
    return os.environ.get('K70_PI_USER') or getpass.getuser()


def pi_adb_path(user):
    return os.environ.get('K70_PI_ADB_PATH') or f'/home/{user}/.local/bin/k80u-adb'


SSH = ['/usr/bin/ssh','-T','-oBatchMode=yes','-oStrictHostKeyChecking=yes',
       '-oConnectTimeout=5','-oServerAliveInterval=5','-oServerAliveCountMax=2',
       '-oClearAllForwardings=yes']
TLS = '_adb-tls-connect._tcp'


class RouteError(Exception):
    """State code only. Do not include endpoints or identifying output."""


def invoke(argv,timeout=14,env=None):
    r=subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout,env=env)
    return r.returncode,r.stdout,r.stderr


def decoded(b):
    return b.decode(errors='replace').strip()


def endpoint(s,allow_loop=False):
    try:
        host,port=s.rsplit(':',1)
        ip=ipaddress.IPv4Address(host)
        valid=any(ip in ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))
        return (valid or (allow_loop and host=='127.0.0.1')) and port.isdecimal() and 1024<=int(port)<=65535
    except ValueError:
        return False


def instance(name,serial):
    return bool(re.fullmatch(r'adb-'+re.escape(serial)+r'-[A-Za-z0-9_-]+', name))


def browse(*args,seconds=3):
    # dns-sd is a long-running browser. A PTY flushes each received record.
    master,slave=pty.openpty()
    buf=bytearray()
    try:
        with subprocess.Popen(['/usr/bin/dns-sd',*args],stdin=subprocess.DEVNULL,
                              stdout=slave,stderr=subprocess.DEVNULL) as proc:
            try:
                end=time.monotonic()+seconds
                while proc.poll() is None and time.monotonic()<end and len(buf)<131072:
                    if select.select([master],[],[],0.15)[0]:
                        buf.extend(os.read(master,4096))
            finally:
                if proc.poll() is None: proc.terminate()
    finally:
        os.close(master)
        os.close(slave)
    return decoded(buf).splitlines()


def mac_mdns(serial):
    services=set()
    for line in browse('-Z',TLS,'local.'):
        parts=line.split()
        if len(parts)<6 or parts[-5]!='SRV' or not instance(parts[0].split('.')[0],serial):
            continue
        host=parts[-1].rstrip('.')
        if re.fullmatch(r'[A-Za-z0-9_-]+\.local',host,re.I) and parts[-2].isdigit():
            services.add((host,parts[-2]))
    if len(services)>1: raise RouteError('MULTIPLE_TARGETS')
    found=set()
    for host,port in services:
        for line in browse('-G','v4',host+'.',seconds=2):
            if 'Add' not in line.split(): continue
            for word in line.split():
                if endpoint(word+':'+port): found.add(word+':'+port)
    return found


def pi_mdns(output,serial):
    result=set()
    for line in output.splitlines():
        cols=line.split()
        if len(cols)>=3 and instance(cols[0],serial) and cols[1].rstrip('.')==TLS and endpoint(cols[2]):
            result.add(cols[2])
    return result


def existing(output,serial):
    # Never accept the Pi's USB devices. Prioritize serial-bound TLS service names.
    exact=[]
    plain=[]
    for row in output.splitlines():
        f=row.split()
        if len(f)<2 or any(w.startswith('usb:') for w in f): continue
        name=f[0].rstrip('.')
        if name.endswith('.'+TLS) and instance(name[:-len(TLS)-1],serial):
            exact.append((f[0],f[1]))
        elif endpoint(f[0],allow_loop=True) and 'device:vermeer' in f and 'model:23113RKC6C' in f:
            plain.append((f[0],f[1]))
    candidates=exact or plain
    if len(candidates)>1: raise RouteError('MULTIPLE_TARGETS')
    if not candidates: return None
    name,state=candidates[0]
    if state=='unauthorized': raise RouteError('WIFI_UNAUTHORIZED')
    return name if state=='device' else None


def trusted_pi():
    if not PI_PROFILE.is_file() or PI_ENTRY.resolve()!=PI_PROFILE.resolve():
        raise RouteError('PI_PROFILE_ERROR')
    conf=PI_PROFILE.read_text()
    user=pi_user()
    adb_path=pi_adb_path(user)
    match=re.search(rf"(?m)^USERHOST='({re.escape(user)}@100\.\d+\.\d+\.\d+)'$",conf)
    if not match or f"ADB='{adb_path}'" not in conf:
        raise RouteError('PI_PROFILE_ERROR')
    primary=match[1]
    for host in (primary,f'{user}@{PI_LOCAL_HOST}'):
        try:
            rc,stdout,stderr=invoke([*SSH,host,'uname -sm; cat /proc/device-tree/model'],9)
        except subprocess.TimeoutExpired:
            continue
        if rc==255:
            if b'HOST IDENTIFICATION' in stderr or b'Host key verification failed' in stderr:
                raise RouteError('PI_KEY_CHANGED')
            if b'Permission denied' in stderr: raise RouteError('PI_LOGIN_REQUIRED')
            if any(x in stderr.lower() for x in (b'timed out',b'could not resolve',b'unreachable',
                                                 b'no route to host',b'connection refused',
                                                 b'connection reset',b'network is down')):
                continue
            raise RouteError('PI_SSH_ERROR')
        if rc or not stdout.startswith(b'Linux aarch64\nRaspberry Pi 4 Model B'):
            raise RouteError('WRONG_HOST')
        # Reuse the existing Pi wrapper, including its scoped SSH relay. On LAN
        # only, reach exactly the same Pi executable over the paired .local host.
        def adb(args,timeout=14):
            if host==primary:
                argv=[str(PI_ENTRY),*args]
            else:
                argv=[*SSH,host,shlex.join([adb_path,*args])]
            clean={k:v for k,v in os.environ.items() if k!='ANDROID_SERIAL' and not k.startswith('ADB_')}
            return invoke(argv,timeout,clean)
        rc,out,_=adb(['version'])
        if rc or b'Android Debug Bridge version' not in out or b'Linux' not in out:
            raise RouteError('PI_TOOL_ERROR')
        return adb
    raise RouteError('PI_OFFLINE')


def list_wifi(adb,serial):
    rc,rows,_=adb(['devices','-l'])
    if rc: raise RouteError('PI_TOOL_ERROR')
    return existing(decoded(rows),serial)


@contextmanager
def wireless(serial):
    adb=trusted_pi()
    active=list_wifi(adb,serial)
    if active:
        yield adb,active
        return
    rc,out,_=adb(['mdns','services'])
    found=pi_mdns(decoded(out),serial) if not rc else set()
    if not found: found=mac_mdns(serial)
    # mDNS may have connected automatically during discovery.
    active=list_wifi(adb,serial)
    if active:
        yield adb,active
        return
    if len(found)>1: raise RouteError('MULTIPLE_TARGETS')
    if not found: raise RouteError('WIFI_NOT_FOUND')
    address=found.pop()
    rc,out,err=adb(['connect',address],22)
    msg=decoded(out+b' '+err).strip().lower()
    if 'authenticate' in msg or 'unauthorized' in msg: raise RouteError('WIFI_UNAUTHORIZED')
    if rc or not msg.startswith(('connected to ','already connected to ')):
        raise RouteError('WIFI_CONNECT_FAILED')
    try:
        # The Pi wrapper may map this endpoint to a Pi loopback port.
        active=list_wifi(adb,serial)
        if not active: raise RouteError('WIFI_CONNECT_FAILED')
        yield adb,active
    finally:
        if msg.startswith('connected to '):
            try: adb(['disconnect',address],12)
            except (OSError,subprocess.TimeoutExpired): pass
