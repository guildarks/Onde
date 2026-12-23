"""Razer. Une seule famille connue : BlackShark V2 Pro (2023).

Les deux messages sont des demandes de lecture, décrites dans OpenRazer (PR 2862, GPL-2.0-or-later) et dans
matej-basic/blackshark-battery (MIT).

Sans le « mode distant » (0xE1), le casque peut rester muet. Ce message change un état du casque (il donne la main au
logiciel) : il n'est envoyé que par activer(), avec l'accord de l'utilisateur. Il figure dans les mêmes projets et dans
Ashesh3/razer-device-control (MIT) ; aucun code repris. Le message inverse n'est jamais envoyé.
"""
import time

import psutil

from . import hid
from .modele import Mesure

MODELES = {(0x1532, 0x0555)}  # BlackShark V2 Pro (2023) ; ces messages ne sont connus que pour lui

_TAILLE = 64
_PAGE = 0xFF00  # canal propre à la marque


def _lecture(commande):
    return bytes([0x02, 0x80, 0x08, 0, 0, 0x50, 0x41, 0x08, 0, 0x03, commande]).ljust(_TAILLE, b"\0")


NIVEAU, CHARGE = 0x21, 0x2A
MESSAGES = {c: _lecture(c) for c in (NIVEAU, CHARGE)}
ACTIVABLES = {(0x1532, 0x0555)}  # à part de MODELES : un modèle ajouté pour la lecture ne devient pas activable
ACTIVATION = bytes.fromhex("02 80 07 00 00 50 41 0E 00 02 E1 01").ljust(_TAILLE, b"\0")
_ECART = 0.04  # s entre les deux envois : le premier réveille la liaison, il est souvent perdu
_SYNAPSE = ("razerappengine", "rzappengine", "razer synapse", "razer central")  # Synapse 4, puis 3


def valeur(recu, commande):
    """Valeur d'une réponse à cette commande, ou None pour tout autre message du casque."""
    if (len(recu) > 15 and recu[:4] == b"\x02\x0ePI" and recu[12] == commande
            and recu[13] == 1 and recu[14] >= 1):
        return recu[15]
    return None


def annonce(recu):
    """(commande, valeur) d'un message que le casque envoie de lui-même, ou None.

    Seul le premier bloc compte : la suite du message garde des restes d'anciens messages, parfois contraires.
    """
    if (len(recu) > 15 and recu[:4] == b"\x02\x0ePI" and recu[13] == 2 and recu[14] >= 1
            and (recu[12] == CHARGE or recu[12] == NIVEAU and recu[15] <= 100)):
        return recu[12], recu[15]
    return None


def signe(recu):
    """Message que le casque envoie de lui-même, quel qu'il soit : il est allumé."""
    return len(recu) > 13 and recu[:4] == b"\x02\x0ePI" and recu[13] == 2


def ecouter(ids, dire, continuer, ouvrir=hid.ouvrir):
    """Appelle dire(niveau=…), dire(charge=…) ou, pour tout autre message spontané, dire(). N'envoie jamais rien."""
    if ids not in MODELES:
        raise ValueError("Modèle inconnu")
    with ouvrir(*ids, _PAGE, _TAILLE, ecoute=True) as canal:
        while continuer():
            recu = canal.recevoir(1)
            a = None if recu is None else annonce(recu)
            if a:
                dire(**({"niveau": a[1]} if a[0] == NIVEAU else {"charge": a[1] != 0}))
            elif recu and signe(recu):
                dire()


def _demander_tout(canal):
    """Les deux lectures. None : aucune réponse, ni à l'une ni à l'autre."""
    niveau = hid.demander(canal, MESSAGES[NIVEAU], lambda r: valeur(r, NIVEAU))
    charge = hid.demander(canal, MESSAGES[CHARGE], lambda r: valeur(r, CHARGE), essais=1 if niveau is None else 3)
    if niveau is None and charge is None:
        return None
    if niveau is None or niveau > 100:
        raise OSError("Le casque répond, mais sans niveau valable")
    return Mesure(niveau, charge_ratee=True) if charge is None else Mesure(niveau, charge != 0)


def lire(ids, ouvrir=hid.ouvrir):
    """None seulement si les deux lectures restent sans réponse."""
    if ids not in MODELES:
        raise ValueError("Modèle inconnu")
    with ouvrir(*ids, _PAGE, _TAILLE) as canal:
        return _demander_tout(canal)


def activer(ids, engager, ouvrir=hid.ouvrir):
    """Les deux lectures ; si aucune ne répond et si engager() est vrai, le mode distant deux fois, puis elles encore."""
    if ids not in ACTIVABLES:
        raise ValueError("Modèle inconnu")
    with ouvrir(*ids, _PAGE, _TAILLE) as canal:
        mesure = _demander_tout(canal)
        if mesure is not None or not engager():
            return mesure
        canal.envoyer(ACTIVATION)
        time.sleep(_ECART)
        canal.envoyer(ACTIVATION)
        time.sleep(_ECART)
        return _demander_tout(canal)


def synapse_ouvert(lister=lambda: [p.info["name"] for p in psutil.process_iter(["name"])]):
    """Synapse envoie déjà ce message. Dans le doute, vrai : rien n'est envoyé."""
    try:
        return any(m in (n or "").lower() for n in lister() for m in _SYNAPSE)
    except (OSError, psutil.Error):
        return True
