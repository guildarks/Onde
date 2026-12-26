"""Sortie choisie pour UNE appli, comme le fait le Mélangeur de volume de Windows.

Microsoft ne documente pas cette interface ; EarTrumpet s'en sert (seuls ses identifiants et l'ordre des fonctions en viennent).
Tout échec doit donc renvoyer vers le réglage à la main. Windows retient la sortie par programme, même une fois Onde fermé.
"""
import contextlib
import ctypes
import re
import sys
import winreg

_DEBUT, _FIN = "\\\\?\\SWD#MMDEVAPI#", "#{e6327cad-dcec-4949-ae8a-991e976a79d2}"
_ROLES = (0, 1)  # normal et multimédia, comme Windows ; les appels ne sont pas touchés
_IID = "{ab3d4648-e242-459f-b02f-541c70306324}" if sys.getwindowsversion().build >= 21390 else "{2a59116d-6c4f-45e0-a74f-707e3fef9258}"
_MEMOIRE = r"Software\Microsoft\Multimedia\Audio\DefaultEndpoint"
_PTR, _U32 = ctypes.c_void_p, ctypes.c_uint32
_k = ctypes.WinDLL("kernel32")
_k.OpenProcess.restype, _k.CloseHandle.argtypes = _PTR, [_PTR]
_k.QueryFullProcessImageNameW.argtypes = [_PTR, _U32, ctypes.c_wchar_p, ctypes.POINTER(_U32)]


class Indisponible(OSError):
    """Cette version de Windows ne laisse pas faire : montrer les étapes à la main."""


class Aiguillage:
    """À créer et utiliser dans un seul fil, COM ouvert."""

    def __init__(self):
        try:
            self._c = c = ctypes.WinDLL("combase")
            c.WindowsCreateString.argtypes = [ctypes.c_wchar_p, _U32, ctypes.POINTER(_PTR)]
            c.WindowsDeleteString.argtypes = [_PTR]
            c.WindowsGetStringRawBuffer.argtypes, c.WindowsGetStringRawBuffer.restype = [_PTR, _PTR], ctypes.c_wchar_p
            c.RoGetActivationFactory.argtypes = [_PTR, _PTR, ctypes.POINTER(_PTR)]
            iid = (ctypes.c_ubyte * 16)()
            ctypes.OleDLL("ole32").CLSIDFromString(ctypes.c_wchar_p(_IID), iid)
            self._o, nom = _PTR(), self._texte("Windows.Media.Internal.AudioPolicyConfig")
            try:
                _verifier(c.RoGetActivationFactory(nom, iid, ctypes.byref(self._o)))
            finally:
                c.WindowsDeleteString(nom)
        except (OSError, AttributeError) as e:
            raise Indisponible("Windows ne permet pas de choisir la sortie d'une appli.") from e
        table = ctypes.cast(ctypes.cast(self._o, ctypes.POINTER(_PTR))[0], ctypes.POINTER(_PTR))
        # IInspectable (6 fonctions), 19 autres, puis ces deux-ci.
        self._ecrire = ctypes.WINFUNCTYPE(ctypes.c_long, _PTR, _U32, ctypes.c_int, ctypes.c_int, _PTR)(table[25])
        self._lire = ctypes.WINFUNCTYPE(ctypes.c_long, _PTR, _U32, ctypes.c_int, ctypes.c_int, ctypes.POINTER(_PTR))(table[26])

    def _texte(self, t):
        h = _PTR()
        _verifier(self._c.WindowsCreateString(t, len(t), ctypes.byref(h)))
        return h

    def lire(self, pid):
        """Identifiant de la sortie choisie pour ce programme ouvert, ou "" s'il suit celle de Windows."""
        h = _PTR()
        _verifier(self._lire(self._o, pid, 0, 1, ctypes.byref(h)))
        try:
            t = self._c.WindowsGetStringRawBuffer(h, None) or ""
        finally:
            self._c.WindowsDeleteString(h)
        return _identifiant(t)

    def ecrire(self, pid, sortie):
        """sortie : identifiant, ou "" pour suivre Windows. Relu : jamais de réussite supposée."""
        h = self._texte(_DEBUT + sortie + _FIN) if sortie else _PTR()
        try:
            for role in _ROLES:
                _verifier(self._ecrire(self._o, pid, 0, role, h))
        finally:
            if sortie:
                self._c.WindowsDeleteString(h)
        if self.lire(pid).lower() != sortie.lower():
            raise Indisponible("Windows n'a pas gardé la sortie choisie.")


