"""Read or change Windows per-monitor display scaling (Settings > Display > Scale).

Uses the native DisplayConfig packets Windows itself uses (undocumented types
-3 GET_DPI_SCALE / -4 SET_DPI_SCALE) so the change applies immediately without
opening Settings. Scaling is a property of the display source path.

CLI:
    python display_scale.py get \\\\.\\DISPLAY1
    python display_scale.py set \\\\.\\DISPLAY1 150
"""
import ctypes
import json
import sys
from ctypes import wintypes

# Values shown by Windows Settings, in order. DisplayConfig reports scaling as
# an index relative to the monitor's recommended value.
DPI_VALS = (100, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500)
GET_DPI_SCALE = -3
SET_DPI_SCALE = -4
GET_SOURCE_NAME = 1


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int32), ("size", wintypes.UINT),
                ("adapterId", LUID), ("id", wintypes.UINT)]


class DPI_SCALE_GET(ctypes.Structure):
    _fields_ = [("header", DEVICE_INFO_HEADER),
                ("minScaleRel", ctypes.c_int32),
                ("curScaleRel", ctypes.c_int32),
                ("maxScaleRel", ctypes.c_int32)]


class DPI_SCALE_SET(ctypes.Structure):
    _fields_ = [("header", DEVICE_INFO_HEADER), ("scaleRel", ctypes.c_int32)]


class SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", DEVICE_INFO_HEADER),
                ("viewGdiDeviceName", wintypes.WCHAR * 32)]


class PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", wintypes.UINT),
                ("modeInfoIdx", wintypes.UINT), ("statusFlags", wintypes.UINT)]


class PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", wintypes.UINT),
                ("modeInfoIdx", wintypes.UINT), ("outputTechnology", wintypes.UINT),
                ("rotation", wintypes.UINT), ("scaling", wintypes.UINT),
                ("refreshRateNumerator", wintypes.UINT),
                ("refreshRateDenominator", wintypes.UINT),
                ("scanlineOrdering", wintypes.UINT),
                ("targetAvailable", wintypes.BOOL),
                ("statusFlags", wintypes.UINT)]


class PATH_INFO(ctypes.Structure):
    _fields_ = [("sourceInfo", PATH_SOURCE_INFO),
                ("targetInfo", PATH_TARGET_INFO), ("flags", wintypes.UINT)]


assert ctypes.sizeof(DEVICE_INFO_HEADER) == 20
assert ctypes.sizeof(DPI_SCALE_GET) == 32
assert ctypes.sizeof(DPI_SCALE_SET) == 24
assert ctypes.sizeof(PATH_INFO) == 72

_user32 = ctypes.WinDLL("user32")


def _active_paths():
    """Active display paths as [(adapterId, sourceId, deviceName)]."""
    npaths = wintypes.UINT(0)
    nmodes = wintypes.UINT(0)
    flags = 1  # QDC_ONLY_ACTIVE_PATHS
    err = _user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(npaths), ctypes.byref(nmodes))
    if err != 0:
        raise OSError("GetDisplayConfigBufferSizes: %d" % err)
    for _ in range(4):
        paths = (PATH_INFO * max(1, npaths.value))()
        modes = (ctypes.c_byte * (72 * max(1, nmodes.value)))()
        np = wintypes.UINT(npaths.value)
        nm = wintypes.UINT(nmodes.value)
        err = _user32.QueryDisplayConfig(flags, ctypes.byref(np), paths,
                                         ctypes.byref(nm), modes, None)
        if err == 122:  # ERROR_INSUFFICIENT_BUFFER: topology changed, retry
            npaths.value = np.value
            nmodes.value = nm.value
            continue
        if err != 0:
            raise OSError("QueryDisplayConfig: %d" % err)
        out = []
        for i in range(np.value):
            s = paths[i].sourceInfo
            name = SOURCE_DEVICE_NAME()
            name.header.type = GET_SOURCE_NAME
            name.header.size = ctypes.sizeof(SOURCE_DEVICE_NAME)
            name.header.adapterId = s.adapterId
            name.header.id = s.id
            dev = None
            if _user32.DisplayConfigGetDeviceInfo(ctypes.byref(name.header)) == 0:
                dev = name.viewGdiDeviceName
            out.append((s.adapterId, s.id, dev))
        return out
    raise OSError("QueryDisplayConfig: buffer kept changing")


