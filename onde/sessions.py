"""Volumes de Windows : sessions audio des applis, et volume général. À n'utiliser que depuis un seul fil."""
import contextlib
import ctypes
import functools
import os

import comtypes
import psutil
from pycaw.api.audioclient import ISimpleAudioVolume
from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
from pycaw.api.endpointvolume import IAudioEndpointVolume, IAudioMeterInformation
from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
from pycaw.constants import CLSID_MMDeviceEnumerator

SONS_SYSTEME = "sons-systeme"
_EXPIREE = 2  # AudioSessionStateExpired


_ole32 = ctypes.WinDLL("ole32")
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_ole32.CoTaskMemFree.restype = None


def texte_com(objet, interface, methode):
    """Texte rendu par COM, puis libéré : comtypes ne le fait pas, et ces appels reviennent chaque seconde."""
    p = ctypes.c_wchar_p()
    getattr(objet, f"_{interface.__name__}__com_{methode}")(ctypes.byref(p))
    try:
        return p.value
    finally:
        _ole32.CoTaskMemFree(ctypes.cast(p, ctypes.c_void_p))


class Session:
    """Session audio d'une appli. volume va de 0 à 1."""

    def __init__(self, controle):
        self.cle = texte_com(controle, IAudioSessionControl2, "GetSessionInstanceIdentifier")
        # Celui-ci reste le même quand l'appli est rouverte sur la même sortie.
        self.ident = texte_com(controle, IAudioSessionControl2, "GetSessionIdentifier")
        self.pid = controle.GetProcessId()
        self.exe, self.nom = appli(self.pid)
        self._controle, self._v = controle, controle.QueryInterface(ISimpleAudioVolume)
        self.volume, self.muet = self._v.GetMasterVolume(), bool(self._v.GetMute())

    def joue(self):
        """Un son sort en ce moment. Beaucoup d'applis ouvrent une session sans jamais rien jouer."""
        try:
            return self._controle.QueryInterface(IAudioMeterInformation).GetPeakValue() > 0
        except comtypes.COMError:
            return False

    def regler(self, volume, muet):
        self._v.SetMasterVolume(volume, None)
        self._v.SetMute(muet, None)


class General:
    """Volume de la sortie par défaut, sur la même échelle que Windows."""

    def __init__(self, sortie):
        self._v = _activer(sortie, IAudioEndpointVolume)
        self.volume, self.muet = self._v.GetMasterVolumeLevelScalar(), bool(self._v.GetMute())

    def regler(self, volume, muet):
        """None laisse la valeur de Windows."""
        if volume is not None:
            self._v.SetMasterVolumeLevelScalar(volume, None)
        if muet is not None:
            self._v.SetMute(muet, None)


def lire():
    """(General ou None, [Session]) : toutes les sorties actives, car une appli peut en choisir une autre."""
    enumerateur = comtypes.CoCreateInstance(
        CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)
    general, sessions = None, []
    with contextlib.suppress(comtypes.COMError):  # aucune sortie
        general = General(enumerateur.GetDefaultAudioEndpoint(0, 1))  # eRender, eMultimedia
    sorties = enumerateur.EnumAudioEndpoints(0, 1)  # eRender, DEVICE_STATE_ACTIVE
    for i in range(sorties.GetCount()):
        with contextlib.suppress(comtypes.COMError):  # casque débranché pendant la lecture
            liste = _activer(sorties.Item(i), IAudioSessionManager2).GetSessionEnumerator()
            for j in range(liste.GetCount()):
                with contextlib.suppress(comtypes.COMError, psutil.Error):  # appli tout juste fermée
                    controle = liste.GetSession(j).QueryInterface(IAudioSessionControl2)
                    # La capture du spectre ouvre une session au nom d'Onde.
                    if controle.GetState() != _EXPIREE and controle.GetProcessId() != os.getpid():
                        s = Session(controle)
                        if s.exe != "onde-surround.exe":  # le jeu a déjà sa ligne
                            sessions.append(s)
    return general, sessions


def _activer(sortie, interface):
    return sortie.Activate(interface._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(interface)


def appli(pid):
    """(nom de l'exécutable en minuscules, nom lisible)"""
    if pid == 0:
        return SONS_SYSTEME, "Sons système"
    p = psutil.Process(pid)
    exe = p.name()
    try:
        nom = description(p.exe())
    except (psutil.Error, OSError):  # appli lancée en administrateur
        nom = None
    return exe.lower(), nom or exe.removesuffix(".exe")


@functools.lru_cache(256)
def description(chemin):
    """Nom du programme inscrit dans son fichier (« World of Warcraft »), ou None."""
    dll = ctypes.WinDLL("version")
    taille = dll.GetFileVersionInfoSizeW(chemin, None)
    if not taille:
        return None
    infos = ctypes.create_string_buffer(taille)
    valeur, longueur = ctypes.c_void_p(), ctypes.c_uint()

    def demander(cle):
        return dll.VerQueryValueW(infos, cle, ctypes.byref(valeur), ctypes.byref(longueur)) and longueur.value
    if not dll.GetFileVersionInfoW(chemin, 0, taille, infos) or not demander("\\VarFileInfo\\Translation"):
        return None
    langue, page = (ctypes.c_ushort * 2).from_address(valeur.value)
    if not demander(f"\\StringFileInfo\\{langue:04x}{page:04x}\\FileDescription"):
        return None
    return ctypes.wstring_at(valeur.value).strip() or None
