"""Quel casque est utilisé, et quelle méthode lit sa batterie.

Les modèles sont dans casques.json (voir catalogue.py). Ajouter une méthode de lecture : un fichier avec
MODELES = {(vid, pid)} et lire(ids) -> Mesure ou None, puis son nom dans METHODES.
"""
import re
from dataclasses import dataclass

import comtypes
from pycaw.api.mmdeviceapi import IMMDevice, IMMDeviceEnumerator
from pycaw.constants import CLSID_MMDeviceEnumerator

from ..sessions import texte_com
from . import bluetooth, catalogue, headsetcontrol, razer, windows

METHODES = {"razer": razer, "headsetcontrol": headsetcontrol}


@dataclass(frozen=True)
class Casque:
    cle: str
    nom: str
    ids: tuple | None = None  # (vid, pid) en USB
    conteneur: str | None = None  # en Bluetooth

    @property
    def connu(self):
        return self.conteneur is not None or self.ids in catalogue.liste()

    @property
    def lisible(self):
        """Onde sait lire sa batterie. En Bluetooth, c'est Windows qui la donne."""
        return self.conteneur is not None or methode(self.ids) is not None

    @property
    def teste(self):
        """Essayé en vrai avec Onde. Aucun ne l'a été en Bluetooth."""
        return self.connu and self.conteneur is None and catalogue.liste()[self.ids].teste

    @property
    def note(self):
        return catalogue.liste()[self.ids].note if self.ids in catalogue.liste() else ""

    @property
    def programme(self):
        """Programme séparé qui lit ce casque, à télécharger avec l'accord de l'utilisateur, ou None."""
        m = methode(self.ids)
        return m if hasattr(m, "telecharger") else None

    @property
    def a_autoriser(self):
        """Lire lui enverrait une demande jamais essayée. En Bluetooth, rien n'est envoyé."""
        return self.conteneur is None and self.lisible and not self.teste


def methode(ids):
    """Méthode de lecture de ce modèle exact, ou None."""
    modele = catalogue.liste().get(ids)
    m = modele and METHODES.get(modele.methode)
    return m if m and ids in m.MODELES else None


def lire(casque):
    """Mesure, ou None si le casque ne répond pas. N'envoie rien à un modèle sans méthode de lecture."""
    if casque.conteneur is not None:
        return bluetooth.lire(casque.conteneur)
    m = methode(casque.ids)
    return m.lire(casque.ids) if m else None


def ecoutable(casque):
    return casque is not None and hasattr(methode(casque.ids), "ecouter")


def ecouter(casque, dire, continuer):
    """Suit ce que le casque annonce de lui-même, sans rien lui envoyer, tant que continuer() est vrai."""
    methode(casque.ids).ecouter(casque.ids, dire, continuer)


def activable(casque):
    """Ce modèle exact se tait parfois tant qu'on ne lui a pas envoyé une commande connue (voir razer.py)."""
    return casque is not None and casque.ids in getattr(methode(casque.ids), "ACTIVABLES", ())


def activer(casque, engager):
    return methode(casque.ids).activer(casque.ids, engager)


def branche(casque):
    """La clé USB du casque est sur le PC, casque allumé ou non."""
    marque = f"vid_{casque.ids[0]:04x}&pid_{casque.ids[1]:04x}"
    return any(marque in c.lower() for c in windows.chemins_hid())


def pris_en_charge():
    """Noms sans doublon : un modèle a souvent plusieurs identifiants."""
    noms = {}
    for ids, m in catalogue.liste().items():
        avant, lu = noms.get(m.nom, (False, False, "")), methode(ids)
        noms[m.nom] = avant[0] or lu is not None, avant[1] or m.teste, avant[2] or m.note
    return [{"nom": "Casques Bluetooth qui donnent leur batterie à Windows", "lisible": True, "teste": False, "note": ""}] + [
        {"nom": n, "lisible": lu, "teste": t, "note": note} for n, (lu, t, note) in sorted(noms.items())]


