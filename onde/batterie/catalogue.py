"""Liste des casques sans fil connus : casques.json, livré avec Onde, complété par %APPDATA%\\Onde\\casques.json.

Reconnaître un casque n'envoie rien. La liste choisit une méthode de lecture par son nom ; elle ne contient aucune
commande, et une méthode refuse un modèle pour lequel elle n'a pas été écrite.
"""
import functools
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .. import reglages

FICHIER = Path(__file__).with_name("casques.json")
_journal = logging.getLogger(__name__)


@dataclass(frozen=True)
class Modele:
    nom: str
    methode: str
    teste: bool = False  # essayé en vrai avec Onde
    note: str = ""  # montrée à l'utilisateur : pourquoi ce modèle est désactivé


def lire(fichier, sur=False):
    """{(vid, pid): Modele}. « teste » ne compte que dans la liste livrée (sur) : lui seul évite la demande d'accord."""
    try:
        entrees = json.loads(Path(fichier).read_text("utf-8-sig"))["casques"]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as e:
        _journal.warning("Liste de casques illisible (%s) : %s", fichier, e)
        return {}
    liste = {}
    for x in entrees if isinstance(entrees, list) else ():
        try:
            m = re.fullmatch(r"([0-9A-F]{4}):([0-9A-F]{4})", x["usb"].strip(), re.I)
            nom = x["nom"].strip()
            if not m or not nom:
                raise ValueError("usb s'écrit « 1532:0555 », et nom ne peut pas être vide")
            liste[int(m[1], 16), int(m[2], 16)] = Modele(nom, str(x.get("methode", "aucune")), sur and x.get("teste") is True,
                                                             str(x.get("note", "")))
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            _journal.warning("Casque ignoré dans %s : %r (%s)", fichier, x, e)
    return liste


def assembler(livree, ajoutee):
    """La liste ajoutée passe avant, sauf pour un modèle testé."""
    return {**livree, **{ids: m for ids, m in ajoutee.items() if ids not in livree or not livree[ids].teste}}


@functools.cache
def liste():
    return assembler(lire(FICHIER, sur=True), lire(reglages.DOSSIER / "casques.json"))
