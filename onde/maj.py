"""Mises à jour : un petit fichier signé, lu une fois par jour au plus. Rien ne s'installe sans un clic, ni pendant un jeu.

Le fichier publié contient {"manifeste": texte, "signature": base64}. La signature (Ed25519) couvre le texte exact ; la clé
publique est dans identite.json. Le manifeste donne version, adresse, taille et SHA-256 de l'installeur.
"""
import base64
import binascii
import ctypes
import json
import logging
import re
import shutil
import sys
import threading
import time
import urllib.request
from pathlib import Path

from . import __version__, elevation, identite, reglages, telechargement

_journal = logging.getLogger(__name__)
ENTETE = b"Onde, mise a jour, format 1\n"  # une signature faite pour autre chose ne peut pas servir ici
JOUR, TAILLE_MAX = 86400, 64 * 1024
_VERSION = re.compile(r"\d{1,5}(\.\d{1,5}){1,3}")


class Refuse(Exception):
    """Mise à jour refusée. Le message est destiné à l'utilisateur."""


def numero(version):
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise Refuse("Le numéro de version est illisible.")
    n = [int(x) for x in version.split(".")]
    return tuple(n + [0] * (4 - len(n)))


def lire(brut, cle, version=__version__, https=True):
    """Manifeste vérifié, ou Refuse. La signature est contrôlée avant de lire quoi que ce soit d'autre."""
    from nacl.exceptions import CryptoError
    from nacl.signing import VerifyKey
    try:
        d = json.loads(brut)
        texte = d["manifeste"].encode("utf-8")
        VerifyKey(base64.b64decode(cle, validate=True)).verify(ENTETE + texte, base64.b64decode(d["signature"], validate=True))
    except (ValueError, KeyError, TypeError, AttributeError, binascii.Error, CryptoError):
        raise Refuse("La signature de la mise à jour n'est pas valable. Rien n'a été installé.") from None
    try:
        m = json.loads(texte)
        taille, empreinte, adresse = m["taille"], m["sha256"], m["adresse"]
        if not (type(taille) is int and 0 < taille < 2**30 and re.fullmatch("[0-9a-f]{64}", empreinte)
                and adresse.startswith("https://" if https else "http")):
            raise ValueError
        m = {"version": m["version"], "taille": taille, "sha256": empreinte, "adresse": adresse, "nouveautes": str(m.get("nouveautes", ""))[:4000]}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Refuse("La mise à jour est mal formée.") from None
    if numero(m["version"]) <= numero(version):
        raise Refuse(f"La version {m['version']} n'est pas plus récente que celle-ci.")
    return m


def plein_ecran():
    """Jeu ou présentation en plein écran, d'après Windows."""
    etat = ctypes.c_int()
    return ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(etat)) == 0 and etat.value in (2, 3, 4)


def _installer(fichier):
    # « open » et non « runas » : l'installeur demande l'accord lui-même et sait alors rouvrir Onde sans droits.
    return elevation.lancer(fichier, ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], 900, "open")


