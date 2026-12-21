"""Detach or re-attach a display (used to leave the VDD as the only screen).

    python tools/display_toggle.py off "\\\\.\\DISPLAY94"
    python tools/display_toggle.py on  "\\\\.\\DISPLAY94" 1920 1080 60
"""
import ctypes
import sys
from ctypes import wintypes

user32 = ctypes.windll.user32
CDS_UPDATEREGISTRY = 0x00000001
DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
DM_POSITION = 0x00000020


class POINTL(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD), ("dmPosition", POINTL),
        ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT), ("dmDuplex", wintypes.SHORT), ("dmYResolution", wintypes.SHORT),
        ("dmTTOption", wintypes.SHORT), ("dmCollate", wintypes.SHORT),
        ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    mode, dev = sys.argv[1], sys.argv[2]
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    if mode == 'off':
        dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT
        dm.dmPelsWidth = 0
        dm.dmPelsHeight = 0
    else:
        w = int(sys.argv[3]) if len(sys.argv) > 3 else 1920
        h = int(sys.argv[4]) if len(sys.argv) > 4 else 1080
        hz = int(sys.argv[5]) if len(sys.argv) > 5 else 60
        dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY | DM_POSITION
        dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency = w, h, hz
        dm.dmPosition.x, dm.dmPosition.y = 0, 0
    rc = user32.ChangeDisplaySettingsExW(dev, ctypes.byref(dm), None, CDS_UPDATEREGISTRY, None)
    print('%s %s -> %d' % (mode, dev, rc))
    print('primary %dx%d virtual %dx%d' % (user32.GetSystemMetrics(0), user32.GetSystemMetrics(1),
                                           user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)))
    return 0 if rc == 0 else 4


if __name__ == '__main__':
    sys.exit(main())
