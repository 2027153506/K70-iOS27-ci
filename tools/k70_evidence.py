"""One capture at a time. No device I/O and no user-function verdicts."""
import re

APPS = ['Preferences','mobileslideshow','DocumentsApp','mobilesafari']
def jobs(line):
    return {member for word in line.split() if word.startswith('disable-jobs=')
            for member in word.partition('=')[2].split(',') if member}

def num(fields,key,default=-1):
    try: return int(fields[key],0)
    except (KeyError,ValueError): return default

def completed_requests(raw):
    """One logged start and exactly three verified original-host replies per attempt.
    Only evaluates endpoint evidence. No claims about auth, DNS latency or unlock."""
    start={};groups={};bad=set()
    phase=re.compile(r'FXNET_PHASE attempt=(\d+) en0_ipv4=([01]) mono_ms=(\d+) utc=(\d+)')
    reply=re.compile(r'FXNET_(HTTP|HTTPS|STORE) status=200 bytes=([1-9]\d*) err=none:0 attempt=(\d+) same=1 body_ok=1 ms=(\d+) utc=(\d+)')
    for n,line in enumerate(raw,1):
        line=line.strip()
        if not line.startswith(('FXNET_PHASE ','FXNET_HTTP ','FXNET_HTTPS ','FXNET_STORE ')):continue
        ids=re.findall(r'\battempt=(\d+)\b',line)
        if not ids:continue   # unnumbered legacy observations remain in net
        if len(ids)!=1:
            bad.update(int(i) for i in ids);continue
        i=int(ids[0])
        m=phase.fullmatch(line)
        if m:
            if i in start or not i or m[2]!='1' or int(m[3])<=0:bad.add(i)
            start[i]=n;continue
        m=reply.fullmatch(line)
        if not m or i not in start:bad.add(i);continue
        groups.setdefault(i,[]).append(m[1])
    return sorted(i for i,g in groups.items() if i not in bad and sorted(g)==['HTTP','HTTPS','STORE'])