def _identifiant(chemin):
    m = re.fullmatch(re.escape(_DEBUT) + "(.+)" + re.escape(_FIN), chemin, re.I)
    return m[1] if m else ""


def _verifier(code):
    if code < 0:
        raise Indisponible(f"Windows a refusé ({code & 0xFFFFFFFF:#010x}).")


def chemin_nt(pid):
    """Chemin du programme tel que le service audio l'écrit (\\Device\\HarddiskVolume3\\…), ou ""."""
    h = _k.OpenProcess(0x1000, False, pid)  # lire le nom du programme, rien d'autre
    if not h:
        return ""
    try:
        t, n = ctypes.create_unicode_buffer(1024), _U32(1024)
        return t.value if _k.QueryFullProcessImageNameW(h, 1, t, ctypes.byref(n)) else ""
    finally:
        _k.CloseHandle(h)


def nom_cle(nt):
    """Clé où Windows range la sortie de ce programme. Formule retrouvée et vérifiée sur 11 clés d'un vrai PC (26/12/2026)."""
    h = 0
    for c in nt:
        h = (h * 33 + ord(c)) & 0xFFFFFFFF
    return rf"{_MEMOIRE}\{h:x}_0"


def _valeur(cle, nom):
    try:
        v = winreg.QueryValueEx(cle, nom)[0]
        return v if isinstance(v, str) else ""
    except FileNotFoundError:
        return ""


def poser_trace(nt, cable):
    """Avant le premier son d'un jeu depuis le démarrage de Windows : il s'ouvrira dans le câble. Rend sa sortie d'avant.

    Mesuré : Windows lit cette clé au premier son du programme, puis ne regarde plus que sa mémoire. Après, ceci n'a donc aucun effet.
    """
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, nom_cle(nt), 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as c:
        avant = _identifiant(_valeur(c, "000_000"))
        winreg.SetValueEx(c, "", 0, winreg.REG_SZ, nt)
        for role in _ROLES:
            winreg.SetValueEx(c, f"{role:03}_000", 0, winreg.REG_SZ, _DEBUT + cable + _FIN)
    return "" if avant.lower() == cable.lower() else avant


def effacer_trace(nt, cable, avant=""):
    """Le jeu retrouvera sa sortie d'avant au prochain démarrage de Windows, quoi qu'il arrive. Seul un renvoi vers ce câble est touché."""
    if not nt or not cable:
        return
    with contextlib.suppress(FileNotFoundError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, nom_cle(nt), 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as c:
        for v in (f"{role:03}_000" for role in _ROLES):
            if _identifiant(_valeur(c, v)).lower() != cable.lower():
                continue
            if avant:
                winreg.SetValueEx(c, v, 0, winreg.REG_SZ, _DEBUT + avant + _FIN)
            else:
                winreg.DeleteValue(c, v)
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(c, v + "_p")


def chemin_connu(exe):
    """Chemin d'un jeu fermé, d'après son nom, si Windows a déjà retenu sa sortie."""
    with contextlib.suppress(FileNotFoundError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MEMOIRE) as racine:
        for i in range(winreg.QueryInfoKey(racine)[0]):
            with winreg.OpenKey(racine, winreg.EnumKey(racine, i)) as c:
                nt = _valeur(c, "")
                if nt.rsplit("\\", 1)[-1].lower() == exe:
                    return nt
    return ""
