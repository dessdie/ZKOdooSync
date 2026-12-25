"""Chiffrement des mots de passe et clés API avec DPAPI de Windows (portée machine).

Les secrets ne sont lisibles que sur la machine qui les a enregistrés. Hors Windows,
ils sont seulement encodés en base64 (préfixe « b64: »).
"""
import base64
import sys

PREFIX_DPAPI = "dpapi:"
PREFIX_B64 = "b64:"

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _LOCAL_MACHINE = 0x4
    _UI_FORBIDDEN = 0x1

    def _blob(data):
        buf = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _take(blob):
        out = ctypes.string_at(blob.pbData, blob.cbData)
        _kernel32.LocalFree(blob.pbData)
        return out

    def _encrypt(data):
        src, _keep = _blob(data)
        dst = _Blob()
        if not _crypt32.CryptProtectData(ctypes.byref(src), None, None, None, None,
                                         _LOCAL_MACHINE | _UI_FORBIDDEN, ctypes.byref(dst)):
            raise OSError("Chiffrement DPAPI impossible")
        return _take(dst)

    def _decrypt(data):
        src, _keep = _blob(data)
        dst = _Blob()
        if not _crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None,
                                           _UI_FORBIDDEN, ctypes.byref(dst)):
            raise OSError("Déchiffrement DPAPI impossible")
        return _take(dst)
else:
    _encrypt = _decrypt = None


def protect(value):
    if not value:
        return ""
    raw = value.encode("utf-8")
    if _encrypt:
        return PREFIX_DPAPI + base64.b64encode(_encrypt(raw)).decode("ascii")
    return PREFIX_B64 + base64.b64encode(raw).decode("ascii")


def unprotect(value):
    if not value:
        return ""
    try:
        if value.startswith(PREFIX_DPAPI) and _decrypt:
            return _decrypt(base64.b64decode(value[len(PREFIX_DPAPI):])).decode("utf-8")
        if value.startswith(PREFIX_B64):
            return base64.b64decode(value[len(PREFIX_B64):]).decode("utf-8")
    except Exception:
        return ""
    return value
