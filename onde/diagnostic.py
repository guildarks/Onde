"""« Copier le diagnostic » : de quoi comprendre une panne. Ni nom d'appareil (il peut contenir un prénom), ni nom d'appli, ni chemin."""
import platform
import sys
import winreg

from . import __version__, identite, sorties
from . import installation_apo as apo

def version_apo():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\EqualizerAPO", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as c:
            return winreg.QueryValueEx(c, "DisplayVersion")[0]
    except OSError:
        return "absent"


def rediger(dossier, appareils, assistant, version=version_apo):
    """dossier : config d'Equalizer APO, ou None. appareils : sorties.appareils_par_defaut()."""
    oui = lambda x: "oui" if x else "non"
    lignes = [f"{identite.NOM} {__version__} ({'exe' if getattr(sys, 'frozen', False) else 'Python ' + platform.python_version()})",
              f"Windows {platform.version()}, {platform.machine()}", f"Equalizer APO : {version()}"]
    for famille, nom in (("Render", "Sortie"), ("Capture", "Micro")):
        a = appareils.get(famille)
        lignes.append(f"{nom} par défaut : " + (f"Equalizer APO {'actif' if a['apo'] else 'inactif'}, mode {a['effets']}" if a else "aucun"))
    if dossier:
        lignes += [f"Branché : casque {oui(apo.include_present(dossier))}, micro {oui(apo.include_present(dossier, apo.FICHIER_MICRO))}",
                   f"Autres lignes actives dans config.txt : {len(apo.lignes_actives(dossier))}, en pause : {oui(apo.en_pause(dossier))}"]
    return "\n".join([*lignes, f"Étape de l'installation : {assistant}"])
