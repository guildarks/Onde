"""« Corriger mon casque » : une correction mesurée par modèle, choisie par l'utilisateur et liée à une sortie de Windows.

Les corrections sont dans corrections/corrections.json (licence à part, voir LICENCE.txt à côté), lu seulement au besoin.
correction.json, dans les réglages d'Onde, garde le choix de chaque sortie. L'utilisateur peut ajouter ses propres casques
dans corrections-perso.json, au même endroit : ce fichier ne fait partie d'aucune version d'Onde.
"""
import difflib
import json
import re
import unicodedata
from pathlib import Path

from . import reglages as fichiers
from .config_apo import Bande

BASE = Path(__file__).with_name("corrections") / "corrections.json"
FREQUENCES = (32, 63, 125, 250, 500, 1000, 2000, 4000, 8000)
LIMITE = 6  # dB
DEPART = 50  # %
RESULTATS = 12
PROCHES = 0.12  # écart de note sous lequel deux modèles se ressemblent


def bandes(gains, k=1):
    """Filtres larges (Q = 1), plus rien au-dessus de 8 kHz : les pics des aigus changent avec la façon de porter le casque."""
    return [Bande("peaking", f, g * k) for f, g in zip(FREQUENCES, gains) if g]


def _mots(texte):
    t = "".join(c for c in unicodedata.normalize("NFKD", str(texte)) if not unicodedata.combining(c)).lower()
    t = re.sub(r"(?<=\d)o+", lambda m: "0" * len(m[0]), t)  # « 6oo »
    # « HD600 », « HD 600 » et « hd-600 » donnent les mêmes mots.
    return re.findall(r"[a-z]+|\d+", t)


def _ressemble(mot, mots):
    note = 0
    for m in mots:
        if m == mot:
            return 1
        if mot.isdigit() and m.isdigit():  # 600 et 650 sont deux casques, pas une faute de frappe
            note = max(note, 0.7 if m.startswith(mot) else 0)
        elif m.startswith(mot):
            note = max(note, 0.9)
        elif len(mot) > 2 and len(m) > 2:
            r = difflib.SequenceMatcher(None, mot, m).ratio()
            note = max(note, r * 0.9 if r >= 0.75 else 0)
    return note


def _lire(fichier):
    """{clé: casque} d'un fichier de corrections ; une ligne abîmée est ignorée."""
    donnees, r = fichiers.lire(fichier), {}
    for l in donnees.get("casques", []) if isinstance(donnees, dict) else []:
        try:
            marque, modele, variante, forme, source, gains, sur, *plus = l
            gains = [float(g) for g in gains]
            if len(gains) != len(FREQUENCES) or not all(abs(g) <= LIMITE for g in gains):
                continue
            plus = plus[0] if plus and isinstance(plus[0], dict) else {}
            c = {"marque": str(marque), "modele": str(modele), "variante": str(variante), "forme": str(forme),
                 "source": str(source), "gains": gains, "sur": sur is True, "k": int(plus.get("k", DEPART)),
                 "usb": str(plus.get("usb", "")).lower(), "lien": str(plus.get("lien", ""))}
        except (TypeError, ValueError):
            continue
        r["|".join((c["marque"], c["modele"], c["variante"]))] = c
    return r


class Corrections:
    def __init__(self, dossier=fichiers.DOSSIER, base=BASE):
        self._fichier, self._perso, self._base = Path(dossier) / "correction.json", Path(dossier) / "corrections-perso.json", Path(base)
        self._liste = None
        lu = fichiers.lire(self._fichier)
        self._choix = {}
        for guid, c in (lu.get("sorties", {}) if isinstance(lu, dict) and isinstance(lu.get("sorties"), dict) else {}).items():
            if isinstance(c, dict) and isinstance(c.get("cle"), str) and isinstance(c.get("k"), (int, float)):
                self._choix[guid] = {"cle": c["cle"], "k": min(100, max(0, c["k"])), "actif": c.get("actif") is True}

    def _casques(self):
        if self._liste is None:
            self._liste = _lire(self._base) | _lire(self._perso)
        return self._liste

    def chercher(self, texte):
        """{"trouves", "proches", "exact"} : proches si plusieurs modèles se ressemblent. Rien n'est jamais choisi à la place de l'utilisateur."""
        demande = _mots(texte)
        if not demande:
            return {"trouves": [], "proches": False, "exact": False}
        notes = []
        for cle, c in self._casques().items():
            mots = _mots(f"{c['marque']} {c['modele']} {c['variante']}")
            points = [_ressemble(m, mots) for m in demande]
            # Un numéro différent est un autre casque : jamais proposé. Un seul mot inconnu est toléré, sur trois au moins.
            if any(m.isdigit() and not p for m, p in zip(demande, points)) or (0 in points and (len(points) < 3 or points.count(0) > 1)):
                continue
            note = sum(points) / len(points)
            if note >= 0.6:
                notes.append((note - 0.01 * abs(len(mots) - len(demande)), cle))
        notes.sort(key=lambda n: (-n[0], n[1].lower()))
        proches = len(notes) > 1 and notes[0][0] - notes[1][0] < PROCHES
        return {"trouves": [self.decrire(cle) for _, cle in notes[:RESULTATS]], "proches": proches,
                "exact": bool(notes) and notes[0][0] > 0.85}

    def decrire(self, cle):
        return {"cle": cle, **{k: v for k, v in self._casques()[cle].items() if k != "usb"}}

    def reconnaitre(self, ids, nom):
        """Clé du casque branché si le modèle est certain : identifiant USB d'une fiche, ou nom exact et une seule fiche."""
        usb = "%04x:%04x" % tuple(ids) if ids else None
        exact = [c for c, d in self._casques().items() if usb and d["usb"] == usb]
        if not exact and nom:
            exact = [c for c, d in self._casques().items() if _mots(f"{d['marque']} {d['modele']}") == _mots(nom)]
        return exact[0] if len(exact) == 1 else None

    def choisir(self, guid, cle):
        """Lie ce modèle à cette sortie, sans l'activer. None : oublie le choix."""
        if cle is None:
            self._choix.pop(guid, None)
        elif cle not in self._casques():
            raise ValueError("Ce casque n'est pas dans la liste.")
        elif self._choix.get(guid, {}).get("cle") != cle:
            self._choix[guid] = {"cle": cle, "k": self._casques()[cle]["k"], "actif": False}
        self._ecrire()

    def regler(self, guid, k=None, actif=None):
        c = self._choix[guid]
        if k is not None:
            c["k"] = min(100, max(0, int(k)))
        if actif is not None:
            c["actif"] = bool(actif)
        self._ecrire()

    def _ecrire(self):
        fichiers.ecrire(self._fichier, {"sorties": self._choix})

    def etat(self, guid):
        c = self._choix.get(guid)
        if not c:
            return None
        if c["cle"] not in self._casques():  # retiré de la base : rien n'est appliqué, et on le dit
            return {**c, "absent": True}
        return {**c, "casque": self.decrire(c["cle"])}

    def poses(self):
        """((sortie, filtres), …) des corrections actives."""
        r = []
        for guid, c in self._choix.items():
            if c["actif"] and c["k"] and c["cle"] in self._casques():
                r.append((guid, tuple(bandes(self._casques()[c["cle"]]["gains"], c["k"] / 100))))
        return tuple(r)
