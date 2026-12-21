"""Temporary desktop-session setting, never written to the user profile."""
import ctypes as c
from contextlib import contextmanager
spi=c.WinDLL('user32',use_last_error=True).SystemParametersInfoW
spi.argtypes=[c.c_uint,c.c_uint,c.c_void_p,c.c_uint];spi.restype=c.c_int

def full_drag():
    out=c.c_int()
    if not spi(38,0,c.byref(out),0): raise c.WinError(c.get_last_error())
    return bool(out.value)

def set_drag(value):
    if not spi(37,int(value),None,0): raise c.WinError(c.get_last_error())
    if full_drag()!=value: raise RuntimeError('drag setting mismatch')

@contextmanager
def live_drag():
    original=full_drag()
    try:
        if not original: set_drag(True)
        yield
    finally:
        if not original: set_drag(False)
