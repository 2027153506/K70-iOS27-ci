"""Small read-only command entry point for interactive project diagnostics."""
import re
import sys
from bridge import locked_main, target
from transport import route


def allowed(args):
    if args in (['get-state'],['shell','uname','-r'],['shell','wm','size'],
                ['shell','df','-k','/data'],['shell','getconf','PAGESIZE']):
        return True
    return (len(args)==3 and args[:2]==['shell','getprop'] and
            bool(re.fullmatch(r'ro\.[A-Za-z0-9_.-]+',args[2])))


def main():
    args=sys.argv[1:]
    usb_only=args[:1]==["--usb-only"]
    if usb_only: args=args[1:]
    if not allowed(args):
        print('Usage: bin/k70-adb [--usb-only] get-state | shell getprop ro.<property> | shell uname -r | shell wm size | shell df -k /data | shell getconf PAGESIZE',file=sys.stderr)
        return 2
    def read(run,serial):
        rc,stdout,_=run(args)
        if rc: return {'state':'READ_INCOMPLETE'}
        return {'state':'READ_OK','value':stdout.replace(serial.encode(),b'[redacted]')}
    result=route(target(),read=read,allow_fastboot=False,usb_only=usb_only)
    print(result['route'],result['state'],result.get('wireless_failure',''),file=sys.stderr)
    if result['state']!='READ_OK': return 1
    sys.stdout.buffer.write(result['value'])
    return 0


if __name__=='__main__':
    sys.exit(locked_main(main))
