"""Windows per-user encrypted credential for the SVG converter."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import tempfile


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _crypt(data, *, protect):
    dll = ctypes.WinDLL("crypt32", use_last_error=True)
    call = dll.CryptProtectData if protect else dll.CryptUnprotectData
    ptr = ctypes.POINTER(Blob)
    call.argtypes = [ptr, ctypes.c_void_p, ptr, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ptr]
    call.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    result = Blob()
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def key_path():
    return Path(os.environ["LOCALAPPDATA"]) / "CarCoverSewing" / "openai.dpapi"


def save_key(key):
    path = key_path()
    encrypted = _crypt(key.encode("ascii"), protect=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(encrypted)
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def api_key():
    env = os.getenv("OPENAI_API_KEY", "").strip()
    if env or os.name != "nt" or not key_path().is_file():
        return env
    try:
        return _crypt(key_path().read_bytes(), protect=False).decode("ascii")
    except (OSError, UnicodeError) as error:
        raise ValueError("无法解密密钥，请重新运行 配置AI缝合.pyw。") from error