def parse(text,tag='',args=''):
    raw=text.replace('\x00','').split('\n')
    boots=[x.partition('boot-args = ')[2].strip() for x in raw if 'boot-args = ' in x]
    tags=set(re.findall(r'(?m)^(?:\[k70-[^]]+\] |FX\w+ )?run=([A-Za-z0-9-]+)(?=\s|$)',text))
    if len(boots)>1 or len(tags)>1 or (tag and tags and tags!={tag}) or (args and boots and args!=boots[0]):
        raise ValueError('multiple runs or unexpected boot arguments')
    if boots: args=boots[0]
    result=dict(disabled_jobs=sorted(jobs(args)),cam_hal_mounted=None,cam_service_published=None,
                cam_pmic_wl2868c_ack=None,cam_id_stable=None,cam_cci_ready=None,
                cam_rear_ovx8000_id=None,cam_front_ov16a1q_id=None,cam_ultra_imx355_id=None,
                cam_macro_gc02m1_id=None,cam_daemon_live=None,cam_frame_count=0,
                sensors_ssc_service_found=None,sensors_suids_discovered=None,sensors_live_samples=None,
                sensor_disc=0,sensor_config=0,sensor_samples=0,sensor_consumed=0,
                sensor_physical=0,sensor_rate_confirmed=0,sensor_physical_samples=0,sensor_claimed_consumption=0,
                sensor_attach=None,fp_ldob9_and_gpio_probed=None,fp_reset_edge=None,
                fp_fw_readable=None,fp_tz_fw_verified=None,fp_match=None,
                springboard_live=None,backboardd_live=None,ui_fault_lines=[],net={},store_24s=None,
                store_lookup=[],apfs={},panic_seen=False,forced_watchdog_reset=False)
    before_shutdown=True;bench_deferred=False;store_launches=store_ends=0
    result.update(image4_early=[],image4_demand=[],image4_after_mount=[])
    result['network_complete_attempts']=completed_requests(text.split('\n'))
    fw=None;rpc_gen=init_gen=open_gen=0
    result.update(listener_init=None,listener_open=None,listener_registered=None,reverse_count=0,reverse_errors=[],boot_calendar=None)
    start=end=None;steps=[];pids={};store_pid=None;alive=[];bound=None;last={};physical_tick={};rpc=None;frames={}
    ids=[];seen_summary=False;proof=[];pmic_bad=False;last_frame=None;bad_frames=0;boot_count=0
    for ln,line in enumerate(raw,1):
        line=line.strip()
        if not line:continue
        if line.startswith("Darwin Kernel Version "):
            boot_count+=1
            if boot_count>1:raise ValueError("mixed kernel sessions")
        if line.startswith("FXNET_PHASE "):result.setdefault('network_phases',[]).append(ln)

        kv=dict(re.findall(r'([a-zA-Z_0-9]+)=([^\s)]+)',line))
        def get(k):return num(kv,k)
        if 'K70 CLEAN REBOOT: starting' in line or 'syncing disks...' in line:before_shutdown=False
        if re.search(r'panic\(|ppaanniicc\(\(|nested panic|vnode_rele_ext|debugger called',line,re.I):
            result['panic_seen']=True;result.setdefault('panic_line',ln)
        if 'FORCED WATCHDOG RESET' in line:result['forced_watchdog_reset']=True
        for key,fragment in [('mount','disk2 container cleanly-unmounted flag set'),('dirty','reloading after unclean unmount'),
                             ('sync','syncing disks...'),('restart','MACH Reboot'),('halt','K70 CLEAN REBOOT: PE_halt_restart'),
                             ('pending','VFS_PENDING')]:
            if fragment in line:result['apfs'].setdefault(key,ln)
        if re.search(r'\b(?:nx|apfs)_[^:]*:.*(?:I/O error|checksum (?:error|mismatch)|corrupt|failed to flush)',line,re.I) or re.search(r'data\(st=.*?err=[1-9]',line):
            result['apfs'].setdefault('fs_error',ln)
        if 'AppleImage4:' in line and 'magazine[' in line:
            if 'initial demand write failed' in line:result['image4_demand'].append(ln)
            if 'magazine[cptx]: magazine data cannot be written' in line:
                result['image4_after_mount' if result['apfs'].get('mount') else 'image4_early'].append(ln)
        if 'apfs_vfsop_unmount' in line:
            match=re.search(r'disk([235]) nx_num_vols_mounted is 0',line)
            if match:proof.append(('disk'+match[1],ln))
            match=re.search(r'numMountedAPFSVolumes (\d+)',line)
            if match:proof.append((match[1],ln))
        if before_shutdown:
            for proc,key in [('SpringBoard','springboard_live'),('backboardd','backboardd_live'),('cameracaptured','cam_daemon_live')]:
                m=re.search(r'\[fuxi-ui\]\s+'+proc+r'\[(\d+)\] fp=\d+MB thr=[1-9]',line)
                if not m:m=re.search(r'FXPROC name='+proc+r' pid=([1-9]\d*) running=1\b',line)
                if m:
                    if key in pids and pids[key]!=m[1] and key!='cam_daemon_live':result['ui_fault_lines'].append(ln)
                    pids[key]=m[1];result[key]=True
                if re.search(r'(?:sheng-exc|sheng-exit|fuxi-exit): '+proc+r'\[\d+\]',line):
                    result[key]=False
                    if key!='cam_daemon_live':result['ui_fault_lines'].append(ln)
        if line.startswith('FXBENCH_DEFER '):bench_deferred=True
        if line.startswith('FXBENCH_UI_BEGIN '):start=ln if start is None else -1
        if 'FXBENCH_UI_STEP ' in line:steps.append((get('cyc'),kv.get('app',''),get('ok'),ln))
        if line.startswith('FXBENCH_UI_END '):end=ln if end is None and kv.get('launched')=='12/12' else -1
        if re.match(r'FXNET_(?:HTTP|HTTPS|STORE) ',line):
            result['net'].setdefault(line.split()[0],[]).append([ln,get('status'),get('bytes'),kv.get('err'),get('dns_rc'),get('body_ok')])
        if line.startswith(('FXNET_STORE ','FXNET_HTTP ','FXNET_HTTPS ')) and get('attempt')>0:
            result.setdefault('network_attempts',[]).append(dict(line=ln,kind=line.split()[0],attempt=get('attempt'),status=get('status'),bytes=get('bytes'),err=kv.get('err'),body=get('body_ok'),same=get('same'),ms=get('ms'),utc=get('utc')))
        if line.startswith('FXSTORE_LOOKUP '):result['store_lookup'].append([ln,get('status'),kv.get('err')])
        if line.startswith('FXSTORE_LAUNCH '):
            store_launches+=1
            store_pid=get('pid') if get('ok')==1 and get('pid')>0 else None;alive=[];result['store_24s']=False
        if line.startswith('FXSTORE_ALIVE '):
            alive.append(get('sec') if store_pid==get('pid')==get('cur') else -1)
        if line.startswith('FXSTORE_SUMMARY '):
            store_ends+=1
            result['store_24s']=store_launches==store_ends==1 and get('launched')==get('survived_24s')==1 and store_pid==get('pid') and alive==list(range(4,25,4))
        if 'camera: hal mount stage 5 status 0' in line:result['cam_hal_mounted']=True
        if '[k70-m6] cam(svc=1 ' in line:result['cam_service_published']=True
        if line.startswith('[k70-cam-pmic] ACK @0x35'):result['legacy_ack_35']=True
        if line.startswith('[k70-cam-id] '):
            if seen_summary:pmic_bad=True
            if get('addr7')==47 and get('rc')==0:
                result['cam_pmic_wl2868c_ack']=True
                ids.append((get('pair'),get('reg'),get('byte')))
            else:pmic_bad=True
        if line.startswith('[k70-cam-pmic] mode=id_only ') and 'cleanup' in kv:
            if seen_summary:pmic_bad=True
            seen_summary=True
            result['cam_id_stable']=get('addr7')==47 and get('pairs')==2 and get('init')==get('match')==get('cleanup')==1 and get('ldo_writes')==0 and ids==[(0,0,130),(0,1,51),(1,0,130),(1,1,51)]
        if line.startswith('[k70-cam-slot] ') and result['cam_id_stable'] and not pmic_bad:
            if get('slot')==2 and get('cci')==0 and get('master')==1 and get('reset')==1:
                result['cam_cci_ready']=True
                result['cam_ultra_imx355_id']=get('id')==0x355 and get('reads')>=2 and get('rc')==0
        if line.startswith('[k70-cam-frame] ') and result['cam_ultra_imx355_id'] and get('slot')==2 and kv.get('source')=='sensor':
            current=get('seq'),get('ts')
            if (current[0]>=0 and current[1]>0 and get('valid_bytes')==get('stride')*2464 and get('stride')==4112
                and get('faults')==0 and get('sof')==get('eof')==get('done')==1 and get('test_pattern')==0
                and get('pixel_max')>get('pixel_min')>=0 and get('pixel_max')<1024 and get('cache_sync')==1
                and (not last_frame or (current[0]==last_frame[0]+1 and current[1]>last_frame[1]))):
                frames[current[0]]=current[1];last_frame=current
            else:bad_frames+=1
        if line.startswith('[k70-rpc] '):
            key=(get('epoch'),get('ctx'))
            if kv.get('op')=='attach':
                rpc=key if key[0]>0 and key[1]>0 and key[1]&3==2 and get('pd')==2 and get('tx')==0 and get('bytes')==40 and get('sc')==65536 else None
                rpc_gen=init_gen=open_gen=0
                result.update(sensor_attach=None,listener_init=None,listener_open=None,listener_registered=None)
            if kv.get('op')=='end' and key==rpc:
                result['sensor_attach']=get('final')==1 and get('rx_len') in (16,24) and get('flags') in (0,3) and get('ret')==0
                if result['sensor_attach']:rpc_gen=key[0]
                rpc=None
        if line.startswith('[k70-listener] ') and get('epoch')==rpc_gen and rpc_gen and 'init2' in kv:
            init_gen=rpc_gen if get('init2')==0 else 0
            result['listener_init']=bool(init_gen)
        if line.startswith('[k70-ssc-open] ') and init_gen:
            if get('epoch')==init_gen and get('ctx')==(init_gen<<32|0xc2) and get('sc')==0x20200 and get('tx')==0 and get('bytes')==40:
                open_gen=init_gen
            elif open_gen==init_gen and 'result' in kv:
                result['listener_open']=get('state')==2 and get('len') in (16,24) and get('remote_valid')==get('handle_valid')==1 and get('ret')==get('dl')==get('result')==0
        if line.startswith('[k70-ssc-reg] ') and open_gen and result['listener_open'] and get('epoch')==open_gen:
            result['listener_registered']=get('ctx')==(open_gen<<32|0x142) and get('tx')==get('ret')==0 and get('state')==2 and get('valid')==1 and get('len') in (16,24)
        if line.startswith('[k70-listener] op=reverse ') and get('n')>0 and get('bytes')>=0 and get('sc')>0 and get('rc')>=0:
            result['reverse_count']+=1
            if get('rc'):result['reverse_errors'].append([ln,get('n'),get('sc'),get('rc')])
        if line.startswith('[k70-calendar] '):
            result['boot_calendar']=dict(line=ln,read=get('read'),seconds=get('seconds'),old=get('old'),applied=get('applied'),readback=get('readback'))
        if line.startswith('[k70-ssc] '):
            ev=kv.get('event')
            if ev in ('down','bind'):
                for name in ('sensor_disc','sensor_config','sensor_samples','sensor_consumed','sensor_physical','sensor_rate_confirmed','sensor_physical_samples','sensor_claimed_consumption'):result[name]=0
                last.clear();physical_tick.clear();bound=None;result['sensors_ssc_service_found']=False
                if ev=='down':rpc=None
                if ev=='bind' and get('svc')==400 and min(get('node'),get('port'),get('epoch'))>0 and get('inst')>=0:
                    bound=get('epoch');result['sensors_ssc_service_found']=True
            i=get('slot')
            if bound!=get('epoch') or not 0<=i<5:continue
            bit=1<<i
            # Legacy transcripts can prove a decoded vector without proving its
            # source. A failed reconfiguration invalidates all earlier handoffs.
            if ev in ('suid','config'):
                for key in ('sensor_config','sensor_samples','sensor_consumed','sensor_rate_confirmed','sensor_physical_samples','sensor_claimed_consumption'):
                    result[key]&=~bit
                last.pop(i,None);physical_tick.pop(i,None)
            if ev=='suid':
                result['sensor_disc']&=~bit;result['sensor_physical']&=~bit
                if get('candidates')==1:
                    result['sensor_disc']|=bit
                    if get('physical')==1 and 1<=get('offers')<=4:result['sensor_physical']|=bit
            if ev=='config' and result['sensor_disc']&bit:
                if 0<get('txn')<=65535 and get('ok')==1 and get('result')==get('code')==0:
                    result['sensor_config']|=bit
                    if get('bytes')>0 and (get('hz_milli')>0 or (i==2 and get('hz_milli')==0)):
                        result['sensor_rate_confirmed']|=bit
            if ev=='sample' and result['sensor_config']&bit and get('valid')==1 and get('dsp_ts')>last.get(i,0):
                values=kv.get('value','').split(',');dims=1 if i in (2,3) else 3
                if (get('dims')==dims and len(values) in (dims,3)
                    and all(re.fullmatch(r'-?\d{1,10}',a) and -2147483648<=int(a)<2147483648 for a in values)
                    and all(int(a)==0 for a in values[dims:]) and (i!=2 or int(values[0])>=0)
                    and (i!=3 or int(values[0]) in (0,1))):
                    last[i]=get('dsp_ts');result['sensor_samples']|=bit
                    if (result['sensor_rate_confirmed'] & result['sensor_physical'] & bit and
                        get('count')>0 and get('host_ns')>0):
                        result['sensor_physical_samples']|=bit;physical_tick[i]=get('dsp_ts')
            if ev=='consume' and last.get(i)==get('dsp_ts') and get('accepted')==1:
                result['sensor_claimed_consumption']|=bit
                if physical_tick.get(i)==get('dsp_ts') and kv.get('consumer') in ('CoreMotion','IOHIDEventDriver') and get('matched')==1:
                    result['sensor_consumed']|=bit
        if line.startswith('[k70-gf-verify] '):
            fw=kv.get('source')=='modem_b' and get('verified')==get('expected')==10 and get('rc')==0 and get('ms')>=0
        if line.startswith('[k70-fp] ') and 'fw_open_rc' in kv:
            result['fp_ldob9_and_gpio_probed']=get('power_rc')==0 and get('reset')==get('restore')==1
            result['fp_reset_edge']=get('reset')==get('edge')==1
            readable=get('fw_open_rc')==0 and get('handle_valid')==1 and get('fw_bytes')>0
            result['fp_fw_readable']=readable
            result['fp_tz_fw_verified']=None
            if readable and kv.get('digest')=='failed':result['fp_tz_fw_verified']=False
            if readable and kv.get('digest')=='ok' and fw is not None:
                result['fp_tz_fw_verified']=fw and get('fw_bytes')==15372376
            fw=None
    if pmic_bad:result['cam_id_stable']=False
    result['cam_frame_count']=len(frames) if not pmic_bad and not bad_frames else 0
    result['cam_frame_rejected']=bad_frames
    if bound:
        result['sensors_suids_discovered']=bool(result['sensor_disc'])
        result['sensors_live_samples']=bool(result['sensor_physical_samples'])
    result['bench_steps']=len(steps)
    result['bench_launched']=sum(x[2]==1 for x in steps)
    result['bench_complete']=bool(start and end and 0<start<end and all(start<x[3]<end for x in steps)
            and [x[:3] for x in steps]==[(i,'com.apple.'+app,1) for i in (1,2,3) for app in APPS]
            and not bench_deferred and not result['ui_fault_lines'] and not result['panic_seen'])
    a=result['apfs'];a['sequence']=proof
    a['closed']=bool([x[0] for x in proof]==['disk2','2','disk3','1','disk5','0'] and 0<a.get('sync',0)<proof[0][1]
                     and proof[-1][1]<a.get('restart',0)<a.get('halt',0) and not result['panic_seen'] and not result['forced_watchdog_reset'] and not a.get('fs_error'))
    return result
