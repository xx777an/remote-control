"""Control the VirtualDrivers (MTT) virtual display on Windows.

Unlike the Parsec VDD (IOCTL add/remove), VDD exposes one root device node whose
monitor list comes from C:\\VirtualDisplayDriver\\vdd_settings.xml; the display is
then switched on/off and resized with ChangeDisplaySettingsExW.

    python vdd2.py status
    python vdd2.py mode 1920x1080@60
    python vdd2.py mode 1920x1080@144 --pos 1920,0
    python vdd2.py off
    python vdd2.py settings 1920x1080@60,1920x1080@144,2560x1440@60
"""
import argparse
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import subprocess
import sys

BAD = chr(92)
DEVICE_STRING = 'Virtual Display Driver'
SETTINGS = Path(r'C:\VirtualDisplayDriver\vdd_settings.xml')
DEVICE_INSTANCE = r'ROOT\DISPLAY\0003'

user32 = c.WinDLL('user32', use_last_error=True)

DM_POSITION = 0x00000020
DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
CDS_UPDATEREGISTRY = 0x00000001
DISP_CHANGE_SUCCESSFUL = 0
ENUM_CURRENT_SETTINGS = -1


class DEVMODE(c.Structure):
    _fields_ = [('dmDeviceName', w.WCHAR * 32), ('dmSpecVersion', w.WORD),
                ('dmDriverVersion', w.WORD), ('dmSize', w.WORD), ('dmDriverExtra', w.WORD),
                ('dmFields', w.DWORD), ('dmPositionX', c.c_long), ('dmPositionY', c.c_long),
                ('dmDisplayOrientation', w.DWORD), ('dmDisplayFixedOutput', w.DWORD),
                ('dmColor', c.c_short), ('dmDuplex', c.c_short), ('dmYResolution', c.c_short),
                ('dmTTOption', c.c_short), ('dmCollate', c.c_short), ('dmFormName', w.WCHAR * 32),
                ('dmLogPixels', w.WORD), ('dmBitsPerPel', w.DWORD), ('dmPelsWidth', w.DWORD),
                ('dmPelsHeight', w.DWORD), ('dmDisplayFlags', w.DWORD),
                ('dmDisplayFrequency', w.DWORD), ('dmICMMethod', w.DWORD),
                ('dmICMIntent', w.DWORD), ('dmMediaType', w.DWORD), ('dmDitherType', w.DWORD),
                ('dmReserved1', w.DWORD), ('dmReserved2', w.DWORD),
                ('dmPanningWidth', w.DWORD), ('dmPanningHeight', w.DWORD)]


class DISPLAY_DEVICE(c.Structure):
    _fields_ = [('cb', w.DWORD), ('DeviceName', w.WCHAR * 32), ('DeviceString', w.WCHAR * 128),
                ('StateFlags', w.DWORD), ('DeviceID', w.WCHAR * 128),
                ('DeviceKey', w.WCHAR * 128)]


def find_display():
    """Return (device_name, active) for the VDD display, or (None, False)."""
    index = 0
    while True:
        device = DISPLAY_DEVICE()
        device.cb = c.sizeof(DISPLAY_DEVICE)
        if not user32.EnumDisplayDevicesW(None, index, c.byref(device), 0):
            return None, False
        if device.DeviceString.strip() == DEVICE_STRING:
            active = bool(device.StateFlags & 0x1)
            return device.DeviceName, active
        index += 1


def modes(name):
    found = set()
    position = 0
    while True:
        dm = DEVMODE()
        dm.dmSize = c.sizeof(DEVMODE)
        if not user32.EnumDisplaySettingsW(name, position, c.byref(dm)):
            break
        found.add((dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency))
        position += 1
    return sorted(found, key=lambda item: (-item[0], -item[2]))


def current(name):
    dm = DEVMODE()
    dm.dmSize = c.sizeof(DEVMODE)
    if not user32.EnumDisplaySettingsW(name, ENUM_CURRENT_SETTINGS, c.byref(dm)):
        return None
    return (dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency,
            dm.dmPositionX, dm.dmPositionY)


def set_mode(name, width, height, hz, x=1920, y=0):
    dm = DEVMODE()
    dm.dmSize = c.sizeof(DEVMODE)
    user32.EnumDisplaySettingsW(name, ENUM_CURRENT_SETTINGS, c.byref(dm))
    dm.dmPelsWidth = width
    dm.dmPelsHeight = height
    dm.dmDisplayFrequency = hz
    dm.dmPositionX = x
    dm.dmPositionY = y
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY | DM_POSITION
    result = user32.ChangeDisplaySettingsExW(name, c.byref(dm), None,
                                             CDS_UPDATEREGISTRY, None)
    return result


