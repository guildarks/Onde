"""Sortie et micro utilisés par Windows, et appareils où Equalizer APO est activé."""
import contextlib
import os
import winreg

import comtypes
import psutil
from pycaw.constants import CLSID_MMDeviceEnumerator
from pycaw.pycaw import AudioUtilities, IAudioSessionControl2, IAudioSessionManager2, IMMDeviceEnumerator

_APPAREILS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio" "\\"
# Filtres pré-mixage et post-mixage d'Equalizer APO.
_GUIDS_APO = ("{EACD2258-FCAC-4FF4-B36D-419E924A6D79}", "{EC1CC9CE-FAED-4822-828A-82A81A6F018F}")
_LECTURE = winreg.KEY_READ | winreg.KEY_WOW64_64KEY


def lire_sortie():
    """{"guid", "nom", "ecran", "apo", "mode", "autres", "communication"} : sortie par défaut, et les autres sorties traitées par APO.

    communication : {"nom", "apo", "meme"}, ou None ; "meme" si c'est aussi la sortie par défaut.

    None sans sortie audio.
    """
    defaut, appels = _par_defaut(0)
    if defaut is None:
        return None
    guid, nom = defaut
    traitees = _traites("Render")
    return {"guid": guid, "nom": nom, "ecran": _ecran(guid), "apo": guid in traitees, "mode": _appareil("Render", guid)["effets"],
            "communication": appels and {"nom": appels[1], "apo": appels[0] in traitees, "meme": appels[0] == guid},
            "autres": [n for g, n in traitees.items() if g != guid]}


def _ecran(guid):
    """Écran ou téléviseur (HDMI, DisplayPort) : jamais un casque."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _APPAREILS + "Render", 0, _LECTURE) as racine:
        # PKEY_AudioEndpoint_FormFactor : 9, DigitalAudioDisplayDevice.
        return _valeurs(racine, guid + r"\Properties").get("{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},0") == 9


def lire_micro():
    """{"guid", "nom", "frequence", "apo", "appels"} du micro par défaut, ou None. N'ouvre pas le micro.

    appels : {"guid", "nom", "frequence", "apo"} du micro des appels (Discord…) s'il est différent, sinon None.
    """
    defaut, appels = _par_defaut(1)
    if defaut is None:
        return None
    traites = _traites("Capture")

    def decrire(guid, nom):
        return {"guid": guid, "nom": nom, "frequence": _frequence(guid), "apo": guid in traites}
    return {**decrire(*defaut), "appels": decrire(*appels) if appels and appels[0] != defaut[0] else None}


def applis_du_micro():
    """Noms des autres programmes qui utilisent le micro par défaut en ce moment, une entrée par session ouverte.

    COM doit déjà être prêt : appelée par le fil du micro, qui l'ouvre dans un autre mode que CoInitialize.
    """
    micro = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER).GetDefaultAudioEndpoint(1, 1)
    liste = micro.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
    noms = []
    for i in range(liste.GetCount()):
        s = liste.GetSession(i)
        pid = s.QueryInterface(IAudioSessionControl2).GetProcessId()
        if s.GetState() == 1 and pid not in (0, os.getpid()):  # 1 : en cours d'utilisation
            with contextlib.suppress(psutil.Error):
                noms.append(psutil.Process(pid).name().removesuffix(".exe"))
    return noms


def _frequence(guid):
    """Fréquence du micro choisie dans Windows, ou None."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _APPAREILS + "Capture", 0, _LECTURE) as racine:
        # PKEY_AudioEngine_DeviceFormat : un PROPVARIANT de 8 octets, puis un WAVEFORMATEX.
        brut = _valeurs(racine, guid + r"\Properties").get("{f19f064d-082c-4e27-bc73-6882a1bb8e4c},0")
    if not isinstance(brut, bytes) or len(brut) < 16:
        return None
    frequence = int.from_bytes(brut[12:16], "little")
    return frequence if 4000 <= frequence <= 768000 else None


def _par_defaut(flux):
    """(appareil par défaut, appareil de communication) : 0 pour les sorties, 1 pour les micros."""
    comtypes.CoInitialize()  # pywebview appelle l'API depuis des threads différents
    try:
        return _du_role(flux, 1), _du_role(flux, 2)  # eMultimedia, eCommunications
    finally:
        comtypes.CoUninitialize()