def sorties_actives():
    """Identifiants des sorties audio actives, celle par défaut d'abord. COM doit être prêt dans ce fil."""
    e = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)
    ids = []
    try:
        ids.append(texte_com(e.GetDefaultAudioEndpoint(0, 1), IMMDevice, "GetId"))
        defaut = True
    except comtypes.COMError:  # aucune sortie
        defaut = False
    return defaut, ids + [i for i in _actifs(e, 0) if i not in ids]


def _actifs(e, sens):
    liste = e.EnumAudioEndpoints(sens, 1)
    return [texte_com(liste.Item(n), IMMDevice, "GetId") for n in range(liste.GetCount())]


def micros_actifs():
    return _actifs(comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator,
                                             comtypes.CLSCTX_INPROC_SERVER), 1)


def casque_de(sortie, w=windows):
    """Casque USB ou Bluetooth derrière une sortie audio, ou None (écran, prise jack…)."""
    i = f"SWD\\MMDEVAPI\\{sortie}"
    conteneur, nom = w.propriete(i, w.CONTENEUR), None
    for _ in range(6):
        i = w.parent(i)
        if not i:
            return None
        famille = i.split("\\")[0].upper()
        if famille in bluetooth.FAMILLES:
            return Casque(f"bt:{conteneur}", w.propriete(i, w.NOM) or "Casque Bluetooth", conteneur=conteneur)
        m = re.match(r"USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", i, re.I)
        if m:
            ids = int(m[1], 16), int(m[2], 16)
            connu = catalogue.liste().get(ids)
            nom = connu.nom if connu else w.propriete(i, w.NOM_USB) or w.propriete(i, w.NOM)
            return Casque(f"usb:{m[1]}:{m[2]}".upper(), nom or "Appareil audio USB", ids=ids)
    return None


def _a_un_micro(sortie, lire_micros, w):
    conteneur = w.propriete(f"SWD\\MMDEVAPI\\{sortie}", w.CONTENEUR)
    return conteneur is not None and any(
        w.propriete(f"SWD\\MMDEVAPI\\{m}", w.CONTENEUR) == conteneur for m in lire_micros())


def trouver(lire_sorties=sorties_actives, w=windows, lire_micros=micros_actifs):
    """Le casque de la sortie par défaut. Sinon un casque connu, sinon l'appareil inconnu de cette sortie.

    Un appareil USB inconnu compte comme un casque s'il a aussi un micro : sans micro, c'est peut-être une enceinte,
    et un casque connu branché à côté passe avant. Le type donné par Windows n'aide pas : le BlackShark s'y dit
    « haut-parleurs ».
    """
    defaut, sorties = lire_sorties()
    trouves = [casque_de(s, w) for s in sorties]
    if defaut and trouves[0] and not trouves[0].connu and _a_un_micro(sorties[0], lire_micros, w):
        return trouves[0]
    return next((c for c in trouves if c and c.connu), trouves[0] if defaut else None)


def trouver_seul():
    """Le casque de la sortie par défaut, et d'elle seule, depuis un fil où COM n'est pas prêt. N'envoie rien au casque."""
    comtypes.CoInitialize()
    try:
        defaut, sorties = sorties_actives()
        return casque_de(sorties[0]) if defaut else None
    finally:
        comtypes.CoUninitialize()


def tous():
    """Tous les appareils audio USB et Bluetooth actifs, depuis n'importe quel fil."""
    comtypes.CoInitialize()
    try:
        ids = sorties_actives()[1]
    finally:
        comtypes.CoUninitialize()
    return list(dict.fromkeys(c for i in ids if (c := casque_de(i))))


def rapports(liste, w=windows):
    return "\n\n".join(rapport(c, w) for c in liste) or "Aucun casque USB ou Bluetooth trouvé"


def rapport(casque, w=windows):
    """Texte à copier. En Bluetooth, le nom est laissé de côté : il contient souvent un prénom."""
    if casque.conteneur is not None:
        return f"Casque Bluetooth\nIdentifiant : {bluetooth.identifiant(casque.conteneur, w) or 'inconnu'}"
    return f"Casque : {casque.nom}\nIdentifiant USB : {casque.ids[0]:04X}:{casque.ids[1]:04X}"