def turn_off(name):
    dm = DEVMODE()
    dm.dmSize = c.sizeof(DEVMODE)
    dm.dmPelsWidth = 0
    dm.dmPelsHeight = 0
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT
    return user32.ChangeDisplaySettingsExW(name, c.byref(dm), None,
                                           CDS_UPDATEREGISTRY, None)


def parse_mode(text):
    body, _, hz = text.partition('@')
    width, _, height = body.partition('x')
    return int(width), int(height), int(hz or 60)


def write_settings(entries):
    lines = ["<?xml version='1.0' encoding='utf-8'?>", '<vdd_settings>', '    <monitors>',
             '        <count>1</count>', '    </monitors>', '    <gpu>',
             '        <friendlyname>default</friendlyname>', '    </gpu>', '    <global>']
    rates = sorted({hz for _, _, hz in entries})
    lines += ['        <g_refresh_rate>%d</g_refresh_rate>' % hz for hz in rates]
    lines += ['    </global>', '    <resolutions>']
    for width, height, hz in entries:
        lines += ['        <resolution>', '            <width>%d</width>' % width,
                  '            <height>%d</height>' % height,
                  '            <refresh_rate>%d</refresh_rate>' % hz, '        </resolution>']
    lines += ['    </resolutions>', '</vdd_settings>', '']
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(chr(10).join(lines), encoding='utf-8')
    return SETTINGS


def _pnp(action, instance=None):
    """Enable/disable a device. pnputil returns 1167 for root-enumerated display
    devices after a reboot, so fall back to the cmdlet."""
    instance = instance or DEVICE_INSTANCE
    code = subprocess.run(['pnputil', '/%s-device' % action, instance],
                          capture_output=True, text=True, errors='replace').returncode
    if code == 0:
        return 0
    cmdlet = 'Enable' if action == 'enable' else 'Disable'
    alt = subprocess.run(['powershell', '-NoProfile', '-Command',
                          "%s-PnpDevice -InstanceId '%s' -Confirm:$false" % (cmdlet, instance)],
                         capture_output=True, text=True, errors='replace').returncode
    print('pnputil rc=%d, %s-PnpDevice rc=%d' % (code, cmdlet, alt))
    return alt


def restart_device(instance=None):
    instance = instance or DEVICE_INSTANCE
    result = subprocess.run(['pnputil', '/restart-device', instance],
                            capture_output=True, text=True, errors='replace')
    return result.returncode


def main(argv):
    parser = argparse.ArgumentParser(description='VDD (MTT) virtual display control')
    sub = parser.add_subparsers(dest='command')
    sub.add_parser('status')
    mode_cmd = sub.add_parser('mode')
    mode_cmd.add_argument('mode')
    mode_cmd.add_argument('--pos', default='1920,0')
    sub.add_parser('off')
    sub.add_parser('on')
    settings_cmd = sub.add_parser('settings')
    settings_cmd.add_argument('modes')
    args = parser.parse_args(argv)

    if args.command == 'settings':
        entries = [parse_mode(item) for item in args.modes.split(',')]
        path = write_settings(entries)
        code = restart_device()
        print('settings written to %s, restart rc=%d' % (path, code))
        return 0

    if args.command in ('off', 'on'):
        code = _pnp('enable' if args.command == 'on' else 'disable')
        print('%s-device rc=%d' % (args.command, code))
        return 0 if code == 0 else 1

    name, active = find_display()
    if not name:
        print('VDD display not found (device installed?)')
        return 2

    if args.command == 'status' or not args.command:
        print('display=%s active=%s' % (name, active))
        now = current(name)
        print('current=%s' % (now,))
        print('modes=%s' % (modes(name),))
        return 0

    if args.command == 'mode':
        width, height, hz = parse_mode(args.mode)
        x, _, y = args.pos.partition(',')
        result = set_mode(name, width, height, hz, int(x), int(y or 0))
        print('set_mode %dx%d@%d rc=%d' % (width, height, hz, result))
        return 0 if result == DISP_CHANGE_SUCCESSFUL else 1

    if args.command == 'off':
        code = _pnp('disable')
        print('disable-device rc=%d' % code)
        return 0 if code == 0 else 1

    if args.command == 'on':
        code = _pnp('enable')
        print('enable-device rc=%d' % code)
        return 0 if code == 0 else 1

    parser.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
