"""Sortie et micro utilisés par Windows, et appareils où Equalizer APO est activé."""
import contextlib
import os
import re
import winreg

import comtypes
import psutil
from pycaw.constants import CLSID_MMDeviceEnumerator
from pycaw.pycaw import AudioUtilities, IAudioSessionControl2, IAudioSessionManager2, IMMDeviceEnumerator

_APPAREILS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio" "\\"
# Filtres pré-mixage et post-mixage d'Equalizer APO.
_GUIDS_APO = ("{EACD2258-FCAC-4FF4-B36D-419E924A6D79}", "{EC1CC9CE-FAED-4822-828A-82A81A6F018F}")
CARTE_CABLE = "VB-Audio Virtual Cable"  # le câble du surround : jamais Equalizer APO dessus, l'égaliseur agirait deux fois
_LECTURE = winreg.KEY_READ | winreg.KEY_WOW64_64KEY


def lire_sortie():
    """{"guid", "nom", "ecran", "apo", "mode", "autres", "communication", "cable"} : sortie par défaut, et les autres sorties traitées par APO.

    cable : c'est le câble du surround. Il est toujours rendu avec apo à False, et jamais dans « autres ».

    communication : {"nom", "apo", "meme", "cable", "ecran"}, ou None ; "meme" si c'est aussi la sortie par défaut.

    None sans sortie audio.
    """
    defaut, appels = _par_defaut(0)
    if defaut is None:
        return None
    guid, nom = defaut
    traitees = _traites("Render")
    cable, cable_appels = _est_cable("Render", guid, nom), bool(appels) and _est_cable("Render", *appels)
    return {"guid": guid, "nom": nom, "ecran": _ecran(guid), "apo": guid in traitees and not cable, "cable": cable, "mode": _appareil("Render", guid)["effets"],
            "communication": appels and {"nom": appels[1], "apo": appels[0] in traitees and not cable_appels, "cable": cable_appels, "ecran": _ecran(appels[0]), "meme": appels[0] == guid},
            "autres": [n for g, n in traitees.items() if g != guid and not du_cable(n)]}


def du_cable(nom, carte=""):
    """Un appareil du câble du surround ? Par sa carte : à moitié désinstallé, il s'appelle « CABLE Output » ou « Haut-parleurs », sans elle."""
    return CARTE_CABLE in (carte or "") or CARTE_CABLE in (nom or "") or bool(re.match(r"CABLE (Input|Output|In 16 ?ch)\b", nom or "", re.IGNORECASE))


def _est_cable(famille, guid, nom=""):
    return du_cable(nom, _appareil(famille, guid)["carte"])


def decrire_id(identifiant, nom):
    """{"id", "nom"} et, s'il y a lieu, "cable" ou "ecran", d'après l'identifiant complet de Windows."""
    famille, guid = "Capture" if identifiant.startswith("{0.0.1.") else "Render", identifiant.rsplit(".", 1)[-1].lower()
    r = {"id": identifiant, "nom": nom}
    if _est_cable(famille, guid, nom):
        r["cable"] = True
    elif famille == "Render" and _ecran(guid):
        r["ecran"] = True
    return r


def cable_present():
    """Windows montre-t-il un appareil du câble ? Vrai aussi quand VB-CABLE est désinstallé et que le redémarrage n'est pas fait."""
    return any(a["carte"] == CARTE_CABLE for famille in ("Render", "Capture") for a in _actifs(famille))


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
        cable = _est_cable("Capture", guid, nom)
        return {"guid": guid, "nom": nom, "frequence": _frequence(guid), "apo": guid in traites and not cable, "cable": cable}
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


def cables_actifs():
    """Appareils du câble du surround où Equalizer APO est activé, par erreur."""
    return [a for guid, m in modes().items() if m["carte"] == CARTE_CABLE for a in [_appareil(m["famille"], guid)]]


def appareils_par_defaut():
    """{"Render": …, "Capture": …} : {"famille", "guid", "nom", "carte", "apo", "effets"} de la sortie et du micro par défaut, ou None.

    None aussi pour le câble du surround : l'assistant ne doit jamais proposer d'y activer Equalizer APO.

    nom et carte sont les deux colonnes de DeviceSelector, lues au même endroit que lui.
    """
    return {famille: _appareil(famille, defaut[0]) if defaut and not _est_cable(famille, *defaut) else None
            for famille, defaut in (("Render", _par_defaut(0)[0]), ("Capture", _par_defaut(1)[0]))}


