"""Lance un programme par Windows, avec ou sans demande d'accord administrateur, et attend sa fin."""
import ctypes
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path


class Refus(OSError):
    """L'utilisateur a refusé l'accord de Windows."""


class _Infos(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def administrateur():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def lancer(programme, arguments, delai, verbe="runas"):
    """Code de fin du programme, ou None s'il tourne encore après delai secondes."""
    i = _Infos(cbSize=ctypes.sizeof(_Infos), fMask=0x40, lpVerb=verbe, lpFile=str(programme),
               lpParameters=subprocess.list2cmdline(map(str, arguments)), nShow=1)  # 0x40 : garder la poignée du processus
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(_Infos)]
    if not shell.ShellExecuteExW(ctypes.byref(i)):
        if ctypes.get_last_error() == 1223:
            raise Refus("Tu as refusé l'accord de Windows. Rien n'a été changé.")
        raise ctypes.WinError(ctypes.get_last_error())
    k = ctypes.WinDLL("kernel32")
    k.WaitForSingleObject.argtypes, k.CloseHandle.argtypes = [wintypes.HANDLE, wintypes.DWORD], [wintypes.HANDLE]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    try:
        if k.WaitForSingleObject(i.hProcess, int(delai * 1000)):
            return None
        code = wintypes.DWORD()
        k.GetExitCodeProcess(i.hProcess, ctypes.byref(code))
        return code.value
    finally:
        k.CloseHandle(i.hProcess)


def relancer(arguments, delai=300):
    """Ce même Onde, avec l'accord administrateur."""
    if getattr(sys, "frozen", False):
        return lancer(sys.executable, arguments, delai)
    return lancer(Path(sys.executable).with_name("pythonw.exe"), [Path(__file__).parents[1] / "lancer.pyw", *arguments], delai)
