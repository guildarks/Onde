"""« Chercher mes jeux 7.1 » : trouve sur ce PC les jeux connus pour envoyer du 7.1.

Seulement quand l'utilisateur clique. Lit des noms de fichiers, n'ouvre aucun jeu, n'écrit rien. Le résultat reste en mémoire :
ni sur le disque, ni dans le journal, ni dans « Copier le diagnostic ».
"""
import contextlib
import ctypes
import json
import os
import re
import string
import threading
import winreg
from pathlib import Path

from .jeux71 import JEUX

SAUTES = {"$recycle.bin", "system volume information", "windowsapps"}
_DESINSTALLER = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"


def _cles(racine, chemin):
    """Les sous-clés de cette clé du registre, ouvertes l'une après l'autre."""
    with contextlib.suppress(OSError), winreg.OpenKey(racine, chemin) as c:
        for i in range(winreg.QueryInfoKey(c)[0]):
            with contextlib.suppress(OSError), winreg.OpenKey(c, winreg.EnumKey(c, i)) as s:
                yield s


def _valeur(cle, nom):
    with contextlib.suppress(OSError):
        v = winreg.QueryValueEx(cle, nom)[0]
        return v if isinstance(v, str) else ""
    return ""


def _steam():
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as c:
        steam = Path(_valeur(c, "SteamPath"))
        texte = (steam / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace")
        return [str(Path(d) / "steamapps/common") for d in [steam, *(p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', texte))]]
    return []


def _epic():
    trouves = []
    for f in Path(os.environ.get("ProgramData", r"C:\ProgramData"), r"Epic\EpicGamesLauncher\Data\Manifests").glob("*.item"):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            trouves.append(json.loads(f.read_text("utf-8")).get("InstallLocation"))
    return trouves


def _disques():
    return [f"{l}:\\" for l in string.ascii_uppercase if ctypes.windll.kernel32.GetDriveTypeW(f"{l}:\\") == 3]  # DRIVE_FIXED


def dossiers_des_lanceurs():
    """Steam, Epic, GOG, Ubisoft et Xbox, puis les programmes installés : Battle.net et EA y notent leurs jeux."""
    hklm, hkcu = winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER
    trouves = _steam() + _epic() + [d + "XboxGames" for d in _disques()]
    trouves += [_valeur(c, "path") for c in _cles(hklm, r"SOFTWARE\WOW6432Node\GOG.com\Games")]
    trouves += [_valeur(c, "InstallDir") for c in _cles(hklm, r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs")]
    for racine, chemin in ((hklm, _DESINSTALLER), (hklm, _DESINSTALLER.replace("SOFTWARE", r"SOFTWARE\WOW6432Node")), (hkcu, _DESINSTALLER)):
        trouves += [_valeur(c, "InstallLocation") for c in _cles(racine, chemin)]
    return trier(trouves)


def trier(chemins):
    """Sans doublon, ni dossier contenu dans un autre, ni dossier trop général : « C:\\Program Files » prendrait tout."""
    generaux = {os.path.normcase(os.environ.get(v, "")) for v in ("ProgramFiles", "ProgramFiles(x86)", "SystemRoot", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "ProgramData")}
    propres = {}
    for c in chemins:
        c = os.path.normpath(c.strip().strip('"')) if isinstance(c, str) and c.strip(' "') else ""
        if os.path.isabs(c) and not c.startswith("\\\\") and os.path.dirname(c) != c and os.path.normcase(c) not in generaux:
            propres.setdefault(os.path.normcase(c), c)
    gardes, windows = [], os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")) + os.sep
    for n in sorted(propres):
        if not n.startswith(windows) and not any(n.startswith(g + os.sep) for g in gardes):
            gardes.append(n)
    return [propres[n] for n in gardes]


class Scanner:
    """Un seul scan à la fois, dans son fil. Arrêter répond tout de suite, même si Windows bloque sur un disque absent."""

    def __init__(self, lanceurs=dossiers_des_lanceurs):
        self._lanceurs, self._verrou = lanceurs, threading.Lock()
        self._stop, self._etat = threading.Event(), {"en_cours": False, "vus": 0, "refuses": 0, "jeux": [], "fin": ""}

    def etat(self):
        with self._verrou:
            return self._etat | {"jeux": [dict(j) for j in self._etat["jeux"]]}

    def lancer(self, dossier=None):
        """dossier : celui que l'utilisateur a choisi. None : ceux des lanceurs."""
        self.arreter()
        with self._verrou:
            self._stop, self._etat = threading.Event(), {"en_cours": True, "vus": 0, "refuses": 0, "jeux": [], "fin": ""}
            threading.Thread(target=self._chercher, args=(dossier, self._stop, self._etat), name="scanner", daemon=True).start()

    def arreter(self):
        with self._verrou:
            self._stop.set()
            if self._etat["en_cours"]:
                self._etat |= {"en_cours": False, "fin": "arrete"}

    def _chercher(self, dossier, stop, etat):
        """etat et stop sont ceux de ce scan : un scan remplacé n'écrit plus dans le suivant."""
        fin = "echec"
        try:
            racines = [dossier] if dossier else [r for r in self._lanceurs() if os.path.isdir(r)]  # un jeu désinstallé laisse parfois son adresse
            ouverts = [self._parcourir(r, stop, etat) for r in racines]
            fin = "illisible" if dossier and not ouverts[0] else "fini"
        except Exception:  # rien dans le journal : le message contiendrait un chemin
            pass
        with self._verrou:
            if not stop.is_set():
                etat |= {"en_cours": False, "fin": fin}

    def _parcourir(self, racine, stop, etat):
        """Rend False si ce dossier ne s'ouvre pas. Les liens sont sautés : ils peuvent tourner en rond, ou mener sur Internet."""
        a_voir, lu = [racine], False
        while a_voir and not stop.is_set():
            d, trouves, refus = a_voir.pop(), [], 0
            try:
                with os.scandir(d) as entrees:
                    lu = True
                    for e in entrees:
                        if stop.is_set():
                            break
                        nom = e.name.lower()
                        if nom in JEUX:
                            trouves.append(nom)
                        elif nom not in SAUTES and e.is_dir(follow_symlinks=False) and not e.stat(follow_symlinks=False).st_file_attributes & 0x400:  # REPARSE_POINT
                            a_voir.append(e.path)
            except OSError:
                refus = 1
            with self._verrou:
                if stop.is_set():
                    break
                etat["vus"] += 1
                etat["refuses"] += refus
                for exe in trouves:
                    if all(j["exe"] != exe for j in etat["jeux"]):
                        etat["jeux"].append({"exe": exe, "nom": JEUX[exe], "dossier": d})
        return lu
