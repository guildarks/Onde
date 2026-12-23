"""Essai du son : une musique douce fabriquée ici, jouée en boucle, et la comparaison « Sans » / « Avec » l'égaliseur.

Aucun enregistrement ni œuvre existante : quatre accords et quelques notes calculés. Rien n'est lu ni écrit
sur le disque, sauf onde.txt pendant la comparaison, rendu à l'octet près à l'arrêt.
"""
import functools
import logging
import threading
import time

import comtypes
import numpy as np

from . import installation_apo as apo
from .config_apo import Bande, gain_db, generer, preampli

FE, GROS = 48000, 12000  # Hz : lecture ; calcul, quatre fois plus rapide, car rien ne dépasse 4 kHz
CRETE = 0.1  # -20 dB : le plafond de tous les essais, volume à 100 %
VOLUME = 50  # %, au départ
MONTEE, DESCENTE = 2.0, 0.25  # s : le son arrive doucement, et s'arrête sans claquer
AVANCE = 0.1  # s de son préparé d'avance ; plus, le volume réagirait en retard
LIMITE = 300  # s : une musique oubliée s'arrête seule
EFFET = [Bande("lowshelf", 200, 4), Bande("highshelf", 450, -12)]  # plus chaud et nettement plus sourd
ACCORD = 4  # s
ACCORDS = ((48, 52, 55, 59), (45, 52, 55, 60), (41, 48, 57, 64), (43, 50, 59, 62))  # do maj7, la m7, fa maj7, sol 6 (notes MIDI)
NOTES = (76, 71, 67, 74, 72, 67, 64, 71, 69, 72, 76, 67, 71, 74, 67, 62)  # une par seconde

_journal = logging.getLogger(__name__)


def _note(midi, duree, attaque, fin, harmoniques, pente, vite):
    """Une note : ses harmoniques aiguës sont plus faibles et s'éteignent plus vite, d'où un timbre rond."""
    t = np.arange(int(GROS * duree)) / GROS
    f = 440 * 2 ** ((midi - 69) / 12)
    x = sum(np.sin(2 * np.pi * f * k * t) * k ** -pente * np.exp(-vite * k * t) for k in range(1, harmoniques + 1))
    return x * np.sin(np.pi / 2 * np.clip(t / attaque, 0, 1)) ** 2 * np.sin(np.pi / 2 * np.clip((duree - t) / fin, 0, 1)) ** 2


