"""One-shot read-only capture for the K70 attached to this Mac."""
import base64,datetime,fcntl,json,os,re,subprocess,sys
from validate import ROOT,validate,digest,require,PHONE,OS
from transport import route
HISTORY=ROOT/'private'/'K70-fastboot-getvar-all-20261210.txt'
PRIVATE=ROOT/'private'
REPORT=ROOT/'reports'
def now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(timespec='seconds')
def atomic(file,data):
    file.parent.mkdir(exist_ok=True,parents=True)
    tmp=file.with_name('.'+file.name+'.'+str(os.getpid()))
    tmp.write_bytes(data)
    tmp.chmod(0o600)
    os.replace(tmp,file)
def save(file,data):
    atomic(file,(json.dumps(data,indent=2,ensure_ascii=False)+'\n').encode())
def capture_name(name, *, after_return=False):
    """Preserve original evidence. Subsequent USB checks have their own local files."""
    trial=REPORT/'vermeer-boot-trial.json'
    if not trial.is_file() or not json.loads(trial.read_text()).get('command_accepted'):
        return name
    if after_return:
        returned=REPORT/'vermeer-return.json'
        if not returned.is_file() or json.loads(returned.read_text()).get('state')!='ANDROID_RETURN_VERIFIED':
            return name
    return name+'-latest'
def target():
    txt=HISTORY.read_text()
    names=re.findall(r'(?m)^\(bootloader\)\s+serialno:\s*(\w+)\s*$',txt)
    require(len(names)==1 and 'product:vermeer' in txt,'Missing K70 serial or model')
    return digest(names[0].encode())
def old_partitions():
    return {k:int(v,16) for k,v in re.findall(r'partition-size:([A-Za-z0-9_]+):\s*(0x[0-9A-Fa-f]+)',HISTORY.read_text())}
def summary(data):
    mode=data['state']
    old=old_partitions()
    if mode=='ANDROID_READ':
        p=data['props']
        require((p['ro.product.device'],p['ro.product.model'],p['ro.soc.model'])==('vermeer','23113RKC6C','SM8550'),'Android identity')
        raw=data['readback']
        boot=p.get('ro.boot.vbmeta.device_state','未知')
        values={k:int(q)*512 if q else None for k,dev,q in re.findall(r'(?m)^PART (\w+) (\w+) *([0-9]*)$',raw)}
        note='此处只记录 Android 报告的状态。本次查询没有进入 Fastboot。'
        touch='Goodix' if 'goodix_ts' in raw else '未确认'
        fw=p.get('ro.build.version.incremental','未知')
        g=re.search(r'(?m)^Adreno[^\n]{0,30}',raw)
        gpu=g[0] if g else '未确认'
        if 'K70_PROBE_DONE' not in raw: raise ValueError('Partial ADB read')
    elif mode=='FASTBOOT_READ':
        p=data['vars']
        require(p.get('product')=='vermeer','fastboot identity')
        values={k.split(':',1)[1]:int(v,0) for k,v in p.items() if k.startswith('partition-size:') and re.fullmatch('0x[0-9a-fA-F]+|[0-9]+',v)}
        boot=p.get('unlocked','未知')
        note='Fastboot 只读查询，未发起启动。'
        touch=gpu=fw='此模式不读取'
    else: raise ValueError('Unexpected read state')
    return {'mode':mode,'time':now(),'route':data['route'],'usb_link_bps':data.get('usb_link_bps'),'wireless_failure':data.get('wireless_failure'),'boot':boot,'note':note,'gpu':gpu,'touch':touch,'os':fw,
            'observed_partition_names':sorted(values),'observed_bytes':values,
            'historical_bytes':{k:old[k] for k in ('boot_a','boot_b','userdata')},
            'fdt':data.get('fdt','unavailable'),'target':PHONE,'base':OS,
            'allow_boot':False,'allow_flash':False}
