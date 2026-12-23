"""Téléchargement d'un fichier dont la taille et l'empreinte SHA-256 sont connues d'avance."""
import contextlib
import ctypes
import hashlib
import http.client
import os
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path


class Refuse(Exception):
    """Le message est destiné à l'utilisateur."""


def telecharger(adresse, cible, taille, empreinte_attendue, ouvrir=urllib.request.urlopen, duree=120, avancer=lambda part: None):
    """Télécharge vers cible. Un fichier différent est supprimé. avancer(0 à 1) suit la réception."""
    cible = Path(cible)
    cible.parent.mkdir(parents=True, exist_ok=True)
    partiel, fin = cible.with_suffix(".partiel"), time.monotonic() + duree
    try:
        with ouvrir(adresse, timeout=15) as reponse, partiel.open("wb") as f:
            recu = 0
            while morceau := reponse.read(65536):
                recu += len(morceau)
                if recu > taille or time.monotonic() > fin:
                    break
                f.write(morceau)
                avancer(recu / taille)
        if time.monotonic() > fin:
            raise Refuse("Le téléchargement est trop lent. Réessaie plus tard.")
        if empreinte(partiel) != empreinte_attendue:
            raise Refuse("Le fichier reçu n'est pas celui attendu. Il a été supprimé, rien n'a été lancé.")
        os.replace(partiel, cible)
    except (OSError, http.client.HTTPException) as e:  # URLError et délais compris
        raise Refuse("Le téléchargement a échoué. Vérifie ta connexion à Internet, puis réessaie.") from e
    finally:
        with contextlib.suppress(OSError):
            partiel.unlink()


def empreinte(fichier):
    with Path(fichier).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


_k = ctypes.WinDLL("kernel32", use_last_error=True)
_k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k.CreateFileW.restype = wintypes.HANDLE
_k.CloseHandle.argtypes = [wintypes.HANDLE]


@contextlib.contextmanager
def verrouille(fichier, empreinte_attendue):
    """Contrôle le fichier, puis empêche tout programme de le changer jusqu'à la fin du bloc, le temps de le lancer."""
    # Lecture partagée seulement : ni écriture, ni remplacement, ni suppression par un autre.
    h = _k.CreateFileW(str(fichier), 0x80000000, 1, None, 3, 0, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise Refuse("Le fichier est introuvable ou utilisé par un autre programme.")
    try:
        if empreinte(fichier) != empreinte_attendue:
            raise Refuse("Ce fichier n'est pas celui attendu. Rien n'a été lancé.")
        yield
    finally:
        _k.CloseHandle(h)
