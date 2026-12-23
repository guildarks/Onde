"""Bluetooth, toutes marques : niveau que le casque donne à Windows. Rien n'est envoyé au casque.

Windows ne dit pas si le casque charge. Un casque qui ne donne pas son niveau à Windows reste « inconnu ».
"""
import re

from . import windows
from .modele import Mesure

FAMILLES = ("BTHENUM", "BTHHFENUM", "BTHLE", "BTHLEDEVICE")


def appareils(conteneur, w=windows):
    """Tous les appareils Windows de ce casque : un seul casque en crée plusieurs."""
    return [i for f in FAMILLES for i in w.appareils(f) if w.propriete(i, w.CONTENEUR) == conteneur]


def lire(conteneur, w=windows):
    niveaux, cotes = [], {}
    for i in appareils(conteneur, w):
        cotes.setdefault(i.upper().startswith("BTHLE"), []).append(i)
    # Un casque peut avoir deux côtés, classique et basse consommation, connectés séparément.
    # Windows garde le dernier niveau d'un côté déconnecté : ce serait un faux chiffre.
    for ids in cotes.values():
        connectes = [w.propriete(i, w.CONNECTE) for i in ids]
        if False in connectes and True not in connectes:
            continue
        niveaux += [n for i, c in zip(ids, connectes) if c is not False
                    and (n := w.propriete(i, w.BATTERIE)) is not None and 0 <= n <= 100]
    return Mesure(min(niveaux)) if niveaux else None


def identifiant(conteneur, w=windows):
    """« 054C:0D58 », sans l'adresse Bluetooth, ou None."""
    for i in appareils(conteneur, w):
        for texte in w.propriete(i, w.MATERIEL) or []:
            m = re.search(r"VID&[0-9a-f]{2,4}([0-9a-f]{4})_PID&([0-9a-f]{4})", texte, re.I)
            if m:
                return f"{m[1]}:{m[2]}".upper()
    return None
