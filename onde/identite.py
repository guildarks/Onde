"""Nom, éditeur, licence et adresse des mises à jour : tout vient de identite.json, le seul fichier à modifier.

Une adresse ou une clé vide coupe les mises à jour. Le dossier des réglages, les noms internes et les fichiers écrits
chez Equalizer APO gardent « Onde » : les changer ferait perdre les réglages de ceux qui l'ont déjà.
"""
import json
import re
import shutil
import tempfile
from pathlib import Path

_D = json.loads((Path(__file__).parent / "identite.json").read_text("utf-8"))
NOM, EDITEUR, LICENCE = _D["nom"], _D["editeur"], _D["licence"]
CODE_SOURCE, MISES_A_JOUR, CLE_PUBLIQUE = _D["code_source"], _D["mises_a_jour"], _D["cle_publique"]

_ELISION = re.compile(r"\b(d|qu|D|Qu)(?:'|’|&#39;)Onde\b")
_MOT = re.compile(r"\bOnde\b(?!-| Titre| Texte|\\|/)")


_FINES = re.compile(r"(?<=\S) (?=[:;?!»]|%(?!\w))|(?<=«) |(?<=[\d}]) (?=(?:dB|Hz|kHz|Mo|ms|s|secondes|minutes|bandes|h)\b(?!['’]))")


def espaces(texte):
    """Espaces insécables du français : un deux-points ou un « dB » ne passe jamais seul à la ligne."""
    return _FINES.sub("\u00a0", texte)


def nommer(texte, nom=NOM):
    """Texte à afficher : nom choisi et espaces insécables."""
    return espaces(renommer(texte, nom))


def renommer(texte, nom=NOM):
    """Remplace « Onde » par le nom choisi, élision comprise : « d'Onde » devient « de Marée »."""
    if nom == "Onde":
        return texte
    if nom[0].lower() not in "aeiouyhàâéèêëîïôûœ":
        texte = _ELISION.sub(lambda m: m.group(1) + "e " + nom, texte)
    return _MOT.sub(lambda m: nom, texte)


def page(originale, nom=NOM):
    """La page à ouvrir : l'originale, ou une copie temporaire (polices comprises) portant le nouveau nom."""
    if nom == "Onde":
        return originale
    dossier = Path(tempfile.gettempdir()) / "Onde-page"
    shutil.copytree(originale.parent, dossier, dirs_exist_ok=True)
    copie = dossier / originale.name
    copie.write_text(renommer(originale.read_text("utf-8"), nom), "utf-8")
    return copie