class MisesAJour:
    def __init__(self, fichier, publier=lambda e: None, en_jeu=plein_ecran, adresse=identite.MISES_A_JOUR, cle=identite.CLE_PUBLIQUE,
                 ouvrir=urllib.request.urlopen, installer=_installer, horloge=time.time, installe=getattr(sys, "frozen", False), https=True):
        self._fichier, self._publier, self._en_jeu, self._adresse, self._cle = Path(fichier), publier, en_jeu, adresse, cle
        self._ouvrir, self._installer, self._horloge, self._https = ouvrir, installer, horloge, https
        self.possible = bool(adresse and cle and installe)
        self._verrou, self._occupe, self._avance, self._message = threading.RLock(), None, None, None
        self._fini = threading.Event()
        lu = reglages.lire(self._fichier)
        self._d = lu if isinstance(lu, dict) else {}
        self._trouvee = None
        if self.possible and self._d.get("recu"):  # relu et revérifié : le fichier a pu changer, Onde aussi
            try:
                self._trouvee = lire(self._d["recu"], cle, https=https)
            except Refuse:
                self._noter(recu=None)

    def _noter(self, **champs):
        self._d |= champs
        reglages.ecrire(self._fichier, self._d)

    def etat(self):
        with self._verrou:
            t, attend = self._trouvee, self._d.get("plus_tard", 0) > self._horloge()
            return {"possible": self.possible, "actif": self._d.get("actif", True), "version": __version__, "occupe": self._occupe,
                    "avance": self._avance, "message": self._message, "trouvee": t and {k: t[k] for k in ("version", "nouveautes", "taille")},
                    "avertir": bool(t and not attend and not self._occupe and not self._en_jeu())}

    def demarrer(self):
        if self.possible:
            threading.Thread(target=self._boucle, name="mises à jour", daemon=True).start()

    def arreter(self):
        self._fini.set()

    def _boucle(self):
        avant = None
        while not self._fini.wait(60):  # jamais dans la première minute
            try:
                self.tour()
                etat = self.etat()
                if etat != avant:
                    self._publier(etat)
                avant = etat
            except Exception as e:
                _journal.warning("Mises à jour : %s", e)

    def tour(self):
        """Une vérification si elle est due. Sans Internet : rien ne s'affiche, nouvel essai le lendemain."""
        ecoule = self._horloge() - self._d.get("dernier", 0)
        if self.possible and self._d.get("actif", True) and not 0 <= ecoule < JOUR and not self._en_jeu():
            try:
                self._chercher()
            except (OSError, Refuse) as e:
                _journal.info("Vérification des mises à jour : %s", e)

    def _chercher(self):
        self._noter(dernier=self._horloge())  # avant : une panne ne doit pas provoquer d'essais en boucle
        demande = urllib.request.Request(self._adresse, headers={"User-Agent": identite.NOM})  # rien sur le PC
        with self._ouvrir(demande, timeout=20) as r:
            brut = r.read(TAILLE_MAX + 1)
        if len(brut) > TAILLE_MAX:
            raise Refuse("Le fichier de mise à jour est trop gros.")
        m = lire(brut, self._cle, https=self._https)
        with self._verrou:
            if self._trouvee and numero(m["version"]) < numero(self._trouvee["version"]):
                raise Refuse("Une version plus récente a déjà été annoncée.")
            self._trouvee = m
            self._noter(recu=brut.decode("utf-8"))

    # --- gestes

    def regler(self, actif):
        with self._verrou:
            self._noter(actif=actif is True)
        return self.etat()

    def plus_tard(self):
        with self._verrou:
            self._noter(plus_tard=self._horloge() + JOUR)
        return self.etat()

    def chercher(self):
        """« Chercher maintenant »."""
        def travail():
            try:
                self._chercher()
            except OSError:
                raise Refuse("Impossible de vérifier. Regarde ta connexion à Internet.") from None
            except Refuse as e:
                if "pas plus récente" not in str(e):
                    raise
                raise Refuse("Tu as la dernière version.") from None
        return self._long("Recherche…", travail)

    def installer(self):
        if not self._trouvee:
            return self.etat()
        if self._en_jeu():
            self._message = "Un jeu est ouvert. Ferme-le avant de mettre à jour."
            return self.etat()
        return self._long("Téléchargement de la mise à jour…", self._mettre_a_jour)

    def _mettre_a_jour(self):
        m = self._trouvee
        fichier = self._fichier.parent / "maj" / "Onde-Setup.exe"
        fichier.parent.mkdir(exist_ok=True)
        telechargement.telecharger(m["adresse"], fichier, m["taille"], m["sha256"], ouvrir=self._ouvrir, duree=900,
                                   avancer=lambda part: setattr(self, "_avance", part))
        if self._en_jeu():  # lancé pendant le téléchargement
            raise Refuse("Un jeu est ouvert. La mise à jour est prête : relance-la après.")
        copie = self._fichier.parent / "avant-maj"
        copie.mkdir(exist_ok=True)
        for f in self._fichier.parent.glob("*.json"):
            shutil.copy2(f, copie / f.name)
        self._occupe, self._avance = "Installation…", None
        with telechargement.verrouille(fichier, m["sha256"]):  # recontrôlé, puis plus modifiable jusqu'à la fin
            code = self._installer(fichier)
        if code:  # réussi, l'installeur a déjà fermé cet Onde
            raise Refuse(f"La mise à jour n'a pas abouti (code {code}). Ta version et tes réglages sont intacts.")

    def _long(self, texte, travail):
        with self._verrou:
            if self._occupe or not self.possible:
                return self.etat()
            self._occupe, self._avance, self._message = texte, None, None

        def fil():
            message = None
            try:
                travail()
            except (Refuse, telechargement.Refuse, OSError) as e:
                message = str(e)
            except Exception as e:
                _journal.exception("Mise à jour")
                message = f"Imprévu : {e}"
            with self._verrou:
                self._occupe, self._avance, self._message = None, None, message
            self._publier(self.etat())
        threading.Thread(target=fil, name="mise à jour", daemon=True).start()
        return self.etat()
