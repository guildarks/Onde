"""Installeur officiel d'Equalizer APO (GPL-2.0-or-later), téléchargé chez son auteur et jamais livré avec Onde.

Version, taille et empreinte sont fixées ici. Empreinte recalculée le 23/12/2026 sur le fichier de SourceForge, par deux
miroirs, et identique à celle du paquet Chocolatey 1.4.2. SourceForge n'en affiche pas et le fichier n'est pas signé.
"""
import os
import platform
import shutil
import winreg
from pathlib import Path

from . import reglages, telechargement
from .telechargement import Refuse

VERSION = "1.4.2"
NOM = f"EqualizerAPO-x64-{VERSION}.exe"
SITE = "https://sourceforge.net/projects/equalizerapo/"
PAGE = f"{SITE}files/{VERSION}/"
ADRESSE = f"{PAGE}{NOM}/download"
TAILLE = 11980366
EMPREINTE = "7403be7427bbe1936a40dded082829b6e217fc4f5990fee5cba501f0ae055afa"
FICHIER = reglages.DOSSIER / "equalizer-apo" / NOM


def infos():
    """Ce que l'utilisateur voit avant d'accepter."""
    return {"nom": "Equalizer APO", "auteur": "Jonas Thedering", "version": VERSION, "licence": "GPL-2.0-or-later", "site": SITE,
            "page": PAGE, "sources": f"{PAGE}EqualizerAPO-src-{VERSION}.zip/download", "fichier": NOM, "taille": TAILLE,
            "empreinte": EMPREINTE, "possible": compatible()}


def compatible(machine=platform.machine):
    return machine().upper() in ("AMD64", "X86_64")


def telecharger(**options):
    if not compatible():
        raise Refuse("Cette version d'Equalizer APO demande un PC x64.")
    if not pret():
        telechargement.telecharger(ADRESSE, FICHIER, TAILLE, EMPREINTE, **options)
    return FICHIER


def choisir(chemin):
    """Fichier téléchargé à la main : même contrôle. L'original de l'utilisateur n'est jamais supprimé ni déplacé."""
    try:
        bon = Path(chemin).stat().st_size == TAILLE and telechargement.empreinte(chemin) == EMPREINTE
    except OSError as e:
        raise Refuse("Ce fichier est illisible.") from e
    if not bon:
        raise Refuse(f"Ce n'est pas {NOM}, la version prévue. Rien n'a été lancé.")
    if Path(chemin).resolve() != FICHIER.resolve():
        FICHIER.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(chemin, FICHIER)
    return FICHIER


def pret():
    try:
        return telechargement.empreinte(FICHIER) == EMPREINTE
    except OSError:
        return False


def _operations():
    """Ce que Windows fera au prochain démarrage : [chemin, destination, chemin, destination…], destination vide pour effacer."""
    lues = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as c:
        for nom in ("PendingFileRenameOperations", "PendingFileRenameOperations2"):
            try:
                lues += winreg.QueryValueEx(c, nom)[0] or []
            except FileNotFoundError:
                pass
    return lues


def effacements(operations=_operations, dossier=None):
    """Noms (en minuscules) des fichiers d'Equalizer APO que Windows effacera ou remplacera au prochain démarrage.

    Installer par-dessus avant ce démarrage lui ferait perdre ses nouveaux fichiers. Lecture seule : rien n'est annulé.
    """
    ici = Path(os.path.normcase(dossier or Path(os.environ.get("ProgramW6432") or os.environ["ProgramFiles"]) / "EqualizerAPO"))
    chemins = [Path(os.path.normcase(o[o.index("\\??\\") + 4:])) for o in operations() if "\\??\\" in o]
    return {c.name for c in chemins if c == ici or ici in c.parents}


def supprimer():
    """Après l'installation, l'installeur ne sert plus."""
    FICHIER.unlink(missing_ok=True)
    try:
        FICHIER.parent.rmdir()  # seulement s'il est vide
    except OSError:
        pass
