"""Protect a saved AI key with Windows user-scope DPAPI, bound to its destination."""
from __future__ import annotations

import base64
import ctypes
from functools import lru_cache
import sys
from ctypes import wintypes


SUPPORTED = sys.platform == "win32"
_UI_FORBIDDEN = 0x01


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    @classmethod
    def of(cls, value: bytes):
        return cls(len(value), (ctypes.c_ubyte * len(value)).from_buffer_copy(value))


@lru_cache(maxsize=2)
def _bindings(decrypt: bool):
    """Reuse function pointers across saves. Never cache a key or its buffer."""
    crypt = ctypes.WinDLL("crypt32.dll", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    blob_ptr = ctypes.POINTER(_Blob)
    # No description or UI. Omitting CRYPTPROTECT_LOCAL_MACHINE keeps user scope.
    operation.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, blob_ptr]
    operation.restype = wintypes.BOOL
    free = ctypes.WinDLL("kernel32.dll").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    return operation, free


def _dpapi(value: bytes, service_id: str, *, decrypt: bool) -> bytes:
    if not SUPPORTED:
        raise OSError("Windows DPAPI unavailable")
    operation, free = _bindings(decrypt)
    source = _Blob.of(value)
    entropy = _Blob.of(b"LittleNavigator/ai/v1:" + service_id.encode("ascii"))
    output = _Blob()
    try:
        if not operation(ctypes.byref(source), None, ctypes.byref(entropy), None,
                         None, _UI_FORBIDDEN, ctypes.byref(output)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(source.data, 0, source.size)
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            free(output.data)


def protect(key: str, service_id: str) -> str:
    encrypted = _dpapi(key.encode("utf-8"), service_id, decrypt=False)
    return base64.b64encode(encrypted).decode("ascii")


def unprotect(record: str, service_id: str) -> str:
    if not isinstance(record, str) or not record:
        raise ValueError("Missing protected key")
    encrypted = base64.b64decode(record, validate=True)
    return _dpapi(encrypted, service_id, decrypt=True).decode("utf-8")