def _du_role(flux, role):
    # Fonction à part : ses objets COM doivent être libérés avant CoUninitialize.
    try:
        appareil = AudioUtilities.CreateDevice(
            AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(flux, role))
        return appareil.id.rsplit(".", 1)[-1].lower(), appareil.FriendlyName
    except (comtypes.COMError, AttributeError):
        return None


def apo_dans(valeurs):
    textes = []
    for v in valeurs:
        textes += v if isinstance(v, list) else [v]
    return any(isinstance(t, str) and t.upper() in _GUIDS_APO for t in textes)


def _traites(famille):
    """{guid: nom} des appareils actifs de cette famille (Render ou Capture) où Equalizer APO est activé."""
    trouvees = {}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _APPAREILS + famille, 0, _LECTURE) as racine:
        for i in range(winreg.QueryInfoKey(racine)[0]):
            guid = winreg.EnumKey(racine, i)
            with winreg.OpenKey(racine, guid, 0, _LECTURE) as cle:
                actif = _valeurs(cle, None).get("DeviceState") == 1
                if actif and apo_dans(_valeurs(cle, "FxProperties").values()):
                    p = _valeurs(cle, "Properties")
                    nom = p.get("{a45c254e-df1c-4efd-8020-67d146a850e0},2", guid)
                    carte = p.get("{b3f8fa53-0004-438e-9003-51a46e139bfc},6")
                    trouvees[guid.lower()] = f"{nom} ({carte})" if carte else nom
    return trouvees


def _valeurs(cle, sous_cle):
    try:
        with winreg.OpenKey(cle, sous_cle or "", 0, _LECTURE) as c:
            return {n: v for n, v, _ in (winreg.EnumValue(c, i)
                                         for i in range(winreg.QueryInfoKey(c)[1]))}
    except OSError:
        return {}


# Rang de chaque effet dans FxProperties, le même pour ses trois formes.
_EFFETS = {1: "LFX", 2: "GFX", 5: "SFX", 6: "MFX", 7: "EFX", 13: "SFX", 14: "MFX", 15: "EFX"}


def mode(fx):
    """« SFX/EFX » d'après les valeurs de FxProperties où est Equalizer APO, ou « aucun »."""
    trouves = []
    for nom, valeur in fx.items():
        rang = nom.rpartition(",")[2]
        if rang.isdigit() and apo_dans([valeur]) and (e := _EFFETS.get(int(rang), f"n° {rang}")) not in trouves:
            trouves.append(e)
    return "/".join(sorted(trouves, key=lambda e: [*_EFFETS.values()].index(e) if e in _EFFETS.values() else 99)) or "aucun"


def modes():
    """{guid: {"famille", "nom", "carte", "mode"}} de tous les appareils cochés dans DeviceSelector, même débranchés."""
    r = {}
    for famille in ("Render", "Capture"):
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _APPAREILS + famille, 0, _LECTURE) as racine:
            guids = [winreg.EnumKey(racine, i) for i in range(winreg.QueryInfoKey(racine)[0])]
            guids = [g for g in guids if _valeurs(racine, g).get("DeviceState", 4) & 0xF in (1, 2, 8)]  # 4 : n'existe plus
        for a in (_appareil(famille, g) for g in guids):
            if a["apo"]:
                r[a["guid"].lower()] = {"famille": famille, "nom": a["nom"], "carte": a["carte"], "mode": a["effets"]}
    return r


def appareils_par_defaut():
    """{"Render": …, "Capture": …} : {"famille", "guid", "nom", "carte", "apo", "effets"} de la sortie et du micro par défaut, ou None.

    nom et carte sont les deux colonnes de DeviceSelector, lues au même endroit que lui.
    """
    return {famille: defaut and _appareil(famille, defaut[0])
            for famille, defaut in (("Render", _par_defaut(0)[0]), ("Capture", _par_defaut(1)[0]))}


def _appareil(famille, guid):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _APPAREILS + famille, 0, _LECTURE) as racine:
        p = _valeurs(racine, guid + r"\Properties")
        fx = _valeurs(racine, guid + r"\FxProperties")
    return {"famille": famille, "guid": guid, "nom": p.get("{a45c254e-df1c-4efd-8020-67d146a850e0},2", ""),
            "carte": p.get("{b3f8fa53-0004-438e-9003-51a46e139bfc},6", ""), "apo": apo_dans(fx.values()), "effets": mode(fx)}
