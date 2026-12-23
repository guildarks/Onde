"""Fichiers JSON d'Onde, dans %APPDATA%\\Onde."""
import json
import os
from pathlib import Path

from .installation_apo import ecrire_atomique

DOSSIER = Path(os.environ.get("APPDATA", Path.home())) / "Onde"


def lire(fichier):
    """Contenu du fichier, ou None. Un fichier illisible est mis de côté, pas effacé."""
    try:
        return json.loads(fichier.read_bytes())
    except FileNotFoundError:
        return None
    except ValueError:
        os.replace(fichier, fichier.with_name(fichier.name + ".illisible"))
        return None


def ecrire(fichier, donnees):
    fichier.parent.mkdir(parents=True, exist_ok=True)
    ecrire_atomique(fichier, json.dumps(donnees, ensure_ascii=False, indent=1).encode("utf-8"))
