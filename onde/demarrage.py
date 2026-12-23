"""Lancement avec Windows : une valeur « Onde » dans la clé Run de l'utilisateur, absente par défaut."""
import sys
import winreg
from pathlib import Path

CLE, NOM = r"Software\Microsoft\Windows\CurrentVersion\Run", "Onde"


# Windows y note les programmes coupés dans le Gestionnaire des tâches : premier octet impair.
APPROUVES = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


def commande():
    if getattr(sys, "frozen", False):  # Onde.exe
        return f'"{sys.executable}" --cache'
    return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{Path(__file__).parents[1] / "lancer.pyw"}" --cache'


def _coupe(approuves):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, approuves) as c:
            return bool(winreg.QueryValueEx(c, NOM)[0][0] & 1)
    except (FileNotFoundError, IndexError, TypeError):
        return False


def actif(cle=CLE, approuves=APPROUVES):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle) as c:
            return winreg.QueryValueEx(c, NOM)[0] == commande() and not _coupe(approuves)
    except FileNotFoundError:
        return False


def reprendre(cle=CLE):
    """Lancement déjà demandé, mais par un autre Onde (version Python, ou .exe déplacé) : utiliser celui-ci."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as c:
            if winreg.QueryValueEx(c, NOM)[0] != commande():
                winreg.SetValueEx(c, NOM, 0, winreg.REG_SZ, commande())
    except FileNotFoundError:
        pass  # jamais demandé : ne rien ajouter


def regler(oui, cle=CLE, approuves=APPROUVES):
    if oui and _coupe(approuves):  # demandé dans Onde : on retire le blocage noté par Windows, pour Onde seulement
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, approuves, 0, winreg.KEY_SET_VALUE) as c:
            winreg.DeleteValue(c, NOM)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cle) as c:
        if oui:
            winreg.SetValueEx(c, NOM, 0, winreg.REG_SZ, commande())
        else:
            try:
                winreg.DeleteValue(c, NOM)
            except FileNotFoundError:
                pass
