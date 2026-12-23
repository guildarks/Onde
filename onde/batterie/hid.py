"""Échange de messages HID avec un appareil USB reconnu par son identifiant exact."""
import contextlib
import ctypes
import time
from ctypes import wintypes

from .windows import chemins_hid

_k = ctypes.WinDLL("kernel32", use_last_error=True)
_hid = ctypes.WinDLL("hid")
_ATTENTE = 997  # ERROR_IO_PENDING


class _Overlapped(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


class _Attributs(ctypes.Structure):
    _fields_ = [("Size", wintypes.ULONG), ("VendorID", wintypes.USHORT),
                ("ProductID", wintypes.USHORT), ("VersionNumber", wintypes.USHORT)]


class _Caps(ctypes.Structure):
    _fields_ = [("Usage", wintypes.USHORT), ("UsagePage", wintypes.USHORT),
                ("InputReportByteLength", wintypes.USHORT), ("OutputReportByteLength", wintypes.USHORT),
                ("FeatureReportByteLength", wintypes.USHORT), ("reste", wintypes.USHORT * 27)]


_k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k.CreateFileW.restype = wintypes.HANDLE
_k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_k.CreateEventW.restype = wintypes.HANDLE
_k.CloseHandle.argtypes = [wintypes.HANDLE]
for _f in (_k.ReadFile, _k.WriteFile):
    _f.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(_Overlapped)]
_k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Overlapped)]
_k.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Overlapped),
                                   ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
_hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Attributs)]
_hid.HidD_GetAttributes.restype = ctypes.c_ubyte
_hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_GetPreparsedData.restype = ctypes.c_ubyte
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Caps)]


class Canal:
    """Canal ouvert vers l'appareil. Partagé : le logiciel de la marque peut rester ouvert."""

    def __init__(self, poignee, entree, sortie):
        self._h, self._entree, self._sortie = poignee, entree, sortie

    def envoyer(self, message, delai=0.5):
        if len(message) != self._sortie:
            raise OSError("Taille de message inattendue pour ce casque")
        if self._transferer(_k.WriteFile, ctypes.create_string_buffer(bytes(message), len(message)), delai) is None:
            raise OSError("Le casque n'accepte pas le message")

    def recevoir(self, delai):
        """Prochain message reçu, ou None si rien n'arrive à temps."""
        tampon = ctypes.create_string_buffer(self._entree)
        lus = self._transferer(_k.ReadFile, tampon, delai)
        return None if lus is None else tampon.raw[:lus]

    def _transferer(self, fonction, tampon, delai):
        o, lus = _Overlapped(hEvent=_k.CreateEventW(None, True, False, None)), wintypes.DWORD()
        try:
            if not fonction(self._h, tampon, len(tampon), None, ctypes.byref(o)):
                if ctypes.get_last_error() != _ATTENTE:
                    raise ctypes.WinError(ctypes.get_last_error())
                if _k.WaitForSingleObject(o.hEvent, max(0, int(delai * 1000))):
                    _k.CancelIoEx(self._h, ctypes.byref(o))
            # Attend la fin réelle, même annulée : Windows ne doit plus toucher au tampon ensuite.
            if _k.GetOverlappedResult(self._h, ctypes.byref(o), ctypes.byref(lus), True):
                return lus.value
            erreur = ctypes.get_last_error()
            if erreur == 995:  # ERROR_OPERATION_ABORTED : délai dépassé
                return None
            raise ctypes.WinError(erreur)
        finally:
            _k.CloseHandle(o.hEvent)


def _decrire(h):
    a, donnees, caps = _Attributs(Size=ctypes.sizeof(_Attributs)), ctypes.c_void_p(), _Caps()
    if not _hid.HidD_GetAttributes(h, ctypes.byref(a)) or not _hid.HidD_GetPreparsedData(h, ctypes.byref(donnees)):
        return None
    try:
        if _hid.HidP_GetCaps(donnees, ctypes.byref(caps)) != 0x110000:  # HIDP_STATUS_SUCCESS
            return None
    finally:
        _hid.HidD_FreePreparsedData(donnees)
    return (a.VendorID, a.ProductID), caps


@contextlib.contextmanager
def ouvrir(vid, pid, page, taille, ecoute=False):
    """En écoute, Windows lui-même refuse d'envoyer. Canal vers l'appareil vid:pid dont la page d'usage et la taille des messages sont celles attendues."""
    marque = f"vid_{vid:04x}&pid_{pid:04x}"
    for chemin in chemins_hid():
        if marque not in chemin.lower():
            continue  # jamais ouvert
        h = _k.CreateFileW(chemin, 0x80000000 if ecoute else 0xC0000000, 3, None, 3, 0x40000000, None)  # partagé, différé
        if h in (None, ctypes.c_void_p(-1).value):
            continue
        try:
            trouve = _decrire(h)
            if trouve:
                ids, caps = trouve
                if (ids == (vid, pid) and caps.UsagePage == page
                        and caps.InputReportByteLength == caps.OutputReportByteLength == taille):
                    yield Canal(h, taille, 0 if ecoute else taille)
                    return
        finally:
            _k.CloseHandle(h)
    raise OSError("Canal de batterie du casque introuvable")


def demander(canal, message, lire_reponse, delai=0.4, essais=3, pause=0.3):
    """Envoie une demande de lecture et rend la valeur trouvée par lire_reponse(octets), ou None."""
    for essai in range(essais):
        if essai:
            time.sleep(pause)
        canal.envoyer(message)
        fin = time.monotonic() + delai
        while True:  # même en retard (PC chargé au lancement), une réponse déjà arrivée est prise
            recu = canal.recevoir(max(0, fin - time.monotonic()))
            valeur = None if recu is None else lire_reponse(recu)
            if valeur is not None:
                return valeur
            if recu is None or time.monotonic() > fin + delai:
                break
    return None
