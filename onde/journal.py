"""Petit journal d'Onde, dans ses réglages : quand il s'ouvre, ce qui échoue, et l'état de la batterie.

Il reste sur ce PC : Onde ne l'envoie nulle part, et il n'est jamais dans « Copier le diagnostic ». Les erreurs de Windows citent parfois un
chemin : il est masqué, avec le nom de l'utilisateur, celui du PC et les identifiants d'appareils. 200 Ko au plus, plus l'ancien. « Tout supprimer » l'efface avec les réglages."""
import logging
import os
import re
import time
from logging.handlers import RotatingFileHandler

import psutil

from . import __version__, reglages

FICHIER = "journal.txt"


_CHEMIN = re.compile(r"""(?<!\w)(?:[a-z]:[\\/]|\\\\)[^"'<>|\n]*""", re.I)
_IDENTIFIANT = re.compile(r"\{[0-9a-f.]+\}(?:\.\{[0-9a-f-]+\})?|\{[0-9a-f-]{36}\}|\bS-1-[\d-]+", re.I)


class _Discret(logging.Formatter):
    def format(self, record):
        t = _IDENTIFIANT.sub("<identifiant>", _CHEMIN.sub("<chemin>", super().format(record)))
        for nom in {os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME")} - {None, ""}:
            t = re.sub(rf"(?<!\w){re.escape(nom)}(?!\w)", "<nom>", t, flags=re.I)
        return t


def ouvrir(dossier=None):
    """Un journal impossible à écrire n'empêche pas Onde de s'ouvrir."""
    racine = logging.getLogger("onde")
    if any(isinstance(h, RotatingFileHandler) for h in racine.handlers):
        return
    try:
        dossier = dossier or reglages.DOSSIER
        dossier.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(dossier / FICHIER, maxBytes=200_000, backupCount=1, encoding="utf-8", delay=True)
    except OSError:
        return
    h.setFormatter(_Discret("%(asctime)s %(levelname)s %(name)s : %(message)s"))
    racine.addHandler(h)
    racine.setLevel(logging.INFO)
    maintenant = time.time()
    racine.info("Onde %s : programme lancé il y a %.1f s, Windows démarré depuis %d s", __version__, maintenant - psutil.Process().create_time(), maintenant - psutil.boot_time())
