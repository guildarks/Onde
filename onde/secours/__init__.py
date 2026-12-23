"""« Rendre le son » : sauvegarde de l'état du son, et fichier à double-cliquer qui le remet même sans Onde.

Tout le travail est dans rendre-le-son.ps1, qui sauve et qui rend : un seul code pour lire le registre.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import comtypes
from comtypes import persist, shelllink

from .. import identite, reglages

SCRIPT = Path(__file__).with_name("rendre-le-son.ps1")
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / r"System32\WindowsPowerShell\v1.0\powershell.exe"
NOM = "Rendre le son"
ICONE = r"%SystemRoot%\System32\mmsys.cpl"  # le haut-parleur de Windows : reste là même sans Onde


def lancer(script, dossier, *arguments, delai=60):
    """(code, texte) du script."""
    r = subprocess.run([str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script),
                        "-Dossier", str(dossier), "-Nom", identite.NOM, *map(str, arguments)],
                       capture_output=True, timeout=delai, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode, (r.stdout + r.stderr).decode("oem", "replace").strip()


def sauver(dossier, sortie=None, micro=None, dossier_reglages=reglages.DOSSIER, racine_essai=None):
    """Sauve l'état du son dans ce dossier, qui doit être neuf, avec une copie du script. Rend la sauvegarde relue.

    sortie, micro : identifiants des appareils. Ne modifie rien d'autre.
    """
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    script = dossier / SCRIPT.name
    shutil.copyfile(SCRIPT, script)
    options = ["-Sauver"]
    for option, valeur in (("-Sortie", sortie), ("-Micro", micro), ("-Reglages", dossier_reglages), ("-RacineEssai", racine_essai)):
        if valeur:
            options += [option, valeur]
    code, texte = lancer(script, dossier, *options)
    if code:
        raise OSError(f"La sauvegarde du son a échoué. {texte}")
    return json.loads((dossier / "sauvegarde.json").read_text("utf-8"))


def ecrire_raccourci(ou, dossier, *options):
    """Écrit « Rendre le son.cmd » dans le dossier « ou ». Rend son chemin."""
    chemin = str(Path(dossier).resolve()).replace("%", "%%")
    fichier = Path(ou) / f"{NOM}.cmd"
    suite = "".join(f" {o}" for o in options)
    fichier.write_bytes("\r\n".join([
        "@echo off", "chcp 65001 >nul", f"title {NOM}",
        rf'"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass'
        rf' -File "{chemin}\{SCRIPT.name}" -Dossier "{chemin}" -Nom "{identite.NOM}"{suite}',
        "set code=%errorlevel%", "echo.", "pause", "exit /b %code%", ""]).encode("utf-8"))
    return fichier


def ecrire_lien(menu, dossier, *options):
    """« Rendre le son » dans le menu Démarrer : un raccourci vers le .cmd rangé avec la sauvegarde. Rend son chemin."""
    cible, menu = ecrire_raccourci(dossier, dossier, *options), Path(menu)
    menu.mkdir(parents=True, exist_ok=True)
    lien = menu / f"{NOM}.lnk"
    comtypes.CoInitialize()
    try:
        l = comtypes.CoCreateInstance(shelllink.ShellLink._reg_clsid_, interface=shelllink.IShellLinkW)
        l.SetPath(str(cible.resolve()))
        l.SetWorkingDirectory(str(cible.parent.resolve()))
        l.SetDescription(identite.nommer("Remet le son d'avant les changements d'Onde"))
        l.SetIconLocation(ICONE, 0)
        l.QueryInterface(persist.IPersistFile).Save(str(lien), True)
        del l
    finally:
        comtypes.CoUninitialize()
    (menu / f"{NOM}.cmd").unlink(missing_ok=True)  # avant la 0.29, le .cmd était dans le menu
    return lien
