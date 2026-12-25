import ctypes
from ctypes import wintypes
import json
import os

_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _to_blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))), buf


def _from_blob(blob):
    return ctypes.string_at(blob.pbData, blob.cbData)


def protect(data, entropy=b"chatlog-keycache-v1"):
    e_blob, e_buf = _to_blob(entropy)
    in_blob, in_buf = _to_blob(data)
    out_blob = DATA_BLOB()
    try:
        if not _crypt32.CryptProtectData(
                ctypes.byref(in_blob), None, ctypes.byref(e_blob),
                None, None, 0, ctypes.byref(out_blob)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _from_blob(out_blob)
    finally:
        if out_blob.pbData:
            _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def unprotect(data, entropy=b"chatlog-keycache-v1"):
    e_blob, e_buf = _to_blob(entropy)
    in_blob, in_buf = _to_blob(data)
    out_blob = DATA_BLOB()
    try:
        if not _crypt32.CryptUnprotectData(
                ctypes.byref(in_blob), None, ctypes.byref(e_blob),
                None, None, 0, ctypes.byref(out_blob)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _from_blob(out_blob)
    finally:
        if out_blob.pbData:
            _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def save_keys(path, keys):
    raw = json.dumps({k: v.hex() for k, v in keys.items()}).encode("utf-8")
    blob = protect(raw)
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, path)


def load_keys(path):
    out = {}
    try:
        with open(path, "rb") as f:
            blob = f.read()
        raw = unprotect(blob)
        for rel, hexkey in json.loads(raw.decode("utf-8")).items():
            try:
                out[rel] = bytes.fromhex(hexkey)
            except (ValueError, TypeError):
                pass
    except Exception:
        return {}
    return out