def _find_source(device):
    want = (device or "").lower().rstrip("\\")
    paths = _active_paths()
    for adapter, sid, name in paths:
        if name and name.lower().rstrip("\\") == want:
            return adapter, sid
    # Allow short forms such as DISPLAY1
    short = want.split("\\")[-1]
    for adapter, sid, name in paths:
        if name and name.lower().split("\\")[-1] == short:
            return adapter, sid
    raise LookupError("no active display source for %r (active: %r)" % (device, [p[2] for p in paths]))


def get_scale(device):
    adapter, sid = _find_source(device)
    req = DPI_SCALE_GET()
    req.header.type = GET_DPI_SCALE
    req.header.size = ctypes.sizeof(DPI_SCALE_GET)
    req.header.adapterId = adapter
    req.header.id = sid
    err = _user32.DisplayConfigGetDeviceInfo(ctypes.byref(req.header))
    if err != 0:
        raise OSError("DisplayConfigGetDeviceInfo(GET_DPI_SCALE): %d" % err)
    min_rel = int(req.minScaleRel)
    cur_rel = max(min_rel, min(int(req.curScaleRel), int(req.maxScaleRel)))
    rec_idx = abs(min_rel)
    cur_idx = rec_idx + cur_rel
    max_idx = rec_idx + int(req.maxScaleRel)
    def pct(idx):
        return DPI_VALS[idx] if 0 <= idx < len(DPI_VALS) else 100 + 25 * idx
    return {
        "device": device,
        "current": pct(cur_idx),
        "recommended": pct(rec_idx),
        "min": DPI_VALS[0],
        "max": pct(max_idx),
        "options": [v for v in DPI_VALS if DPI_VALS[0] <= v <= pct(max_idx)],
        "minScaleRel": min_rel,
        "curScaleRel": cur_rel,
        "maxScaleRel": int(req.maxScaleRel),
    }


def set_scale(device, pct):
    pct = int(pct)
    info = get_scale(device)
    if pct == info["current"]:
        return {"ok": True, "unchanged": True, **info}
    if pct not in DPI_VALS:
        return {"ok": False, "error": "unsupported scale %d" % pct, **info}
    idx = DPI_VALS.index(pct)
    rec_idx = DPI_VALS.index(info["recommended"]) if info["recommended"] in DPI_VALS else abs(info["minScaleRel"])
    rel = idx - rec_idx
    if rel < info["minScaleRel"] or rel > info["maxScaleRel"]:
        return {"ok": False, "error": "scale %d outside monitor range" % pct, **info}
    adapter, sid = _find_source(device)
    req = DPI_SCALE_SET()
    req.header.type = SET_DPI_SCALE
    req.header.size = ctypes.sizeof(DPI_SCALE_SET)
    req.header.adapterId = adapter
    req.header.id = sid
    req.scaleRel = rel
    err = _user32.DisplayConfigSetDeviceInfo(ctypes.byref(req.header))
    if err != 0:
        return {"ok": False, "error": "DisplayConfigSetDeviceInfo(SET_DPI_SCALE): %d" % err, **info}
    return {"ok": True, "applied": pct, **info}


if __name__ == "__main__":
    try:
        if len(sys.argv) >= 3 and sys.argv[1] == "get":
            print(json.dumps(get_scale(sys.argv[2]), ensure_ascii=False))
        elif len(sys.argv) >= 4 and sys.argv[1] == "set":
            print(json.dumps(set_scale(sys.argv[2], int(sys.argv[3])), ensure_ascii=False))
        else:
            print(__doc__)
            sys.exit(2)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": repr(exc)}, ensure_ascii=False))
        sys.exit(1)
