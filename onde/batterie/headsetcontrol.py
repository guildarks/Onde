"""HeadsetControl (Sapd, GPL-3.0), programme séparé lancé tel quel pour lire la batterie des casques qu'il connaît.

Rien n'en est recopié ici, et Onde n'est pas livré avec. Il est téléchargé depuis son dépôt officiel seulement quand
l'utilisateur l'accepte. Version, taille et empreinte sont fixées ici : il n'est jamais mis à jour tout seul.

Sortie ordinaire, jamais « -o json » : ce format lit aussi l'égaliseur, le micro et le volume du casque (main.cpp,
enableExtendedInfoRequests). Avec -d, seul ce modèle est ouvert (discoverDevices).
"""
import contextlib
import hashlib
import re
import subprocess
import urllib.request

from .. import reglages, telechargement
from . import catalogue
from .modele import Mesure

VERSION = "4.4.0"
DEPOT = "https://github.com/Sapd/HeadsetControl"
ADRESSE = f"{DEPOT}/releases/download/{VERSION}/headsetcontrol-windows-x86_64.exe"
TAILLE = 1508864
EMPREINTE = "7655c4f43206a7e53891e86134d5f5b54009c00ec98fd6d6d7095ed218399c96"  # SHA-256, donnée par GitHub
FICHIER = reglages.DOSSIER / "headsetcontrol" / f"headsetcontrol-{VERSION}.exe"

# Leur lecture n'est pas une simple lecture (relu dans les sources de la 4.4.0) : signal de présence (Corsair),
# nom et numéro de série (Jabra), session ouverte avec la clé (Poly). Jamais un casque Razer : Onde lit le sien lui-même.
MARQUES_EXCLUES = {0x1532, 0x0B0E, 0x047F}
EXCLUS = {(0x1B1C, 0x2A08), (0x1B1C, 0x2A02), (0x1B1C, 0x0A97)}
# Liste livrée seulement : un ajout de l'utilisateur ne peut pas étendre cette méthode.
MODELES = frozenset(ids for ids, m in catalogue.lire(catalogue.FICHIER).items()
                    if m.methode == "headsetcontrol" and ids[0] not in MARQUES_EXCLUES and ids not in EXCLUS)


ProgrammeRefuse = telechargement.Refuse


def installe():
    return FICHIER.is_file()


def infos(ids=None):
    """Ce que l'utilisateur voit avant d'accepter."""
    return {"nom": "HeadsetControl", "version": VERSION, "depot": DEPOT, "licence": "GPL-3.0", "taille": TAILLE,
            "empreinte": EMPREINTE, "installe": installe(), "commande": ids and " ".join(["headsetcontrol", *_options(ids)])}


def telecharger(ouvrir=urllib.request.urlopen, duree=120):
    """Télécharge la version prévue. Un fichier différent est supprimé, jamais lancé."""
    telechargement.telecharger(ADRESSE, FICHIER, TAILLE, EMPREINTE, ouvrir, duree)


def supprimer():
    FICHIER.unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        FICHIER.parent.rmdir()  # seulement s'il est vide


def lire(ids, lancer=subprocess.run):
    if ids not in MODELES:
        raise ValueError("Modèle inconnu")
    with FICHIER.open("rb") as f:  # gardé ouvert : Windows refuse alors de le remplacer entre le contrôle et le lancement
        if hashlib.file_digest(f, "sha256").hexdigest() == EMPREINTE:
            r = lancer([str(FICHIER), *_options(ids)], capture_output=True, stdin=subprocess.DEVNULL, timeout=20,
                       cwd=FICHIER.parent, creationflags=subprocess.CREATE_NO_WINDOW)
            return comprendre(r.stdout.decode("utf-8", "replace"), ids)
    FICHIER.unlink(missing_ok=True)
    raise ProgrammeRefuse("HeadsetControl a été modifié sur ce PC. Il a été supprimé, rien n'a été lancé.")


def comprendre(texte, ids):
    """Mesure tirée de la sortie ordinaire, ou None (casque éteint, ou en charge sans niveau)."""
    if f"[0x{ids[0]:04x}:0x{ids[1]:04x}]" not in texte:
        return None
    etat = re.search(r"^\s*Status: (BATTERY_AVAILABLE|BATTERY_CHARGING)\s*$", texte, re.M)
    niveau = re.search(r"^\s*Level: (\d{1,3})%\s*$", texte, re.M)
    if not etat or not niveau or int(niveau[1]) > 100:
        return None
    # « AVAILABLE » ne prouve pas l'absence de charge : certains casques ne la disent jamais.
    return Mesure(int(niveau[1]), True if etat[1] == "BATTERY_CHARGING" else None)


def _options(ids):
    return ["-d", f"{ids[0]:04x}:{ids[1]:04x}", "-b"]
