"""Build a closed table of verified sensor resources. No access to original device partitions."""
import base64,hashlib,json,re,sys
from pathlib import Path
def generate(output,source,receipt,config=None,snapshot=None):
    table=json.loads(source.read_bytes())
    if table['state']!='OK':raise ValueError('incomplete snapshot')
    rows={p:(int(n),h) for p,n,h in re.findall(r'(?m)^(/[^ ]+) (\d+) ([0-9a-f]{64})$',receipt.read_text())}
    allowed={'/sys/devices/soc0/'+k for k in 'hw_platform platform_subtype platform_subtype_id platform_version soc_id revision'.split()}|{'/odm/etc/sensors/config/sm8550_'+k+'.json' for k in 'default_sensors irq lsm6dsv_0 power_0 qmc6308_0 tcs3720_fb'.split()}
    if set(table['assets'])!=set(rows) or set(rows)!=allowed:raise ValueError('not the reviewed resource set')
    lines=['#pragma once','#include "K70SscFiles.h"','namespace K70Resources {']
    entries=[]
    for i,path in enumerate(sorted(allowed)):
        b=base64.b64decode(table['assets'][path],validate=True)
        if (len(b),hashlib.sha256(b).hexdigest())!=rows[path]:raise ValueError(path)
        if path.startswith('/odm/') and b!=(source.parent/'ref/stock'/Path(path).name).read_bytes():raise ValueError(path)
        lines.append(f'static const uint8_t data{i}[]={{')
        for start in range(0,len(b),48):lines.append(','.join(str(x) for x in b[start:start+48])+',')
        lines.append('};')
        entries.append(f'{{"{path}",data{i},sizeof data{i}}},')
    if config:
        data=config.read_bytes()
        if hashlib.sha256(data).hexdigest()!='37f4e1b9da8991c368fdcf318005af6d696539d47bff81f7f8c9513d356fd75d':
            raise ValueError('vendor config changed')
        lines.extend(['static const uint8_t config[]={',','.join(str(x) for x in data),'};'])
        entries.append('{"/vendor/etc/sensors/sns_reg_config",config,sizeof config},')
    if snapshot:
        record=json.loads(snapshot.read_bytes())
        if not config or record.get('state')!='OK':raise ValueError('registry provenance')
        items=record['files']
        prefix='/mnt/vendor/persist/sensors/registry/registry/'
        if not 1<=len(items)<=220 or prefix+'sns_reg_config' not in items:raise ValueError('registry list')
        for i,key in enumerate(sorted(items)):
            name=key.removeprefix(prefix)
            pat=r'(?:sns_reg_config|(?:default_sensors|lsm6dsv_0|tcs3720_fb|qmc630x_0|power_0|irq|platform|sns_registry|sns_power|sns_irq)(?:[._][a-zA-Z0-9_-]+)*)'
            if not key.startswith(prefix) or not re.fullmatch(pat,name) or len(key)>198 or any(word in name.lower() for word in
               ('..','key','identity','token','finger','secret','serial','account','biometric')):raise ValueError('not an approved sensor record')
            obj=items[key]
            data=base64.b64decode(obj['data'],validate=True)
            if not 0<len(data)<=16384 or len(data)!=obj['size'] or obj['sha']!=hashlib.sha256(data).hexdigest():
                raise ValueError('registry hash mismatch')
            lines.append(f'static const uint8_t item{i}[]={{')
            for at in range(0,len(data),48):lines.append(','.join(str(x) for x in data[at:at+48])+',')
            lines.append('};')
            entries.append(f'{{"{key}",item{i},sizeof item{i}}},')
    lines+=['static const K70Files::Blob all[]={']+entries+['};','}']
    output.write_text('\n'.join(lines)+'\n')
    print(len(entries),'verified SSC inputs',hashlib.sha256(output.read_bytes()).hexdigest())
if __name__=='__main__':generate(*map(Path,sys.argv[1:]))