@functools.cache
def musique():
    """Un tour de boucle. La fin de chaque note déborde sur le début : la reprise ne s'entend pas."""
    n = len(ACCORDS) * ACCORD * GROS
    y = np.zeros(n)

    def poser(x, debut):
        i = (int(debut * GROS) + np.arange(len(x))) % n
        y[i] += x  # une note est plus courte que la boucle : aucun indice en double
    for i, accord in enumerate(ACCORDS):
        for m in accord:
            poser(_note(m, ACCORD + 2, 1.5, 2, 8, 1.6, 0), i * ACCORD)
    for i, m in enumerate(NOTES):
        poser(1.6 * _note(m, 3, 0.02, 1, 6, 1, 0.8), i + 0.5)
    y = np.fft.irfft(np.fft.rfft(y), n * FE // GROS)  # exact : la boucle est périodique
    y = (y / np.abs(y).max() * CRETE).astype(np.float32)
    y.flags.writeable = False  # partagée
    return y


@functools.cache
def textes():
    """(onde.txt « Sans », onde.txt « Avec ») : même niveau à l'oreille, pour ne comparer que le timbre."""
    p = np.abs(np.fft.rfft(musique())) ** 2
    f = np.fft.rfftfreq(len(musique()), 1 / FE)
    bords = 20 * 2 ** (np.arange(121) / 12)  # demi-tons
    centres = np.sqrt(bords[1:] * bords[:-1])
    energie = np.array([p[(f >= a) & (f < b)].sum() for a, b in zip(bords, bords[1:])])
    oreille = Bande("highshelf", 1682, 4)  # pondération K (ITU-R BS.1770), sans son coupe-bas, hors de cette musique
    k = np.array([gain_db(oreille, c) for c in centres])
    g = np.array([sum(gain_db(b, c) for b in EFFET) for c in centres])
    avec = preampli(EFFET)
    sans = avec + 10 * np.log10((energie * 10 ** ((k + g) / 10)).sum() / (energie * 10 ** (k / 10)).sum())
    return generer([], pre=min(0, float(sans))), generer(EFFET, pre=avec)


class Lecteur:
    """Joue la musique en boucle, par la sortie par défaut, à travers Equalizer APO. fini(erreur) : arrêt non demandé."""

    def __init__(self, ouvrir=None, limite=LIMITE):
        self._ouvrir, self._limite = ouvrir or _ouvrir, limite
        self._volume, self._stop, self._fil = VOLUME / 100, threading.Event(), None

    def joue(self):
        return self._fil is not None and self._fil.is_alive() and not self._stop.is_set()

    def regler(self, volume):
        self._volume = volume / 100

    def demarrer(self, fini):
        self.arreter()
        self._stop = threading.Event()
        self._fil = threading.Thread(target=self._boucle, args=(self._stop, fini), name="essai du son", daemon=True)
        self._fil.start()

    def arreter(self):
        """Rend la main une fois le son descendu."""
        self._stop.set()
        if self._fil and self._fil is not threading.current_thread():
            self._fil.join(2)

    def _boucle(self, stop, fini):
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        erreur = ""
        try:
            self._jouer(stop)
        except Exception as e:  # aucune sortie, casque débranché
            _journal.debug("Essai du son : %s", e)
            erreur = "La sortie audio ne répond pas. Vérifie le casque, puis réessaie."
        finally:
            comtypes.CoUninitialize()
        if not stop.is_set():
            stop.set()
            fini(erreur)

    def _jouer(self, stop):
        x, position, monte, volume = musique(), 0, 0.0, self._volume
        sortie, debut = self._ouvrir(FE), time.monotonic()
        verifie = debut
        try:
            while True:
                maintenant = time.monotonic()
                if maintenant - verifie > 1:
                    verifie = maintenant
                    if sortie.perimee():  # Windows a changé de sortie : la musique la suit
                        sortie.fermer()
                        sortie, monte = self._ouvrir(FE), 0.0
                fin = stop.is_set() or maintenant - debut > self._limite
                n = int(AVANCE * FE) - sortie.avance()
                if n > 0:
                    pas = -1 / (DESCENTE * FE) if fin else 1 / (MONTEE * FE)
                    rampe = np.clip(monte + pas * np.arange(1, n + 1), 0, 1)
                    cible = self._volume
                    bloc = x[(position + np.arange(n)) % len(x)]
                    sortie.ecrire(bloc * rampe ** 2 * np.linspace(volume, cible, n))
                    position, monte, volume = (position + n) % len(x), float(rampe[-1]), cible
                if fin and monte == 0:
                    while sortie.avance() and time.monotonic() - maintenant < 1:
                        time.sleep(0.01)
                    return
                time.sleep(0.01)
        finally:
            sortie.fermer()


def _ouvrir(frequence):
    from .micro import Sortie
    return Sortie(frequence, brut=False)  # un flux brut contournerait Equalizer APO


class Essai:
    """Ce que l'assistant pilote : jouer, arrêter, volume, et « Sans » ou « Avec »."""

    def __init__(self, dossier=apo.dossier_config, lecteur=None, publier=lambda: None):
        self._dossier, self._lecteur, self.publier = dossier, lecteur or Lecteur(), publier
        self._verrou = threading.RLock()
        self._volume, self._avec, self._erreur = VOLUME, False, ""
        self._fichier = self._avant = self._pose = None  # onde.txt, son contenu à rendre, le nôtre

    def etat(self):
        return {"joue": self._lecteur.joue(), "avec": self._avec, "volume": self._volume, "erreur": self._erreur,
                "bandes": [{"t": b.type, "f": b.f, "g": b.g, "q": b.q} for b in EFFET]}

    def pose(self):
        """Vrai si onde.txt est en ce moment celui de l'essai."""
        return self._pose is not None

    def jouer(self, comparer):
        """comparer : onde.txt suit « Sans » et « Avec ». Sinon il n'est pas touché."""
        self.arreter()
        self._erreur, self._avec = "", False
        if comparer:
            self._poser()
        self._lecteur.regler(self._volume)
        self._lecteur.demarrer(self._fini)

    def choisir(self, avec):
        """Equalizer APO passe de l'un à l'autre en fondu : la musique continue."""
        if not self._lecteur.joue():
            self.jouer(True)
        self._avec = avec
        self._poser()

    def regler(self, volume):
        self._volume = min(100, max(0, int(volume)))
        self._lecteur.regler(self._volume)

    def arreter(self):
        self._lecteur.arreter()
        self._rendre()

    def _fini(self, erreur):
        self._erreur = erreur
        self._rendre()
        self.publier()

    def _poser(self):
        with self._verrou:
            f = self._dossier() / apo.FICHIER_ONDE
            la = f.read_bytes()
            if self._pose is None or la != self._pose:  # premier passage, ou Onde a écrit un réglage entre-temps
                self._avant = la
            self._fichier = f
            apo.ecrire_onde(f.parent, textes()[self._avec])
            self._pose = f.read_bytes()

    def _rendre(self):
        with self._verrou:
            if self._pose is None:
                return
            try:
                if self._fichier.read_bytes() == self._pose:  # sinon Onde a déjà écrit autre chose : le laisser
                    apo.ecrire_atomique(self._fichier, self._avant)
            except OSError as e:
                _journal.warning("onde.txt pas rendu après l'essai : %s", e)
            self._pose = self._avant = self._fichier = None
