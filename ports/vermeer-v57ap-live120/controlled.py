"""Temporary RAM Data camera tests, bound vermeer only. Never flash, format or attach owner Data."""
import sys,os,re,hashlib,subprocess
from pathlib import Path
# The filename would shadow the project's ram_trial when loading full_trial.
sys.path.insert(0,'tools')
import temporary as p
from temporary import t,B,ROOT,REPORT,load,sha,output,require,once,follow_safe
import inspect_overlay as ap
import rebound
roles={'ramref':('be86301744004f323c8a7e250b5099c6f6029c64af3555d260b51c5ac6aa56c5',2,None,140)}
if (B/'approved-images.json').exists():
 for name,item in load(B/'approved-images.json').items():
  assert name not in roles and re.fullmatch('[a-z]+[0-9]*',name) and len(item)==4
  roles[name]=tuple(item)
reference=load(REPORT/'full-r2-20261216-1149-au2125-k3-speaker-build.json')
def ok(k):
 return (B/(k+'.exit')).read_text().strip()=='EXIT:0'
def tag(role):return B.name+'-'+role
def proof(role):
 assert __debug__ and role in roles and ok('overlay-seed') and ok('overlay-device')
 assert '可以，继续隔离试机，暂时留 Android' in (B/'owner.txt').read_text()
 t.validate(reference,'speaker')
 assert reference['sha256']=='e693aaca1b4a7e2d7d564071ffd1c608e97f89a5c2ff104fa502dc16168f2fda'
 pin,mode,prev,duration=roles[role]
 info=load(B/(role+'-proof.json'))
 spec=load(ROOT/info['report'])
 assert info['role']==role and info['mode']==mode and not info['write_windows']
 source=role
 if role=='qstaged2':
  source='qstaged'
  assert mode==23 and duration==145 and prev==source and ok('staged2-boundaries') and pin==roles[source][0]
  assert info==dict(load(B/'qstaged-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qspan2':
  source='qspan'
  assert mode==23 and duration==145 and prev==source and ok('span2-boundaries') and pin==roles[source][0]
  assert info==dict(load(B/'qspan-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qtiltlong':
  source='qtilt'
  assert mode==5 and duration==260 and prev=='qinputpark' and pin==roles[source][0]
  assert info==dict(load(B/'qtilt-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qhdr2':
  source='qhdr'
  assert mode==23 and duration==145 and prev==source and ok('hdr2-boundaries') and pin==roles[source][0]
  assert info==dict(load(B/'qhdr-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qctl2':
  source='qpathctl'
  assert mode==23 and duration==145 and prev==source and ok('ctl2-boundaries') and pin==roles[source][0]
  assert info==dict(load(B/'qpathctl-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qrxredo':
  source='qrxhfi'
  assert mode==23 and duration==145 and prev==source and ok('rxredo-boundaries') and pin==roles[source][0]
  assert info==dict(load(B/'qrxhfi-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qfront2':
  source='qfront'
  assert mode==23 and duration==145 and prev==source and pin==roles[source][0]
  assert info==dict(load(B/'qfront-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qmacro3':
  source='qmacro2'
  assert mode==23 and duration==145 and pin==roles[source][0]
  assert info==dict(load(B/'qmacro2-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qmain2':
  source='qmain'
  assert mode==23 and duration==145 and pin==roles[source][0]
  assert info==dict(load(B/'qmain-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qrxagain':
  source='qrxsource'
  assert mode==23 and duration==175 and prev==source and ok('waitproof-qrxsource') and pin==roles[source][0]
  assert info==dict(load(B/'qrxsource-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qtimerb':
  source='qtimer'
  assert mode==23 and duration==145 and prev==source and ok('wakerefusal-qtimer')
  assert info==dict(load(B/'qtimer-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='qdrepeat':
  source='qdpath'
  assert mode==15 and duration==110 and prev==source and ok('repeat-qdpath')
  assert info==dict(load(B/'qdpath-proof.json'),role=role,same_original_image=source,new_build=False)
 if role=='gaterepeat':
  source='gateidle'
  assert info==dict(load(B/'gateidle-proof.json'),role=role,same_original_image=source,new_build=False)
 assert spec['variant']==info['variant'] and spec['variant'].endswith('-c2318-'+source)
 assert spec['sha256']==info['sha256']==pin==sha(ROOT/spec['file']) and sha(ROOT/spec['fat_file'])==spec['fat_sha256']
 assert spec['allow_regression'] and spec['unixnu_only_guard'] and not spec['allow_flash'] and spec['double_pack_identical'] and spec['host_verified']
 assert all(spec[k]==reference[k] for k in ('data_seed','bytes','fd_sha256','dtb_sha256','adt'))
 if role in ('qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5'):
  assert spec['trust_entries'] in (reference['trust_entries'], reference['trust_entries']+1) if isinstance(reference['trust_entries'],int) else True
 else:
  assert spec['trust_entries']==reference['trust_entries']
 assert not (ROOT/spec['file']).is_symlink() and (ROOT/spec['file']).stat().st_size==spec['bytes']
 args=spec['kernel_args'].split()
 expect=reference['kernel_args'].replace('data-persist=2','data-persist=0').replace('camera=2','camera='+str(mode))+' log=0'
 if role in ('qtilt','qtiltlong','qcadence','qbudget','qfeature','qcap','qready','qminimum','qnonwake','qpull','qfast','qmatch','qcurrent','qaxes','qcursor','qsinks','qloc','qvendor','qd6','qlock','qsensor2','qvsync60'):
  assert mode==5 and duration==({'qtilt':225,'qtiltlong':260,'qcadence':260,'qbudget':205,'qfeature':205,'qcap':205,'qready':205,'qminimum':205,'qnonwake':205,'qpull':205,'qfast':205,'qmatch':205,'qcurrent':205,'qaxes':205,'qcursor':205,'qsinks':205,'qloc':205,'qvendor':205,'qd6':205,'qlock':205,'qsensor2':205,'qvsync60':205}[role])
  if role=='qloc':expect=expect.replace('lite=1','lite=3')
  expect=expect.removesuffix(' log=0')+' cmread=2 log=0'
 if role.startswith('q'):
  expect=expect.replace('audio=21','audio=0').replace('fingerprint=1','haptics=0')
  if role=='qvsync60': expect=expect.replace('vsync=120','vsync=60')
  if role in ('qoptics','qhdr','qhdr2','qstrobe','qburst','qburstb','qfront','qfront2','qmacro','qmacro2','qmacro3','qmacro4','qmain','qmain2','qmain3','qmain4','qmain5','qmain6','qstaged2','qstaged','qmargin','qphase','qvblank','qduo','qspan2','qspan','qack','qshot'):
   assert mode==23 and duration==145 and len(expect.encode())==942
   expect=expect.removesuffix(' log=0')+' csil=1 log=0'
  elif role in ('qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5'):
   assert mode==4 and duration==240
   expect=' '.join(x for x in expect.removesuffix(' log=0').split() if x!='disable-jobs=com.apple.cameracaptured')+' csil=1 camlive-auto=1 log=0'
  assert ('csil=1' in args)==(role in ('qoptics','qhdr','qhdr2','qstrobe','qburst','qburstb','qfront','qfront2','qmacro','qmacro2','qmacro3','qmacro4','qmain','qmain2','qmain3','qmain4','qmain5','qmain6','qstaged2','qstaged','qmargin','qphase','qvblank','qduo','qspan2','qspan','qack','qshot','qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5'))
  assert ok('build-'+source+('-prepared' if source in ('qnonwake','qcurrent','qwideid','qrxsource','qoptics','qhdr','qrxhold','qmargin','qmacro','qmain5') else '')) and {'haptics=0','audio=0'}<=set(args)
  assert not any(k.startswith(('fingerprint=','audio-tone-ms=')) for k in args)
  if role[1:] in ('translate','mxc','writer','pllzero','pllthree'):
   original=load(B/(role[1:]+'-proof.json'))
   base=load(ROOT/original['report'])
   assert original['kernel']==info['kernel'] and original['mode']==mode
   assert {k for k,v in base['members'].items() if spec['members'][k]!=v}=={'EFI/UniXNU/Payloads/kernel.macho.adt','EFI/UniXNU/unixnu.toml'}
  if prev=='qslots':
   assert role=='qearly' and mode==5
  elif prev=='qlivecam':
   assert role=='qvendor' and mode==5
  elif prev=='qiris':
   import check_deferred
   assert role=='qdsnap' and mode==15 and ok('deferredproof-qiris') and check_deferred.check(prev)==load(B/'qiris-deferred.json')
  elif prev=='qstaged':
   import check_staged_decline
   assert role=='qstaged2' and source==prev and mode==23 and duration==145 and pin==roles[prev][0]
   assert ok('block-qstaged') and check_staged_decline.check()==load(B/'qstaged-block.json')
  elif prev=='qmeter':
   import quiet_meter
   assert role=='qmread' and quiet_meter.check(prev)==load(B/'qmeter-quiet.json')
  elif prev.startswith('q'):
   import quiet_check
   assert quiet_check.check(prev)['disabled']
 assert spec['kernel_args']==expect and len(set(v.partition('=')[0] for v in args))==len(args)
 assert spec['kernel_args_bytes']==len(expect.encode())<=950 and 90<=duration<=(260 if role in ('qtiltlong','qcadence','qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5') else 225) and spec['watchdog_reset_seconds']==360
 assert {'owner-dataprotect=1','vermeer-root-partition=unixnu','data-persist=0','log=0','thermal=1','vermeer_usb=1','k70_reset_s=360'}<=set(args)
 if role not in ('qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5'):assert 'disable-jobs=com.apple.cameracaptured' in args
 assert not any(a.startswith(('sheng-data-reset','k70-fix-perm')) for a in args)
 assert spec['members'].keys()==reference['members'].keys()
 main='EFI/UniXNU/Payloads/kernel.macho'
 allowed={main+'.adt','EFI/UniXNU/unixnu.toml'}
 if prev:allowed.add(main)
 if role in ('qtilt','qtiltlong','qcadence','qbudget','qfeature','qcap','qready','qminimum','qnonwake','qpull','qfast','qmatch','qcurrent','qaxes','qcursor','qsinks','qloc','qvendor','qd6','qlock','qsensor2','qvsync60'):
  import ram_pack
  observer=ram_pack.existing_observer(role)
  assert all(spec['members'][k]==h for k,h in observer.items())
  allowed.update(observer)
 if role in ('qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5'):
  exp_g = '5bf38f092fa36c1aa182eff83559939ce35768a16ab142f37b9d387c5e4682ea' if role=='qlivecam5' else '271d8ed6f7146b72ea7900ea729830a64410652c49b8cda8e0519285f37fec44'
  exp_t = '8efdcd02d1da87ca1c921b5c5892fd8016b0bdab28a1c07fea5250b6237f4f4b' if role=='qlivecam5' else 'ccbc8b47344519b89d74389a4b89ba75288bfe28019e51de36d6668881b37cfd'
  assert spec['members'][main+'.gpuaddon']==exp_g
  assert spec['members'][main+'.trustcache']==exp_t
  allowed.update({main+'.gpuaddon',main+'.trustcache'})
 assert {k for k,h in reference['members'].items() if spec['members'][k]!=h}==allowed
 for k,hh in spec['members'].items():
  buf=subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+k,'-'])
  assert hashlib.sha256(buf).hexdigest()==hh
  if k.endswith('toml'):assert expect.encode() in buf and b'data-persist=2' not in buf
  if k.endswith('adt'):assert b'data-persist=2' not in buf and b'sheng-data-reset' not in buf
  if k==main:
   assert hh==info['kernel'] and all(x in buf for x in (b'K70DBG004',b'watchdog_graceful',b'[k70-cam-id]',b'[k70-aw] stage='))
   assert b'[k70-d6] mode=' not in buf
   if role!='ramref':
    assert b'[k70-scratch] attach memory=1 persistent=0' in buf and b'[k70-scratch] pages=' in buf
    assert b'NativeRamBlock: persistent store refused' not in buf
   if mode>4: assert b'[k70-imx-' in buf
 prior=load(B/'overlay-phone.json')
 assert prior['header']['seed_matches'] and not prior['bad'] and not prior['invalid'] and prior['newest'][-1][0]==53620
 assert load(B/'port.json')==load(REPORT/'d6-20261216-1622/port.json')
 if not prev:
  assert ok('pack-ramref')
  ref=load(B/'android-preflight.json')
 else:
  assert prev in roles and load(B/(prev+'-unchanged.json'))['matches']
  old=load(output(tag(prev),'summary.json'))
  assert old['protected'] and not old['apfs'].get('dirty')
  if role=='ramfix':
   # The previous run panicked while writing a RAM seed. No user Data
   # mount. This test alone changes the RAM backend that caused the error.
   assert prev=='ramref' and ok('ramref-guard') and ok('ram-host-llvm') and ok('ram-host-xc')
   assert old['panic_seen'] and old['safety_stop'] and not old['apfs']['closed']
   assert old['log_sha256']=='d93179b36dc8fd1da712649c71d3621704a70f3adbbbd5efe91e796acdae904e'
   assert sha(B/'ramref-unchanged.json')=='d781e764c63ea1d885e53d9e03e9eab8f83797f57bdd125426de4b8b35847604'
  elif prev=='qcadence':
   import check_budget
   assert role=='qbudget' and mode==5 and duration==205 and not ok(prev)
   assert old['safety_stop'] and old['safety_events']==['safety:storage'] and old['apfs']['closed'] and not old['panic_seen']
   check_budget.inputs(role,prev,info,subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+main,'-']))
  elif prev=='qslots':
   # Leave the failed mapping code out of this independent sensor build.
   # Require the complete Android rebound, including the metadata census.
   import early_gate
   assert role=='qearly' and mode==5 and not ok('qslots')
   assert old['panic_seen'] and old['safety_stop'] and not old['apfs']['closed'] and not old['image4_demand']
   assert old['log_sha256']=='f4bf393777c62d9b33e7b09d4c6317ca68f0776c91f44e9e0b47e3df2cec7427'
   early_gate.authorize(role,prev,info,subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+main,'-']))
  elif prev=='qlivecam':
   # qlivecam panicked on missing OSMetaClass::preModLoad before powering the camera.
   # Follow with independent sensor build qvendor after verifying full Android rebound & 13/13 unchanged Data.
   assert role=='qvendor' and mode==5 and not ok('qlivecam')
   assert old['panic_seen'] and old['safety_stop'] and not old['apfs']['closed'] and not old['image4_demand']
   assert old['log_sha256']=='36a20ee09d043e3610f83c8fcbfc2dc52e88937b5e3a319670fb4541bf54536a'
   assert load(B/'qlivecam-unchanged.json')['matches'] and ok('review-qlivecam-panic') and ok('stock-qlivecam')
   import check_qvendor
   check_qvendor.authorize(role,prev,info,subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+main,'-']))
  else:
   # Keep the initial failed host result. This exact failure was after
   # successful shutdown and protected Android snapshot. The read-only
   # same-boot comparison was rerun as a separate, recorded action.
   if prev=='survey':
    assert not ok(prev) and ok('survey-recheck') and ok('review-survey')
    assert sha(B/'survey.log')=='914a7111c12afcb84c5e9cdb2e7e6158cea5f67600d3ff6b1df607e588f49887'
    assert sha(B/'survey-unchanged.json')=='79f66f67f2d6e93a8faf585e091479cfef363a4ee35d4812b56cb47a58435fb5'
    assert sha(B/'survey-review.json')=='e5c94e338817d26b637489e9c31375e2542d151e4d2d02a577f28df91086e72b'
    assert sha(B/'survey-recheck.log')=='3c8b3195d42c6f22fd6e0a3f926cfa170fa12599e37917db3f37b83802966609'
   elif prev=='qphysoft':
    # The first process lost ioreg while waiting for fastboot. Verify
    # exactly one subsequent command and one complete shutdown.
    assert role=='qrails' and mode==23 and not ok(prev)
    assert all(ok(q) for q in ('loader-retry','qphysoft-resume','review-qphysoft','phy-qphysoft','quiet-qphysoft'))
    assert sha(B/'qphysoft.log')=='28ab6261033d62a926ca04066881e458dca465beb5ed85bafbbe1e344166449b'
    assert sha(output(tag(prev),'before.json'))=='4af78099a250801f0d31f828aae81709fd70122e8c9a3783fd17035c40d50939'
    assert sha(output(tag(prev),'boot.json'))=='13a2f49ef9063f5707e471890783d35fa38d6e481aff86e2bccd187301938524'
    assert sha(B/('attempt-'+tag(prev)+'.json'))=='07d96cb257fccedcaf8b8ae3b4353785a0019635ecab50dcb9d46328390972fb'
    proceed=load(output(tag(prev),'boot.json'))
    assert proceed['requested_bootloader_at'] is None and proceed['command_accepted'] and not proceed['flash']
    assert proceed['image_sha256']==roles[prev][0] and not proceed['partition_writes']
    assert load(B/'qphysoft-unchanged.json')['matches'] and all(load(B/'qphysoft-unchanged.json')['comparison'].values())
   elif prev=='qphyxo':
    import finish_phyxo
    assert role=='qphyread' and mode==22 and not ok(prev)
    assert ok('qphyxo-resume') and ok('review-qphyxo') and ok('phy-qphyxo')
    assert finish_phyxo.verify()[0]==tag(prev)
    assert sha(output(tag(prev),'after.json'))=='6d4c220e3f9a5180619971b0469574931c12dc7ecb78a1cfc5042a24d7c000a9'
    assert sha(output(tag(prev),'summary.json'))=='5178c16d837dd2f94999c9dfa8a2242bebd795495450cec5755e77ac17c10e88'
    assert sha(B/'qphyxo-unchanged.json')=='b399d3268794018c8fbdf2143c7663b3614d85d6d9474ce806ed03903c06d8c3'
    assert sha(B/'qphyxo-resume.log')=='605c9ec705b066e217ff584ad486f04f7021adc799fe30a21aa468823d6463f2'
   elif prev=='qdpath':
    import qd_loss
    assert role=='qdrepeat' and pin==roles[prev][0] and qd_loss.verify()
    assert not ok(prev) and ok('qdpath-reread') and ok('qdpath-return') and old['repeat_required'] and not old['args_seen']
   else:assert ok(prev)
   assert old['apfs']['closed'] and not old['safety_stop'] and not old['panic_seen']
   review=load(B/(prev+'-review.json'))
   assert review['isolation_ok'] and review['raw']==old['log_sha256'] and review['hash']==old['image_sha256']
   assert review['unchanged']
   if prev=='gateidle':
    # The driver reported both matches, but the transport lost one raw line.
    # Only an identical no-power clocks repeat is allowed from this state.
    assert role=='gaterepeat' and mode==11 and pin==roles[prev][0] and ok('gateidle')
    assert not review['stable_id'] and not ok('clocks-gateidle') and ok('review-gateidle')
    assert sha(B/'gateidle-review.json')=='80b64fa7fc8b2542dbf60b453b091affb52c5e61070c3634cb2220c32e6f544e'
    assert review['raw']=='277d4da05a885b66be7010f9d1b935682eca6b403b9195f175d6a39c0f45a725'
    assert len(review['pmic'])==3 and review['board']==[[467,'pairs=2 id_ok=1 config_ok=1 ldo_writes=0 cleanup=1 power=0 frames=0']]
    assert set(review['camera']['rcg'])=={'phase=8 rc=0 close=0 fail=0x0 value=0x0 open=1 mclk1=1 closed=1'}
    assert not set(review['camera']).intersection(('lease','vote','power','ids','hub','supply'))
   elif prev=='qfast' and role=='qhdr':
    import check_fast_gap
    assert mode==23 and check_fast_gap.before_new_observation()
   else:assert review['stable_id']
   if mode==5 and role.startswith('q'):
    extra=subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+main,'-'])
    if role=='qppoll':
     import check_ppoll
     assert duration==150
     check_ppoll.authorize(role,prev,info,extra)
    elif role=='qpanel':
     import check_panel
     assert duration==150
     check_panel.authorize(role,prev,info,extra)
    elif role=='qscan':
     import check_scan
     assert duration==150
     check_scan.authorize(role,prev,info,extra)
    elif role=='qloc':
     import check_qloc
     check_qloc.authorize(role,prev,info,extra)
    elif role=='qvendor':
     import check_qvendor
     check_qvendor.authorize(role,prev,info,extra)
    elif role=='qd6':
     import check_qd6
     check_qd6.authorize(role,prev,info,extra)
    elif role=='qlock':
     import check_qlock
     check_qlock.authorize(role,prev,info,extra)
    elif role=='qsensor2':
     import check_qsensor2
     check_qsensor2.authorize(role,prev,info,extra)
    elif role=='qvsync60':
     import check_qvsync60
     check_qvsync60.authorize(role,prev,info,extra)
    elif role=='qcursor':
     import check_cursor
     assert mode==5 and duration==205
     check_cursor.authorize(role,prev,info,extra)
    elif role=='qsinks':
     import check_sinks
     assert mode==5 and duration==205
     check_sinks.authorize(role,prev,info,extra)
    elif role=='qaxes':
     import check_axes
     assert mode==5 and duration==205
     check_axes.authorize(role,prev,info,extra)
    elif role=='qcurrent':
     import check_current
     assert mode==5 and duration==205
     check_current.authorize(role,prev,info,extra)
    elif role=='qmatch':
     import check_match
     assert mode==5 and duration==205
     check_match.authorize(role,prev,info,extra)
    elif role=='qfast':
     import check_fast
     check_fast.authorize(role,prev,info,extra)
    elif role=='qpull':
     import check_pull
     check_pull.authorize(role,prev,info,extra)
    elif role=='qnonwake':
     import check_nonwake
     check_nonwake.authorize(role,prev,info,extra)
    elif role=='qminimum':
     import check_minimum
     check_minimum.authorize(role,prev,info,extra)
    elif role=='qready':
     import check_ready
     check_ready.authorize(role,prev,info,extra)
    elif role=='qcap':
     import check_cap
     check_cap.authorize(role,prev,info,extra)
    elif role=='qfeature':
     import check_feature
     assert sha(B/'follow_reserve.py')=='8b098b5789b31a83234aa16a0ea621027d83c43751cea34da8b5708ad4638818'
     assert (B/'follow_feature.py').read_text().rstrip()==(B/'follow_reserve.py').read_text().replace("role=='qbudget'","role=='qfeature'").rstrip()
     check_feature.authorize(role,prev,info,extra)
    elif role=='qtilt':
     import check_tilt
     check_tilt.authorize(role,prev,info,extra)
    elif role=='qtiltlong':
     import check_tilt
     check_tilt.longer(role,prev,info,extra)
    elif role=='qcadence':
     import check_cadence
     check_cadence.authorize(role,prev,info,extra)
    elif role=='qtrace':
     import check_trace
     check_trace.authorize(role,prev,info,extra)
    elif role=='qmirror':
     import check_mirror
     check_mirror.authorize(role,prev,info,extra)
    elif role=='qflush':
     import check_dispatch
     check_dispatch.authorize(role,prev,info,extra)
    elif role in ('qstreamdiag','qperiod'):
     import check_schedule
     check_schedule.authorize(role,prev,info,extra)
    else:
     import early_gate
     early_gate.authorize(role,prev,info,extra)
   if mode==4 and role in ('qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5'):
    extra=subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+main,'-'])
    import importlib
    assert duration==240
    importlib.import_module('check_'+role).authorize(role,prev,info,extra)
   if mode==6:
    assert review['mode']==5 and len(review['camera']['vio'])==2
    assert all('enable=0x0 mv=2960 mode=0x7' in row for row in review['camera']['vio'])
   if mode>=7:
    import slot2_evidence
    points=slot2_evidence.check()
    assert points['active_reference_settings']==54 and points['vio_counts']=={3:54}
    original=load(B/'domains-review.json')
    assert sha(B/'domains-review.json')=='389f3fc210a8f74a5ffa13cecd6b8b46cb5514af62812f47d311c5245c7cb675'
    assert sha(output(tag('domains'),'xnu-dmesg.log'))==original['raw'] and ok('review-domains') and ok('domains')
    assert original['isolation_ok'] and original['stable_id'] and len(original['camera']['hold'])==2
    assert all('enable=0x0 mv=1800 mode=0x7 off1800=1' in s for s in original['camera']['hold'])
    assert len(original['camera']['vote'])==1 and 'irq=0x4 stat=1 cmd=0x10101' in next(iter(original['camera']['vote']))
    if mode==7:
     assert review['mode']==6 and ok('power-host') and ok('power2-pre')
     assert b'[k70-imx-power]' in subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+main,'-'])
     assert not any(re.search(r'(?:camera|k70_reset_s|data-persist|log)=(?:8|9|10|11|12|13|14|15)$',arg) for arg in args)
    if mode>=8:
     import electrical
     post=electrical.check('power')
     assert post==load(B/'power-power.json') and post['off_after'] and post['writes_with_readback']==6
     assert post['raw']=='8ff6bd512a3bde6c750afe95369bc1f459dc3c49db6db12776b3f75f8e1bbe08'
     assert ok('power') and ok('electrical-power') and ok('gates-host') and ok('gates2-pre')
     extra=subprocess.check_output(['mcopy','-i',spec['fat_file'],'::/'+main,'-'])
     if mode not in (18,19,20,23):assert b'[k70-imx-rcg]' in extra and b'[k70-imx-cci]' in extra
     if mode==11:
      assert not b'[k70-imx-ids]' in extra
      if role=='gates':
       assert prev=='power'
      elif role=='gatefix':
       assert prev=='gates' and ok('gatefix-host') and ok('vendor-camcc-kalama-c') and ok('vendor-clk-branch-kalama-c')
       assert review['raw']=='f42b538828e32ea22b014a8ad749ca1d2eeee4c89b84c29cde2dbb4a41830a76'
       assert set(review['camera']['rcg'])=={'phase=6 rc=-13 close=0 fail=0x1406c value=0x0 open=0 mclk1=0 closed=1'}
       assert not set(review['camera']).intersection(('lease','vote','power','ids','hub','supply'))
       assert sha(B/'ref/camcc-kalama.c')=='59aa9e689ba813ee3cd90832528f6462e22b4b6e56f0605dbcb153a64d3e1c29'
       assert sha(B/'ref/clk-branch-kalama.c')=='66853f40607605cbb460bd817856207ea79e3afcb50202158c57ef4004e408c2'
       a=B/'src-r2-20261216-1149-cm170005-k3/package'
       b=B/'src-r2-20261216-1149-cm170011-k3/package'
       assert {f.name for f in a.iterdir()}=={f.name for f in b.iterdir()}
       assert [f.name for f in a.iterdir() if f.is_file() and sha(f)!=sha(b/f.name)]==['K70Imx355Clocks.h']
      elif role=='gaterepeat':
       assert prev=='gateidle' and ok('gateidle-host') and ok('build-gaterepeat') and info['kernel']==load(B/'gateidle-proof.json')['kernel']
      else:
       assert role=='gateidle' and prev=='gatefix' and ok('gateidle-host') and ok('review-gatefix')
       assert review['raw']=='79826aab713f6420a355719f5104b667b5062a98deb8365be73c20219b776c79'
       assert set(review['camera']['rcg'])=={'phase=7 rc=-16 close=0 fail=0x0 value=0x0 open=0 mclk1=0 closed=1'}
       assert set(review['camera']['cci'])=={'version=0x10070000 mask=0x1000000,0x0 irq=0x0,0x0 q=0,0,0,0 rx=0,0'}
       assert not set(review['camera']).intersection(('lease','vote','power','ids','hub','supply'))
       a=B/'src-r2-20261216-1149-cm170011-k3/package'
       b=B/'src-r2-20261216-1149-cm170018-k3/package'
       assert {f.name for f in a.iterdir()}=={f.name for f in b.iterdir()}
       assert [f.name for f in a.iterdir() if f.is_file() and sha(f)!=sha(b/f.name)]==['K70Imx355Clocks.h']
     elif mode==23 and role=='qtimerb':
      import check_wakerefusal
      assert pin==roles[prev][0]
      check_wakerefusal.again(role,prev,info,extra)
     elif mode==23 and role=='qhdr2':
      import check_hdr2
      assert duration==145
      check_hdr2.authorize(role,prev,info,extra)
     elif mode==23 and role=='qhdr':
      import check_hdr
      assert duration==145
      check_hdr.authorize(role,prev,info,extra)
     elif mode==23 and role=='qoptics':
      import check_optics
      assert duration==145
      check_optics.authorize(role,prev,info,extra)
     elif mode==23 and role=='qctl2':
      import check_ctl2
      assert duration==145
      check_ctl2.authorize(role,prev,info,extra)
     elif mode==23 and role=='qspan2':
      import check_span2
      assert duration==145
      check_span2.authorize(role,prev,info,extra)
     elif mode==23 and role=='qstaged2':
      import check_staged2
      assert duration==145
      check_staged2.authorize(role,prev,info,extra)
     elif mode==23 and role in ('qburst','qburstb'):
      import check_burst
      assert duration==145
      check_burst.authorize(role,prev,info,extra)
     elif mode==23 and role in ('qfront','qfront2'):
      import check_front
      assert duration==145
      check_front.authorize(role,prev,info,extra)
     elif mode==23 and role in ('qmacro','qmacro2','qmacro3','qmacro4'):
      import check_macro
      assert duration==145
      check_macro.authorize(role,prev,info,extra)
     elif mode==23 and role in ('qmain','qmain2','qmain3','qmain4','qmain5','qmain6'):
      import check_main
      assert duration==145
      check_main.authorize(role,prev,info,extra)
     elif mode==23 and role=='qstrobe':
      import check_strobe
      assert duration==145
      check_strobe.authorize(role,prev,info,extra)
     elif mode==23 and role=='qstaged':
      import check_staged
      assert duration==145
      check_staged.authorize(role,prev,info,extra)
     elif mode==23 and role=='qmargin':
      import check_margin
      assert duration==145
      check_margin.authorize(role,prev,info,extra)
     elif mode==23 and role=='qphase':
      import check_phase
      assert duration==145
      check_phase.authorize(role,prev,info,extra)
     elif mode==23 and role=='qvblank':
      import check_vblank
      assert duration==145
      check_vblank.authorize(role,prev,info,extra)
     elif mode==23 and role=='qduo':
      import check_duo
      assert duration==145
      check_duo.authorize(role,prev,info,extra)
     elif mode==23 and role=='qspan':
      import check_span
      assert duration==145
      check_span.authorize(role,prev,info,extra)
     elif mode==23 and role=='qack':
      import check_ack
      assert duration==145
      check_ack.authorize(role,prev,info,extra)
     elif mode==23 and role=='qshot':
      import check_shot
      assert duration==145
      check_shot.authorize(role,prev,info,extra)
     elif mode==23 and role=='qedge':
      import check_edge
      assert duration==145
      check_edge.authorize(role,prev,info,extra)
     elif mode==23 and role=='qwmctl':
      import check_wmctl
      assert duration==145
      check_wmctl.authorize(role,prev,info,extra)
     elif mode==23 and role=='qcache':
      import check_cache
      assert duration==145
      check_cache.authorize(role,prev,info,extra)
     elif mode==23 and role=='qdefer':
      import check_defer
      assert duration==145
      check_defer.authorize(role,prev,info,extra)
     elif mode==23 and role=='qpathctl':
      import check_pathctl
      assert duration==145
      check_pathctl.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxref':
      import check_rxref
      assert duration==145
      check_rxref.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxboard':
      import check_rxboard
      assert duration==145
      check_rxboard.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxlease':
      import check_rxlease
      assert duration==145
      check_rxlease.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxhold':
      import check_rxhold
      assert duration==145
      check_rxhold.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxredo':
      import check_rxredo
      assert duration==145
      check_rxredo.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxhfi':
      import check_rxhfi
      assert duration==145
      check_rxhfi.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxagain':
      import check_rxagain
      assert duration==175
      check_rxagain.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxprime':
      import check_rxprime
      assert duration==145
      check_rxprime.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxpacket':
      import check_rxpacket
      assert duration==145
      check_rxpacket.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxsource':
      import check_rxsource
      assert duration==145
      check_rxsource.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxlive':
      import check_rxlive
      assert duration==145
      check_rxlive.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxecho':
      import check_rxecho
      assert duration==145
      check_rxecho.authorize(role,prev,info,extra)
     elif mode==23 and role=='qrxjoin':
      import check_rxjoin
      assert duration==145
      check_rxjoin.authorize(role,prev,info,extra)
     elif mode==23 and role=='qtwins':
      import check_twins
      check_twins.authorize(role,prev,info,extra)
     elif mode==23 and role=='qpaired':
      import check_dual
      check_dual.authorize(role,prev,info,extra)
     elif mode==23 and role in ('qparkcheck','qsrca','qsrcb','qtimer','qifehigh','qdecodehi'):
      import check_wake
      check_wake.authorize(role,prev,info,extra)
     elif mode==23 and role=='qreceipt':
      import check_receipt
      check_receipt.authorize(role,prev,info,extra)
     elif mode==23 and role=='qiris2':
      import check_iris2
      check_iris2.authorize(role,prev,info,extra)
     elif mode==23 and role=='qiris':
      import check_iris
      check_iris.authorize(role,prev,info,extra)
     elif mode==23 and role in ('qindex','qelements','qrails'):
      import check_supply
      check_supply.authorize(role,prev,info,extra)
     elif mode==22 and role=='qentry':
      import check_entry
      check_entry.authorize(role,prev,info,extra)
     elif mode==22 and role=='qfields':
      import check_fields
      check_fields.authorize(role,prev,info,extra)
     elif mode==22 and role=='qlanes':
      import check_lanes
      check_lanes.authorize(role,prev,info,extra)
     elif mode==22 and role=='qcounts':
      import check_counts
      check_counts.authorize(role,prev,info,extra)
     elif mode==22 and role=='qtiming':
      import check_timing
      check_timing.authorize(role,prev,info,extra)
     elif mode==22 and role=='qsetread':
      import check_settle
      check_settle.authorize(role,prev,info,extra)
     elif mode==22 and role in ('qphyxo','qphyread','qphyraw','qphymux','qphysoft'):
      import check_phy
      check_phy.authorize(role,prev,info,extra)
     elif mode==17 and role in ('frontid','macroid'):
      import check_aux
      check_aux.authorize(role,prev,info,extra)
     elif mode==21 and role in ('qpllzero','qpllthree'):
      import check_pll
      check_pll.authorize(role,prev,info,extra)
     elif mode==20 and role=='qmxc':
      import check_corner
      check_corner.authorize(role,prev,info,extra)
     elif mode==19 and role=='selfown':
      import check_ownership
      check_ownership.authorize(role,prev,info,extra)
     elif mode==18 and role=='qselector':
      import check_feedback
      check_feedback.selector(role,prev,info,extra)
     elif mode==18 and role=='qvrm':
      import check_feedback
      check_feedback.authorize(role,prev,info,extra)
     elif mode==18 and role=='arcread':
      import check_arc
      check_arc.authorize(role,prev,info,extra)
     elif mode==17 and role=='qwideid':
      import check_wideid
      assert duration==110
      check_wideid.authorize(role,prev,info,extra)
     elif mode==16 and role=='qdig':
      import check_dig
      assert duration==110
      check_dig.authorize(role,prev,info,extra)
     elif mode==16 and role=='qwide':
      import check_wide
      assert duration==110
      check_wide.authorize(role,prev,info,extra)
     elif mode==16 and role in ('selfclk','macroclk','wideclk','selfpad'):
      import check_port
      check_port.authorize(role,prev,info,extra)
     elif mode==15 and role=='qparked':
      import check_parked
      check_parked.authorize(role,prev,info,extra)
     elif mode==15 and role=='qarmed':
      import check_armed
      check_armed.authorize(role,prev,info,extra)
     elif mode==15 and role=='qbanked':
      import check_banked
      check_banked.authorize(role,prev,info,extra)
     elif mode==15 and role=='qdrepeat':
      import check_decoder
      check_decoder.repeat(role,prev,info,extra)
     elif mode==15 and role in ('qcsidxo','qcsidread','qdsnap','qdpath','qwrap','qcsig','qresetfit','qinputpark'):
      import check_decoder
      check_decoder.authorize(role,prev,info,extra)
     elif mode==15 and role=='qgeometry':
      import check_inert
      check_inert.geometry(role,prev,info,extra)
     elif mode==15 and role=='qwriter':
      import check_writer
      check_writer.authorize(role,prev,info,extra)
     elif mode==15 and role in ('island','vfe'):
      import check_island
      check_island.allow(role,prev,info,extra)
     elif mode==14 and role=='qmread':
      import check_mread
      assert duration==110
      check_mread.authorize(role,prev,info,extra)
     elif mode==14 and role=='qmeter':
      import check_meter
      assert duration==110
      check_meter.authorize(role,prev,info,extra)
     elif mode==14 and role=='qsealed':
      import check_sealed
      assert duration==110
      check_sealed.authorize(role,prev,info,extra)
     elif mode==14 and role=='qdry':
      import check_dry
      assert duration==110
      check_dry.authorize(role,prev,info,extra)
     elif mode==14 and role=='qbacking':
      import check_backing
      check_backing.authorize(role,prev,info,extra)
     elif mode==14 and role=='qring':
      import check_ring
      check_ring.authorize(role,prev,info,extra)
     elif mode==14 and role=='qbound':
      import check_context
      check_context.routes(role,prev,info,extra)
     elif mode==14 and role=='qdomainfit':
      import check_context
      check_context.authorize(role,prev,info,extra)
     elif mode==14 and role=='qauxbank':
      import check_inert
      check_inert.local_attribute(role,prev,info,extra)
     elif mode==14 and role=='qreserve':
      import check_inert
      check_inert.reserve(role,prev,info,extra)
     elif mode==14 and role=='qpark':
      import check_inert
      check_inert.park(role,prev,info,extra)
     elif mode==14 and role=='qirq':
      import check_inert
      check_inert.interrupt(role,prev,info,extra)
     elif mode==14 and role=='qslots':
      import check_mapping
      check_mapping.quiet_slots(role,prev,info,extra)
     elif mode==14 and role=='qtranslate':
      import check_mapping
      check_mapping.translate(role,prev,info,extra)
     elif mode==14 and role=='activate':
      import check_mapping
      check_mapping.active_request(role,prev,info,extra)
     elif mode==14 and role=='bank':
      import check_bank
      check_bank.authorize(role,prev,info,extra)
     elif mode==14 and role=='mapping':
      import check_mapping
      assert pin=='83bb7787d9ff2e354b576f7e392a31c5fb821d94792f00d5b1df2164eeb985cc'
      check_mapping.authorize(role,prev,info,extra)
     elif mode==13 and role=='chunks':
      import check_chunk_error
      check_chunk_error.authorize(role,prev,info,extra)
     elif mode==13:
      import check_memory
      check_memory.authorize(role,prev,info,extra)
     elif mode==12 and role=='observe':
      import observe_guard
      observe_guard.authorize(role,prev,info,extra)
     elif mode==12:
      import front_guard
      front_guard.require_front(role,prev,info,extra)
     elif mode==9 and role=='drain':
      import drain_guard
      drain_guard.authorize(role,prev,info,extra)
     elif mode==9:
      import standby_guard
      standby_guard.inputs(role,prev,info,extra)
     else:
      import check_clocks
      assert mode==8 and prev=='gaterepeat' and role=='idprobe' and b'[k70-imx-ids]' in extra
      assert ok('clocks-gaterepeat') and load(B/'gaterepeat-clock.json')==check_clocks.check('gaterepeat') and load(B/'gaterepeat-clock.json')['clock_only']
  assert old['image_sha256']==roles[prev][0] and old['log_sha256']==sha(output(tag(prev),'xnu-dmesg.log'))
  ref=load(output(tag(prev),'after.json'))
 t.verify_against_baseline(ref,load(t.BASELINE_PATH))
 print('checked',role,mode,pin,'bytes of args',len(expect),'RAM only',flush=True)
 return spec,ref
def compare(role):
 ref=output(tag(role),'after.json')
 def check(sh):
  latest=ap.Metadata(sh).scan()
  old=load(B/'overlay-phone.json')
  comp={k:latest[k]==old[k] for k in old if k!='stamp'}
  once(B/(role+'-unchanged.json'),dict(matches=all(comp.values()),comparison=comp,after=latest))
  print('offline Data metadata comparison',comp,flush=True)
  require(all(comp.values()),'metadata change')
 return rebound.bound(check,ref)
def test(role):
 assert role.startswith('q'), 'only verified quiet builds for unattended camera work'
 assert role not in ('qrxarm','qinput','qjoint','qcadence','qtiltlong','qpaired','qtiming','qring','qarmed','qfixed','qfields'), 'superseded camera build'
 spec,ref=proof(role)
 tg=tag(role)
 require(not list(REPORT.glob('full-'+tg+'-*')) and not (B/('attempt-'+tg+'.json')).exists(),'tag already used')
 require(p.attached('adb') and p.physical(p.attached('adb'))==load(B/'port.json')['digest'],'bound Android not on approved port')
 if role=='qspan':
  import scene_span
  scene_span.before(role)
 if role=='qduo':
  import scene_duo
  scene_duo.before(role)
 if role=='qvblank':
  import scene_vblank
  scene_vblank.before(role)
 if role=='qphase':
  import scene_phase
  scene_phase.before(role)
 if role=='qmargin':
  import scene_margin
  scene_margin.before(role)
 if role=='qstaged':
  import scene_staged
  scene_staged.before(role)
 if role in ('qburst','qburstb'):
  import scene_burst
  scene_burst.before(role)
 if role in ('qfront','qfront2'):
  import scene_front
  scene_front.before(role)
 if role in ('qmacro','qmacro2','qmacro3','qmacro4'):
  import scene_macro
  scene_macro.before(role)
 if role in ('qmain','qmain2','qmain3','qmain4','qmain5','qmain6'):
  import scene_main
  scene_main.before(role)
 if role=='qstrobe':
  import scene_strobe
  scene_strobe.before(role)
 if role=='qstaged2':
  import scene_staged2
  scene_staged2.before(role)
 if role=='qspan2':
  import scene_span2
  scene_span2.before(role)
 if role=='qack':
  import scene_ack
  scene_ack.before(role)
 if role=='qshot':
  import scene_shot
  scene_shot.before(role)
 if role=='qhdr2':
  import scene_repeat
  scene_repeat.before(role)
 if role=='qhdr':
  import scene_window
  scene_window.before(role)
 if role=='qoptics':
  import paper_window
  paper_window.before(role)
 before=p.boot(tg,role,spec,ref)
 observer=follow_safe
 if role=='qppoll':
  import follow_ppoll
  observer=follow_ppoll
 if role=='qpanel':
  import follow_panel
  observer=follow_panel
 if role=='qscan':
  import follow_scan
  observer=follow_scan
 if role=='qloc':
  import follow_qloc
  observer=follow_qloc
 if role in ('qlivecam','qlivecam2','qlivecam3','qlivecam4','qlivecam5'):
  import importlib
  observer=importlib.import_module('follow_'+role)
 if role=='qvendor':
  import follow_qvendor
  observer=follow_qvendor
 if role=='qd6':
  import follow_qd6
  observer=follow_qd6
 if role=='qlock':
  import follow_qlock
  observer=follow_qlock
 if role=='qsensor2':
  import follow_qsensor2
  observer=follow_qsensor2
 if role=='qvsync60':
  import follow_qvsync60
  observer=follow_qvsync60
 if role=='qcursor':
  import follow_cursor
  observer=follow_cursor
 if role=='qsinks':
  import follow_sinks
  observer=follow_sinks
 if role=='qaxes':
  import follow_axes
  observer=follow_axes
 if role=='qcurrent':
  import follow_current
  observer=follow_current
 if role=='qmatch':
  import follow_match
  observer=follow_match
 if role=='qfast':
  import follow_fast
  observer=follow_fast
 if role=='qpull':
  import follow_pull
  observer=follow_pull
 if role=='qnonwake':
  import follow_nonwake
  observer=follow_nonwake
 if role=='qminimum':
  import follow_minimum
  observer=follow_minimum
 if role=='qready':
  import follow_ready
  observer=follow_ready
 if role=='qcap':
  import follow_cap
  observer=follow_cap
 if role=='qfeature':
  import follow_feature
  observer=follow_feature
 if role=='qbudget':
  import follow_reserve
  observer=follow_reserve
 if role=='qhdr2':
  import follow_hdr2
  observer=follow_hdr2
 if role=='qhdr':
  import follow_hdr
  observer=follow_hdr
 if role=='qoptics':
  import follow_optics
  observer=follow_optics
 if role=='qctl2':
  import follow_ctl2
  observer=follow_ctl2
 if role=='qspan':
  import follow_span
  observer=follow_span
 if role=='qduo':
  import follow_duo
  observer=follow_duo
 if role=='qvblank':
  import follow_vblank
  observer=follow_vblank
 if role=='qphase':
  import follow_phase
  observer=follow_phase
 if role=='qmargin':
  import follow_margin
  observer=follow_margin
 if role=='qstaged':
  import follow_staged
  observer=follow_staged
 if role in ('qburst','qburstb'):
  import follow_burst
  observer=follow_burst
 if role in ('qfront','qfront2'):
  import follow_front
  observer=follow_front
 if role in ('qmacro','qmacro2','qmacro3','qmacro4'):
  import follow_macro
  observer=follow_macro
 if role in ('qmain','qmain2','qmain3','qmain4','qmain5','qmain6'):
  import follow_main
  observer=follow_main
 if role=='qstrobe':
  import follow_strobe
  observer=follow_strobe
 if role=='qstaged2':
  import follow_staged2
  observer=follow_staged2
 if role=='qspan2':
  import follow_span2
  observer=follow_span2
 if role=='qack':
  import follow_ack
  observer=follow_ack
 if role=='qshot':
  import follow_shot
  observer=follow_shot
 if role=='qedge':
  import follow_edge
  observer=follow_edge
 if role=='qwmctl':
  import follow_wmctl
  observer=follow_wmctl
 if role=='qcache':
  import follow_cache
  observer=follow_cache
 if role=='qdefer':
  import follow_defer
  observer=follow_defer
 if role=='qpathctl':
  import follow_pathctl
  observer=follow_pathctl
 if role=='qrxref':
  import follow_rxref
  observer=follow_rxref
 if role=='qrxboard':
  import follow_rxboard
  observer=follow_rxboard
 if role=='qrxlease':
  import follow_rxlease
  observer=follow_rxlease
 if role=='qrxhold':
  import follow_rxhold
  observer=follow_rxhold
 if role=='qrxredo':
  import follow_rxredo
  observer=follow_rxredo
 if role=='qrxhfi':
  import follow_rxhfi
  observer=follow_rxhfi
 if role=='qrxagain':
  import follow_rxagain
  observer=follow_rxagain
 if role=='qrxprime':
  import follow_rxprime
  observer=follow_rxprime
 if role=='qrxpacket':
  import follow_rxpacket
  observer=follow_rxpacket
 if role=='qrxsource':
  import follow_rxsource
  observer=follow_rxsource
 if role=='qrxlive':
  import follow_rxlive
  observer=follow_rxlive
 if role=='qrxecho':
  import follow_rxecho
  observer=follow_rxecho
 if role=='qrxjoin':
  import follow_rxjoin
  observer=follow_rxjoin
 if role=='qtwins':
  import follow_twins
  observer=follow_twins
 if role=='qpaired':
  import follow_pair
  observer=follow_pair
 raw=observer.follow_boot(tg,role,duration=roles[role][-1],accepted=load(output(tg,'boot.json'))['accepted_at'])
 return p.finish(tg,before,role,raw,spec['kernel_args'])
if __name__=='__main__':
 op,role=sys.argv[1:]
 assert role!="ramref"
 assert __debug__ and role in roles
 if op=='verify':proof(role)
 elif op=='run':
  code=t.locked_main(lambda:test(role))
  if code:sys.exit(code)
  try:sys.exit(compare(role))
  except t.RouteError as exc:
   if str(exc)!='USB_QUERY_FAILED' or (B/(role+'-unchanged.json')).exists():raise
   # Re-run the entire read-only comparison with a fresh binding to
   # the recorded Android boot. No command to change boot state.
   once(B/(role+'-query-failure.json'),dict(stamp=t.now(),error=str(exc),phase='metadata',after=sha(output(tag(role),'after.json'))))
   print('USB query failure in post-check, retaining failure and rechecking same boot',flush=True)
   sys.exit(compare(role))
 elif op=='check':sys.exit(compare(role))
 else:raise ValueError('mode')
