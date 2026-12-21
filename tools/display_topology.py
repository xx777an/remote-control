"""Enable/disable individual Windows displays with DisplayConfig (temporary session topology).

Used when a remote session must switch onto a virtual display and turn the source
physical display off, matching UU Remote's virtual-screen behavior. Original active
path configuration is kept in memory so it can be restored when the session ends or
the virtual screen is removed.
"""
import ctypes
from ctypes import wintypes

from display_scale import LUID, PATH_INFO, DEVICE_INFO_HEADER, GET_SOURCE_NAME, SOURCE_DEVICE_NAME

SDC_TOPOLOGY_EXTEND = 0x00000004
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x00000020
SDC_APPLY = 0x00000080
SDC_ALLOW_CHANGES = 0x00000100
QDC_ONLY_ACTIVE_PATHS = 0x2

_user32 = ctypes.WinDLL("user32")
_user32.QueryDisplayConfig.argtypes = [
    wintypes.UINT, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(PATH_INFO),
    ctypes.POINTER(wintypes.UINT), ctypes.c_void_p, ctypes.c_void_p]
_user32.QueryDisplayConfig.restype = wintypes.LONG
_user32.SetDisplayConfig.argtypes = [
    wintypes.UINT, ctypes.POINTER(PATH_INFO), wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
_user32.SetDisplayConfig.restype = wintypes.LONG
_user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.c_void_p]
_user32.DisplayConfigGetDeviceInfo.restype = wintypes.LONG


class _POINTL(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _SOURCE_MODE(ctypes.Structure):
    _fields_ = [("width", wintypes.UINT), ("height", wintypes.UINT),
                ("pixelFormat", wintypes.UINT), ("position", _POINTL)]


class _MODE_UNION(ctypes.Union):
    _fields_ = [("sourceMode", _SOURCE_MODE), ("raw", ctypes.c_byte * 48)]


class MODE_INFO(ctypes.Structure):
    _fields_ = [("infoType", wintypes.UINT), ("id", wintypes.UINT),
                ("adapterId", LUID), ("u", _MODE_UNION)]


assert ctypes.sizeof(MODE_INFO) == 64


def _norm(name):
    return (name or "").lower().rstrip("\\")


def _source_name(path):
    req = SOURCE_DEVICE_NAME()
    req.header.type = GET_SOURCE_NAME
    req.header.size = ctypes.sizeof(SOURCE_DEVICE_NAME)
    req.header.adapterId = path.sourceInfo.adapterId
    req.header.id = path.sourceInfo.id
    if _user32.DisplayConfigGetDeviceInfo(ctypes.byref(req)) == 0:
        return req.viewGdiDeviceName
    return ""


def _query_active():
    npaths = wintypes.UINT(0)
    nmodes = wintypes.UINT(0)
    err = _user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(npaths), ctypes.byref(nmodes))
    if err != 0:
        raise OSError("GetDisplayConfigBufferSizes: %d" % err)
    for _ in range(5):
        paths = (PATH_INFO * max(1, npaths.value))()
        raw_modes = (ctypes.c_byte * (72 * max(1, nmodes.value)))()
        np = wintypes.UINT(npaths.value)
        nm = wintypes.UINT(nmodes.value)
        err = _user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np), paths,
                                         ctypes.byref(nm), raw_modes, None)
        if err == 122:
            npaths.value, nmodes.value = np.value, nm.value
            continue
        if err != 0:
            raise OSError("QueryDisplayConfig: %d" % err)
        modes = (MODE_INFO * max(1, nm.value))()
        if nm.value:
            ctypes.memmove(modes, raw_modes, ctypes.sizeof(MODE_INFO) * nm.value)
        return np.value, paths, nm.value, modes
    raise OSError("QueryDisplayConfig: topology kept changing")


def active_device_names():
    try:
        np, paths, nm, modes = _query_active()
        return [_source_name(paths[i]) for i in range(np)]
    except Exception:
        return []


_saved = None


def _snapshot(np, paths, nm, modes):
    global _saved
    if _saved is not None:
        return
    save_paths = (PATH_INFO * max(1, np))()
    ctypes.memmove(save_paths, paths, ctypes.sizeof(PATH_INFO) * np)
    save_modes = (MODE_INFO * max(1, nm))()
    if nm:
        ctypes.memmove(save_modes, modes, ctypes.sizeof(MODE_INFO) * nm)
    _saved = (np, save_paths, nm, save_modes)


def _mode_at(modes, idx, nm):
    return modes[idx] if 0 <= idx < nm else None


def disable_display(device):
    """Turn off one active display source for this session; keep other active paths."""
    np, paths, nm, modes = _query_active()
    want = _norm(device)
    hit = -1
    for i in range(np):
        if _norm(_source_name(paths[i])) == want:
            hit = i
            break
    if hit < 0:
        return False
    _snapshot(np, paths, nm, modes)
    paths[hit].flags &= ~0x1
    err = _user32.SetDisplayConfig(
        np, paths, nm, ctypes.cast(modes, ctypes.c_void_p),
        SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_APPLY | SDC_ALLOW_CHANGES)
    return err == 0


def show_only(device):
    """Make one display the only active display (desktop origin 0,0), others off."""
    np, paths, nm, modes = _query_active()
    want = _norm(device)
    keep = -1
    for i in range(np):
        if _norm(_source_name(paths[i])) == want:
            keep = i
            break
    if keep < 0:
        return False
    _snapshot(np, paths, nm, modes)
    for i in range(np):
        if i == keep:
            paths[i].flags |= 0x1
        else:
            paths[i].flags &= ~0x1
    src_idx = int(paths[keep].sourceInfo.modeInfoIdx) & 0xffff
    src = _mode_at(modes, src_idx, nm)
    if src is not None and src.infoType == 1:
        src.u.sourceMode.position.x = 0
        src.u.sourceMode.position.y = 0
    err = _user32.SetDisplayConfig(
        np, paths, nm, ctypes.cast(modes, ctypes.c_void_p),
        SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_APPLY | SDC_ALLOW_CHANGES)
    if err != 0:
        return False
    return True


def has_saved():
    return _saved is not None


def restore():
    """Restore the topology saved before disable_display; falls back to extend."""
    global _saved
    if _saved is None:
        return True
    np, paths, nm, modes = _saved
    _saved = None
    try:
        err = _user32.SetDisplayConfig(
            np, paths, nm, ctypes.cast(modes, ctypes.c_void_p),
            SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_APPLY | SDC_ALLOW_CHANGES)
    except Exception:
        err = -1
    if err != 0:
        try:
            err = _user32.SetDisplayConfig(
                0, None, 0, None, SDC_TOPOLOGY_EXTEND | SDC_APPLY)
        except Exception:
            err = -1
    return err == 0
