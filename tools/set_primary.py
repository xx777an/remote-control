"""Make a display the primary monitor (used to turn the VDD into the working desktop).

    python tools/set_primary.py "\\\\.\\DISPLAY135"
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
CDS_UPDATEREGISTRY = 0x00000001
CDS_SET_PRIMARY = 0x00000010
CDS_NORESET = 0x10000000


class POINTL(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * CCHDEVICENAME),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPosition", POINTL),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT),
        ("dmDuplex", wintypes.SHORT),
        ("dmYResolution", wintypes.SHORT),
        ("dmTTOption", wintypes.SHORT),
        ("dmCollate", wintypes.SHORT),
        ("dmFormName", wintypes.WCHAR * CCHFORMNAME),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


def main():
    if len(sys.argv) < 2:
        print('usage: set_primary.py <device>')
        return 2
    dev = sys.argv[1]
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    r = user32.EnumDisplaySettingsW(dev, -1, ctypes.byref(dm))  # ENUM_CURRENT_SETTINGS
    print('EnumDisplaySettings', r)
    if not r:
        return 3
    dm.dmFields = 0            # keep the current mode, only move the primary flag
    rc = user32.ChangeDisplaySettingsExW(dev, ctypes.byref(dm), None,
                                         CDS_SET_PRIMARY | CDS_UPDATEREGISTRY | CDS_NORESET, None)
    print('ChangeDisplaySettingsEx(set primary) ->', rc)
    rc2 = user32.ChangeDisplaySettingsExW(None, None, None, 0, None)
    print('apply ->', rc2)
    print('primary now:', user32.GetSystemMetrics(0), 'x', user32.GetSystemMetrics(1),
          'virtual:', user32.GetSystemMetrics(78), 'x', user32.GetSystemMetrics(79))
    return 0 if rc == 0 else 4


if __name__ == '__main__':
    sys.exit(main())
