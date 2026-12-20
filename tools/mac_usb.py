"""Single-interface USB ADB client. No resident server, discovery or network listener."""
from contextlib import contextmanager
from pathlib import Path
import shlex
import sys

from wireless import RouteError
from validate import ROOT

DEPS = ROOT / "tools/env/usb-deps"


def open_device(phone):
    if str(DEPS) not in sys.path:
        sys.path.insert(0, str(DEPS))
    from adb_shell.adb_device import AdbDevice
    from adb_shell.auth.sign_cryptography import CryptographySigner
    from adb_shell.transport.usb_transport import UsbTransport
    import usb1

    class Handset(UsbTransport):
        def connect(self, transport_timeout_s=None):
            # Claim only ADB. Do not detach kernel drivers, reset or reconfigure USB.
            setting = self._setting
            eps = {bool(ep.getAddress() & usb1.ENDPOINT_DIR_MASK): ep.getAddress()
                   for ep in setting.iterEndpoints() if (ep.getAttributes() & 3) == 2}
            if set(eps) != {True, False}:
                raise RouteError('USB_ENDPOINT_MISMATCH')
            self._read_endpoint, self._write_endpoint = eps[True], eps[False]
            self._interface_number = setting.getNumber()
            handle = self._device.open()
            try:
                handle.claimInterface(self._interface_number)
            except BaseException:
                handle.close()
                raise
            self._transport = handle
    link = Handset.find_adb(serial=phone.serial, default_transport_timeout_s=6)
    if link.serial_number != phone.serial or link._device.getVendorID() not in (0x2717,0x18d1):
        raise RouteError('USB_CHANGED')
    signer = CryptographySigner(str(Path.home() / '.android/adbkey'))
    return AdbDevice(link, default_transport_timeout_s=8, banner=b'K70-lab'), signer


@contextmanager
def direct(phone):
    if phone.mode != 'adb':
        raise RouteError('USB_NO_ADB_INTERFACE')
    device = None
    pending = False
    connected = False
    def prompt(_):
        nonlocal pending
        pending = True
        print('USB_AUTH_PENDING', file=sys.stderr, flush=True)
    try:
        device, signer = open_device(phone)
        if not device.connect(rsa_keys=[signer], transport_timeout_s=8, auth_timeout_s=90,
                              read_timeout_s=92, auth_callback=prompt):
            raise RouteError('USB_UNAUTHORIZED')
        pending = False
        connected = True

        def adb(args, timeout=14):
            if args[:2] != ['-s',phone.serial] or len(args) < 3:
                raise RouteError('USB_CHANGED')
            if args[2:] == ['get-state']:
                return 0, b'device\n', b''
            if args[2] not in ('shell','exec-out') or len(args) < 4:
                raise RouteError('USB_COMMAND_UNSUPPORTED')
            cmd = args[3] if len(args) == 4 else shlex.join(args[3:])
            # exec uses a raw pipe, including for the optional binary device tree.
            data = device._service(b'exec', cmd.encode(), transport_timeout_s=timeout,
                                   read_timeout_s=timeout, timeout_s=timeout, decode=False)
            return 0, data, b''
        yield adb,phone.serial
    except RouteError:
        raise
    except Exception as exc:
        if connected and not type(exc).__module__.startswith(('usb1','adb_shell')):
            raise
        print('USB client:',type(exc).__name__,file=sys.stderr)
        raise RouteError('USB_UNAUTHORIZED' if pending else 'USB_DIRECT_ERROR') from exc
    finally:
        if device is not None:
            device.close()
