"""Trouve Equalizer APO et y branche onde.txt.

Toutes les fonctions reçoivent le dossier de config : les tests travaillent
dans un dossier temporaire, jamais dans la vraie installation.
"""
import codecs
import os
import re
import time
import winreg
from pathlib import Path

FICHIER_ONDE = "onde.txt"
FICHIER_MICRO = "onde-micro.txt"
# Une ligne entière, fin de ligne comprise. En octets : config.txt peut être en ANSI.
_INCLUDE = {f: re.compile(rb"^[ \t]*Include[ \t]*:[ \t]*(?i:%s)[ \t]*(?:\r?\n|\r?\Z)" % re.escape(f.encode()), re.M)
            for f in (FICHIER_ONDE, FICHIER_MICRO)}
# config.txt livré avec Equalizer APO. Sa ligne GraphicEQ est plate, donc sans effet.
_USINE = re.compile(
    rb"^[ \t]*(?:Preamp[ \t]*:[ \t]*-6(?:[.,]0+)?[ \t]*dB|Include[ \t]*:[ \t]*(?i:example\.txt))"
    rb"[ \t]*(?=\r?\n|\r?\Z)", re.M)
_USINE_ENTIERE = (b"Preamp: -6 dB\nInclude: example.txt\nGraphicEQ: 25 0; 40 0; 63 0; 100 0; 160 0; 250 0; 400 0; 630 0; "
                  b"1000 0; 1600 0; 2500 0; 4000 0; 6300 0; 10000 0; 16000 0")  # Equalizer APO 1.4.2
_MARQUE = b"# [Onde] "
_MARQUE_EN_TETE = re.compile(rb"^# \[Onde\] ", re.M)


class ApoIntrouvable(Exception):
    """Le message est destiné à l'utilisateur."""


def _lire_registre(valeur="ConfigPath"):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as cle:
            return winreg.QueryValueEx(cle, valeur)[0]
    except FileNotFoundError:
        return None


def selecteur(lire_registre=_lire_registre):
    """DeviceSelector.exe, où l'utilisateur coche les appareils qu'Equalizer APO doit traiter."""
    dossier = lire_registre("InstallPath")
    chemin = dossier and Path(dossier) / "DeviceSelector.exe"
    if not chemin or not chemin.is_file():
        raise ApoIntrouvable("DeviceSelector est introuvable. Réinstalle Equalizer APO.")
    return chemin


def dossier_config(lire_registre=_lire_registre):
    chemin = lire_registre()
    if not chemin:
        raise ApoIntrouvable(
            "Equalizer APO n'est pas installé. Installe-le, coche ta sortie audio, "
            "puis redémarre le PC."
        )
    dossier = Path(chemin)
    if not dossier.is_dir():
        raise ApoIntrouvable(
            f"Equalizer APO est inscrit dans Windows, mais son dossier a disparu ({dossier}). "
            "Réinstalle-le, coche ta sortie audio, puis redémarre le PC."
        )
    return dossier


def _ecrire_sur_disque(f, donnees):
    """Force l'écriture : une coupure de courant ne doit pas laisser un fichier vide."""
    f.write(donnees)
    f.flush()
    os.fsync(f.fileno())


def ecrire_atomique(cible, donnees, delai=1.0):
    """Remplace cible d'un coup. Réessaie pendant delai secondes si elle est en cours de lecture."""
    cible = Path(cible).resolve()  # suit un lien symbolique au lieu de le remplacer
    temporaire = cible.with_name(cible.name + ".onde-tmp")
    fin = time.monotonic() + delai
    try:
        with temporaire.open("wb") as f:
            _ecrire_sur_disque(f, donnees)
        while True:
            try:
                os.replace(temporaire, cible)
                return
            except PermissionError:
                if time.monotonic() >= fin:
                    raise
                time.sleep(0.01)
    finally:
        temporaire.unlink(missing_ok=True)


def ecrire_onde(dossier, texte, fichier=FICHIER_ONDE):
    ecrire_atomique(Path(dossier) / fichier, texte.replace("\n", "\r\n").encode("utf-8"))


def include_present(dossier, fichier=FICHIER_ONDE):
    return _INCLUDE[fichier].search(_lire_config(dossier) or b"") is not None


def ajouter_include(dossier, fichier=FICHIER_ONDE):
    """Branche onde.txt, ou onde-micro.txt, dans config.txt, après sauvegarde. Rend False si c'était déjà fait."""
    contenu = _lire_config(dossier)
    if contenu is not None and _INCLUDE[fichier].search(contenu):
        return False
    if contenu is not None:
        _sauvegarder(dossier, contenu)
    contenu = contenu or b""

    fin_de_ligne = b"\n" if b"\n" in contenu and b"\r\n" not in contenu else b"\r\n"
    # En tête : plus bas, un « Device: », « Channel: » ou « If: » existant s'appliquerait
    # aussi à Onde. Avec un BOM, Equalizer APO ignore la première ligne : on passe après.
    avant, apres = b"", contenu
    if contenu.startswith(codecs.BOM_UTF8):
        avant, saut, apres = contenu.partition(b"\n")
        avant += saut or fin_de_ligne
    ecrire_atomique(_config(dossier), avant + b"Include: " + fichier.encode() + fin_de_ligne + apres)
    return True


