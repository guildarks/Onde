"""Lecture de l'arbre des appareils de Windows (cfgmgr32). Rien n'est envoyé aux appareils."""
import ctypes
import uuid
from ctypes import wintypes

_cfg = ctypes.WinDLL("cfgmgr32")
_PRESENTS = 0x100  # CM_GETIDLIST_FILTER_PRESENT
_ENUMERATEUR = 0x1  # CM_GETIDLIST_FILTER_ENUMERATOR
_TROP_PETIT = 0x1A  # CR_BUFFER_SMALL


class Guid(ctypes.Structure):
    _fields_ = [("octets", ctypes.c_ubyte * 16)]

    @classmethod
    def de(cls, texte):
        return cls.from_buffer_copy(uuid.UUID(texte).bytes_le)


class _Cle(ctypes.Structure):
    _fields_ = [("fmtid", Guid), ("pid", wintypes.ULONG)]


def _cle(guid, pid):
    return _Cle(Guid.de(guid), pid)


CONTENEUR = _cle("8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c", 2)  # DEVPKEY_Device_ContainerId
NOM = _cle("a45c254e-df1c-4efd-8020-67d146a850e0", 14)  # DEVPKEY_Device_FriendlyName
MATERIEL = _cle("a45c254e-df1c-4efd-8020-67d146a850e0", 3)  # DEVPKEY_Device_HardwareIds
NOM_USB = _cle("540b947e-8b40-45bc-a8a2-6a0b894cbda2", 4)  # DEVPKEY_Device_BusReportedDeviceDesc
BATTERIE = _cle("104ea319-6ee2-4701-bd47-8ddbf425bbe5", 2)  # niveau donné par un appareil Bluetooth
CONNECTE = _cle("83da6326-97a6-4088-9453-a1923f573b29", 15)  # appareil Bluetooth connecté en ce moment
_INTERFACE_HID = Guid.de("4d1e55b2-f16f-11cf-88cb-001111000030")

_DEVINST = wintypes.DWORD
_cfg.CM_Locate_DevNodeW.argtypes = [ctypes.POINTER(_DEVINST), wintypes.LPCWSTR, wintypes.ULONG]
_cfg.CM_Get_Parent.argtypes = [ctypes.POINTER(_DEVINST), _DEVINST, wintypes.ULONG]
_cfg.CM_Get_Device_IDW.argtypes = [_DEVINST, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]
_cfg.CM_Get_DevNode_PropertyW.argtypes = [
    _DEVINST, ctypes.POINTER(_Cle), ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p,
    ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]
_cfg.CM_Get_Device_ID_List_SizeW.argtypes = [ctypes.POINTER(wintypes.ULONG), wintypes.LPCWSTR, wintypes.ULONG]
_cfg.CM_Get_Device_ID_ListW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]
_cfg.CM_Get_Device_Interface_List_SizeW.argtypes = [
    ctypes.POINTER(wintypes.ULONG), ctypes.POINTER(Guid), wintypes.LPCWSTR, wintypes.ULONG]
_cfg.CM_Get_Device_Interface_ListW.argtypes = [
    ctypes.POINTER(Guid), wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]


def _noeud(identifiant):
    n = _DEVINST()
    return n if _cfg.CM_Locate_DevNodeW(ctypes.byref(n), identifiant, 0) == 0 else None  # présent seulement


def parent(identifiant):
    n, p = _noeud(identifiant), _DEVINST()
    if n is None or _cfg.CM_Get_Parent(ctypes.byref(p), n, 0):
        return None
    texte = ctypes.create_unicode_buffer(400)
    return None if _cfg.CM_Get_Device_IDW(p, texte, 400, 0) else texte.value


def propriete(identifiant, cle):
    """Valeur (texte, liste, GUID, booléen ou nombre), ou None si l'appareil ne l'a pas."""
    n = _noeud(identifiant)
    if n is None:
        return None
    type_, taille = wintypes.ULONG(), wintypes.ULONG(4096)
    donnees = ctypes.create_string_buffer(4096)
    if _cfg.CM_Get_DevNode_PropertyW(n, ctypes.byref(cle), ctypes.byref(type_), donnees, ctypes.byref(taille), 0):
        return None
    brut = donnees.raw[:taille.value]
    if type_.value == 0x12:  # texte
        return brut.decode("utf-16-le").rstrip("\0")
    if type_.value == 0x2012:  # liste de textes
        return [t for t in brut.decode("utf-16-le").split("\0") if t]
    if type_.value == 0x0D:  # GUID
        return str(uuid.UUID(bytes_le=brut))
    if type_.value == 0x11:  # booléen
        return brut[0] != 0
    if type_.value == 0x03:  # octet
        return brut[0]
    return None


def _liste(taille_de, remplir):
    """Listes de cfgmgr32 : la taille peut changer entre les deux appels si on branche un appareil."""
    for _ in range(5):
        taille = wintypes.ULONG()
        if taille_de(ctypes.byref(taille)):
            return []
        texte = ctypes.create_unicode_buffer(max(taille.value, 1))
        code = remplir(texte, len(texte))
        if code == 0:
            return [t for t in texte[:].split("\0") if t]
        if code != _TROP_PETIT:
            return []
    return []


def appareils(enumerateur):
    """Identifiants des appareils présents d'une famille : USB, BTHENUM, BTHLE…"""
    options = _PRESENTS | _ENUMERATEUR
    return _liste(lambda t: _cfg.CM_Get_Device_ID_List_SizeW(t, enumerateur, options),
                  lambda b, n: _cfg.CM_Get_Device_ID_ListW(enumerateur, b, n, options))


def chemins_hid():
    g = ctypes.byref(_INTERFACE_HID)
    return _liste(lambda t: _cfg.CM_Get_Device_Interface_List_SizeW(t, g, None, 0),
                  lambda b, n: _cfg.CM_Get_Device_Interface_ListW(g, None, b, n, 0))
