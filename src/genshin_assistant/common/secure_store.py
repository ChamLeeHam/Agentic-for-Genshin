"""Account-bound protection: Windows DPAPI or macOS Keychain with AES-GCM."""
import ctypes
import os
import subprocess
import sys
from pathlib import Path
from ctypes import wintypes

def protected_bytes(data,decrypt=False):
    """Protect authorization with the current platform’s account-bound store."""
    if sys.platform == 'darwin':
        from genshin_assistant.common.paths import PROJECT_ROOT
        helper = Path(os.environ.get('GENSHIN_CREDENTIAL_HELPER',
            str(PROJECT_ROOT / 'build-macos' / 'credential-helper')))
        if not helper.is_file():
            raise OSError('macOS 加密组件未安装，请运行 scripts/build-macos.sh。')
        result = subprocess.run([str(helper), 'decrypt' if decrypt else 'encrypt'],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if result.returncode:
            raise OSError('无法使用 macOS 登录钥匙串加密或解密授权。')
        return result.stdout
    if sys.platform != 'win32':
        raise OSError('当前平台没有受支持的授权加密组件。')
    class Blob(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    raw=ctypes.create_string_buffer(data);source=Blob(len(data),ctypes.cast(raw,ctypes.POINTER(ctypes.c_ubyte)));result=Blob()
    crypt=ctypes.windll.crypt32
    func=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    func.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    func.restype=wintypes.BOOL
    if not func(ctypes.byref(source),None,None,None,None,1,ctypes.byref(result)):
        raise OSError('无法使用当前 Windows 账户加密或解密授权。')
    try:return ctypes.string_at(result.data,result.size)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes=[ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(ctypes.cast(result.data,ctypes.c_void_p))

