"""Make a display primary and put it at (0,0) — turns the VDD into the working desktop.

    python tools/set_primary2.py            # auto: pick the non-primary display
    python tools/set_primary2.py 1          # by enumeration index
"""
import ctypes
import sys
from ctypes import wintypes

user32 = ctypes.windll.user32
CCHDEVICENAME = 32
CCHFORMNAME = 32
DM_POSITION = 0x00000020
DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
CDS_UPDATEREGISTRY = 0x00000001
CDS_SET_PRIMARY = 0x00000010
ENUM_CURRENT_SETTINGS = -1
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x00000004
DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x00000001


class POINTL(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * CCHDEVICENAME),
        ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD), ("dmPosition", POINTL),
        ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT), ("dmDuplex", wintypes.SHORT), ("dmYResolution", wintypes.SHORT),
        ("dmTTOption", wintypes.SHORT), ("dmCollate", wintypes.SHORT),
        ("dmFormName", wintypes.WCHAR * CCHFORMNAME), ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


def devices():
    out = []
    i = 0
    while True:
        dd = DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            break
        if dd.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP:
            dm = DEVMODEW()
            dm.dmSize = ctypes.sizeof(DEVMODEW)
            ok = user32.EnumDisplaySettingsW(dd.DeviceName, ENUM_CURRENT_SETTINGS, ctypes.byref(dm))
            out.append((i, dd.DeviceName, dd.DeviceString, dd.StateFlags, ok, dm))
        i += 1
    return out


def main():
    devs = devices()
    for d in devs:
        print('%d %-20s %-30s primary=%s cur=%dx%d@%d pos=%d,%d' %
              (d[0], d[1], d[2], bool(d[3] & DISPLAY_DEVICE_PRIMARY_DEVICE),
               d[5].dmPelsWidth, d[5].dmPelsHeight, d[5].dmDisplayFrequency,
               d[5].dmPosition.x, d[5].dmPosition.y))
    want = None
    if len(sys.argv) > 1:
        want = next((d for d in devs if d[0] == int(sys.argv[1])), None)
    else:
        want = next((d for d in devs if not (d[3] & DISPLAY_DEVICE_PRIMARY_DEVICE) and d[4]), None)
    if not want:
        print('no candidate display')
        return 2
    name = want[1]
    dm = want[5]
    dm.dmFields = DM_POSITION | DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    dm.dmPosition.x = 0
    dm.dmPosition.y = 0
    rc = user32.ChangeDisplaySettingsExW(name, ctypes.byref(dm), None,
                                        CDS_SET_PRIMARY | CDS_UPDATEREGISTRY, None)
    print('set primary on %s -> %d' % (name, rc))
    print('primary now %dx%d  virtual %dx%d at %d,%d' % (
        user32.GetSystemMetrics(0), user32.GetSystemMetrics(1),
        user32.GetSystemMetrics(78), user32.GetSystemMetrics(79),
        user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)))
    return 0 if rc == 0 else 4


if __name__ == '__main__':
    sys.exit(main())