def sorties_actives():
    """Sorties branchées, sans le câble du surround : comme appareils_par_defaut, avec "ecran"."""
    return [{**a, "ecran": _ecran(a["guid"])} for a in _actifs("Render") if not du_cable(a["nom"], a["carte"])]


def micros_actifs():
    """Micros branchés, sans le câble du surround."""
    return [a for a in _actifs("Capture") if not du_cable(a["nom"], a["carte"])]


def _actifs(famille):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _APPAREILS + famille, 0, _LECTURE) as racine:
        guids = [g for g in (winreg.EnumKey(racine, i) for i in range(winreg.QueryInfoKey(racine)[0])) if _valeurs(racine, g).get("DeviceState") == 1]
    return [{**a, "guid": a["guid"].lower()} for a in (_appareil(famille, g) for g in guids)]


def reconnaitre(sorties, micros, sortie, micro, seul=True):
    """(casque, micro) à proposer, ou None. sortie, micro : guid de ceux de Windows, vides si c'est le câble.

    Ceux de Windows restent, sauf une sortie qui est un écran : Windows y passe quand le casque est débranché ou réinstallé. Sinon, le casque et
    son micro se reconnaissent à leur carte, la même. seul : à défaut, le seul appareil branché."""
    casques = [s for s in sorties if not s["ecran"]]
    c, m = next((s for s in casques if s["guid"] == sortie), None), next((x for x in micros if x["guid"] == micro), None)
    unique = lambda liste: liste[0] if len(liste) == 1 else None
    if not c:
        cartes = {x["carte"] for x in micros}
        c = next((s for s in casques if m and s["carte"] == m["carte"]), None) or unique([s for s in casques if s["carte"] in cartes]) or (unique(casques) if seul else None)
    return c, m or next((x for x in micros if c and x["carte"] == c["carte"]), None) or unique(micros)


def a_remettre(s, m):
    """{rôle: {"guid", "nom", "cause"}} : ce qui est sur le câble, ou la sortie des appels restée sur l'écran, et l'appareil à y remettre.

    s, m : lire_sortie() et lire_micro(). Une proposition seulement : l'écran peut être un choix. Sans appareil sûr, le rôle manque."""
    s, m = s or {}, m or {}
    c, a, causes = s.get("communication") or {}, m.get("appels") or {}, {}
    if s.get("cable"):
        causes["sortie"] = "cable"
    if c.get("cable") or c.get("ecran") and not c.get("meme") and not s.get("ecran"):
        causes["appels"] = "cable" if c.get("cable") else "ecran"
    if m.get("cable"):
        causes["micro"] = "cable"
    if a.get("cable") or m.get("cable") and not a:
        causes["micro_appels"] = "cable"
    if not causes:
        return {}
    casque, micro = reconnaitre(sorties_actives(), micros_actifs(), "" if s.get("cable") else s.get("guid"), "" if m.get("cable") else m.get("guid"))
    return {r: {"guid": x["guid"], "nom": f'{x["nom"]} ({x["carte"]})', "cause": cause} for r, cause in causes.items() if (x := micro if r.startswith("micro") else casque)}


def remettre():
    """Sur un clic : chaque appareil proposé devient celui de Windows, puis tout est relu."""
    from . import vbcable
    comtypes.CoInitialize()
    try:
        for role, x in a_remettre(lire_sortie(), lire_micro()).items():
            vbcable.Systeme().choisir(role, ("{0.0.1.00000000}." if role.startswith("micro") else "{0.0.0.00000000}.") + x["guid"])
        reste = a_remettre(lire_sortie(), lire_micro())
    except comtypes.COMError:
        reste = True
    if reste:
        raise OSError("Windows n'a pas gardé ce choix. Change-le dans Paramètres, Système, Son.")


def _appareil(famille, guid):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _APPAREILS + famille, 0, _LECTURE) as racine:
        p = _valeurs(racine, guid + r"\Properties")
        fx = _valeurs(racine, guid + r"\FxProperties")
    return {"famille": famille, "guid": guid, "nom": p.get("{a45c254e-df1c-4efd-8020-67d146a850e0},2", ""),
            "carte": p.get("{b3f8fa53-0004-438e-9003-51a46e139bfc},6", ""), "apo": apo_dans(fx.values()), "effets": mode(fx)}