def retirer_include(dossier, fichier=FICHIER_ONDE):
    """Débranche ce fichier et laisse le reste intact. Rend False s'il n'y avait rien à retirer."""
    return _remplacer(dossier, _INCLUDE[fichier], b"")


def _config(dossier):
    return Path(dossier) / "config.txt"


def _lire_config(dossier):
    try:
        contenu = _config(dossier).read_bytes()
    except FileNotFoundError:
        return None
    if contenu.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        raise ValueError("config.txt est en UTF-16, qu'Equalizer APO ne sait pas lire. "
                         "Enregistre-le en UTF-8.")
    return contenu


def _sauvegarder(dossier, contenu):
    """Copie config.txt sans jamais écraser une sauvegarde plus ancienne."""
    n = 1
    while True:
        copie = Path(dossier) / f"config.txt.onde-sauvegarde-{n}"
        try:
            with copie.open("xb") as f:
                _ecrire_sur_disque(f, contenu)
            return
        except FileExistsError:
            if copie.read_bytes() == contenu:
                return
            n += 1

def lignes_usine(dossier):
    """Lignes d'usine encore actives : elles s'ajouteraient au réglage d'Onde."""
    return [m.decode("ascii").strip() for m in _USINE.findall(_lire_config(dossier) or b"")]


def usine_commentee(dossier):
    return _MARQUE_EN_TETE.search(_lire_config(dossier) or b"") is not None


def commenter_usine(dossier):
    """Met les lignes d'usine en commentaire, après sauvegarde."""
    return _remplacer(dossier, _USINE, lambda m: _MARQUE + m.group())


def remettre_usine(dossier):
    """Annule commenter_usine à l'octet près."""
    return _remplacer(dossier, _MARQUE_EN_TETE, b"")


def _remplacer(dossier, motif, remplacement):
    """Modifie config.txt après sauvegarde. Rend False s'il n'y avait rien à changer."""
    contenu = _lire_config(dossier)
    if contenu is None or not motif.search(contenu):
        return False
    _sauvegarder(dossier, contenu)
    ecrire_atomique(_config(dossier), motif.sub(remplacement, contenu))
    return True


# --- réglages personnels déjà présents dans config.txt

_PAUSE = b"# [Onde pause] "
_PAUSE_EN_TETE = re.compile(rb"^# \[Onde pause\] ", re.M)
_ACTIVE = re.compile(rb"^(?![ \t]*#)(?=[^\r\n]*:)[^\r\n]*[^\s][^\r\n]*(?=\r?\n|\r?\Z)", re.M)
_PLATE = re.compile(rb"^[ \t]*GraphicEQ[ \t]*:(?:[ \t]*\d+(?:\.\d+)?[ \t]+-?0(?:\.0+)?[ \t]*;?)+[ \t]*$")


def _a_l_utilisateur(ligne):
    return not any(m.match(ligne) for m in _INCLUDE.values()) and not _PLATE.match(ligne)


def lignes_actives(dossier):
    """Lignes de config.txt qui agissent sur le son sans venir d'Onde, réglage d'usine compris."""
    lignes = [l for l in _ACTIVE.findall(_lire_config(dossier) or b"") if _a_l_utilisateur(l)]
    return [l.decode("utf-8", "replace").strip().lstrip("\ufeff") for l in lignes]


def en_pause(dossier):
    return _PAUSE_EN_TETE.search(_lire_config(dossier) or b"") is not None


def config_d_usine(dossier):
    """config.txt exactement comme Equalizer APO le livre, sans compter ce qu'Onde y a ajouté. La moindre autre différence : non."""
    contenu = _lire_config(dossier) or b""
    for motif in (*_INCLUDE.values(), _MARQUE_EN_TETE, _PAUSE_EN_TETE):
        contenu = motif.sub(b"", contenu)
    return contenu.replace(b"\r\n", b"\n").rstrip(b"\n") == _USINE_ENTIERE


def mettre_en_pause(dossier):
    """Met ces lignes en commentaire, après sauvegarde. remettre_en_service les rend à l'octet près."""
    if not lignes_actives(dossier):
        return False
    return _remplacer(dossier, _ACTIVE, lambda m: (_PAUSE if _a_l_utilisateur(m.group()) else b"") + m.group())


def remettre_en_service(dossier):
    return _remplacer(dossier, _PAUSE_EN_TETE, b"")