def capture(data):
    s=summary(data)
    key=capture_name('android' if s['mode']=='ANDROID_READ' else 'fastboot')
    d=PRIVATE/key
    if data.get('dtb'):
        blob=base64.b64decode(data['dtb'],validate=True)
        require(len(blob)<=4194304 and digest(blob)==s['fdt'] and blob[:4]==bytes.fromhex('d00dfeed'),'Invalid FDT')
        atomic(d/'live.dtb',blob)
    from board import compare
    try:
        comparison=compare(d/'live.dtb' if data.get('dtb') else None)
    except (ValueError,subprocess.TimeoutExpired,UnicodeError):
        comparison=compare()
        comparison['live_error']='Hardware DTB needs manual inspection'
    save(REPORT/(key+'-compare.json'),comparison)
    build=validate()
    save(d/'readback.json',{k:v for k,v in data.items() if k!='dtb'})
    fdt='Fastboot 模式不读取' if key.startswith('fastboot') else ('已保存在私有目录' if data.get('dtb') else '当前权限未取得本次启动的设备树')
    link=f"{s['usb_link_bps']/1_000_000:g} Mbps（Mac 报告的链路速率）" if s['usb_link_bps'] else 'Mac 未报告'
    lines=['# K70 USB 接入核对', '',s['time']+' · vermeer · '+s['mode'],'',
        f"Mac USB 序列号摘要与 K70 记录一致。读取通道为 {s['route']}。"+s['note'],'',
        *(['无线连接失败原因为 '+s['wireless_failure']+'。',''] if s['wireless_failure'] else []),
        '| 项目 | 现场值 |','|---|---|',f"| USB 连接 | {link} |",f"| 引导状态 | {s['boot']} |",f"| 系统 | {s['os']} |",
        f"| GPU | {s['gpu']} |",f"| 触控 | {s['touch']} |",f"| 实机设备树 | {fdt} |",'',
        '| 分区 | 当次读取（字节） | 12 月 10 日记录（字节） |','|---|---:|---:|']
    for k in ('boot_a','boot_b','userdata','unixnu'):
        size=s['observed_bytes'].get(k) or ('仅见名称' if k in s['observed_partition_names'] else '未读到')
        lines.append(f"| {k} | {size} | {s['historical_bytes'].get(k,'未记录')} |")
    lines.extend(['','## 适配差异','',
        '参考板的 userdata 约为 432.45 GiB，另有 unixnu 分区。本机历史值约为 226.11 GiB。禁止套用参考机的分区范围。',
        'K70 触控使用 Goodix。板级移植记录见[接入结果](接入结果.md)。' if s['touch']=='Goodix' else '本次未读取触控型号。',
        f"Mac 上保留了早期参考构建的 {len(build['efi'])} 个 EFI 文件和 {build['image']['bytes']} 字节空菜单镜像。该参考镜像不含 iOS，不能用于本机。",
        '本次读取未重启手机、写入分区或临时引导。历史实测见[接入结果](接入结果.md)。'])
    atomic(REPORT/(key+'-usb.md'),('\n'.join(lines)+'\n').encode())
    save(REPORT/(key+'-board.json'),s)

def main(usb_only=False):
    state=route(target(),usb_only=usb_only)
    if state['state'] in ('ANDROID_READ','FASTBOOT_READ'):
        capture(state)
    public={k:v for k,v in state.items() if k in ('state','error','route','wireless_failure','usb_link_bps')}
    public['time']=now()
    save(REPORT/'connection.json',public)
    print(json.dumps(public,ensure_ascii=False))
    return 0 if public['state'] in {'ANDROID_READ','FASTBOOT_READ','WAIT_MAC_USB','USB_CHANGED','USB_UNAUTHORIZED','USB_NO_ADB_INTERFACE','WIFI_UNAUTHORIZED'} else 2


def locked_main(fn):
    os.umask(0o077)
    with (PRIVATE/'bridge.lock').open('a') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print('BUSY',file=sys.stderr)
            return 75
        return fn()


if __name__=='__main__':
    if sys.argv[1:] not in ([],['--provision'],['--usb-only']):
        sys.exit('usage: bin/check-phone [--usb-only]')
    # Old automation arguments never trigger any software installation.
    sys.exit(locked_main(lambda: main('--usb-only' in sys.argv[1:])))
