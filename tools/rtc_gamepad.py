"""Minimal ViGEmClient wrapper for a virtual Xbox 360 controller."""
import ctypes as C
import os

NONE = 0x20000000

class XUSB_REPORT(C.Structure):
    _fields_ = [('wButtons', C.c_ushort), ('bLeftTrigger', C.c_ubyte), ('bRightTrigger', C.c_ubyte),
                ('sThumbLX', C.c_short), ('sThumbLY', C.c_short), ('sThumbRX', C.c_short), ('sThumbRY', C.c_short)]

class X360:
    def __init__(self, dll_path=None):
        path = dll_path or os.environ.get('VIGEM_CLIENT_DLL') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ViGEmClient.dll')
        self.dll = C.CDLL(path)
        d = self.dll
        d.vigem_alloc.argtypes = (); d.vigem_alloc.restype = C.c_void_p
        d.vigem_free.argtypes = (C.c_void_p,); d.vigem_free.restype = None
        d.vigem_connect.argtypes = (C.c_void_p,); d.vigem_connect.restype = C.c_uint
        d.vigem_disconnect.argtypes = (C.c_void_p,); d.vigem_disconnect.restype = None
        d.vigem_target_x360_alloc.argtypes = (); d.vigem_target_x360_alloc.restype = C.c_void_p
        d.vigem_target_free.argtypes = (C.c_void_p,); d.vigem_target_free.restype = None
        d.vigem_target_add.argtypes = (C.c_void_p, C.c_void_p); d.vigem_target_add.restype = C.c_uint
        d.vigem_target_remove.argtypes = (C.c_void_p, C.c_void_p); d.vigem_target_remove.restype = C.c_uint
        d.vigem_target_x360_update.argtypes = (C.c_void_p, C.c_void_p, XUSB_REPORT); d.vigem_target_x360_update.restype = C.c_uint
        self.client = d.vigem_alloc(); self.target = None
        err = d.vigem_connect(self.client)
        if err != NONE:
            d.vigem_free(self.client); self.client = None
            raise RuntimeError('vigem_connect 0x%08x' % err)
        t = d.vigem_target_x360_alloc()
        err = d.vigem_target_add(self.client, t)
        if err != NONE:
            d.vigem_target_free(t); d.vigem_disconnect(self.client); d.vigem_free(self.client); self.client = None
            raise RuntimeError('vigem_target_add 0x%08x' % err)
        self.target = t

    def update(self, buttons=0, lt=0, rt=0, lx=0, ly=0, rx=0, ry=0):
        if not self.target: return
        r = XUSB_REPORT(int(buttons) & 0xffff, max(0, min(255, int(lt))), max(0, min(255, int(rt))),
                        max(-32768, min(32767, int(lx))), max(-32768, min(32767, int(ly))),
                        max(-32768, min(32767, int(rx))), max(-32768, min(32767, int(ry))))
        err = self.dll.vigem_target_x360_update(self.client, self.target, r)
        if err != NONE: raise RuntimeError('vigem update 0x%08x' % err)

    def close(self):
        if self.client is not None and self.target is not None:
            try: self.update()
            except Exception: pass
            try: self.dll.vigem_target_remove(self.client, self.target)
            except Exception: pass
            try: self.dll.vigem_target_free(self.target)
            except Exception: pass
            self.target = None
        if self.client is not None:
            try: self.dll.vigem_disconnect(self.client)
            except Exception: pass
            try: self.dll.vigem_free(self.client)
            except Exception: pass
            self.client = None
