"""Micro par défaut : niveau, test de la voix et écoute en direct.

Le son reste en mémoire : rien n'est écrit sur le disque. Le micro n'est ouvert que
pendant que la page Micro est affichée, et un seul fil lui parle. L'enregistrement du test
est gardé pour être réécouté avec d'autres profils, puis effacé dès que le micro se ferme.
"""
import contextlib
import ctypes
import logging
import threading
import time
from collections import deque
from ctypes import POINTER, c_int, c_int64, c_ubyte, c_uint32, c_uint64

import comtypes
import numpy as np
from comtypes import COMMETHOD, GUID, HRESULT
from pycaw.api.audioclient import WAVEFORMATEX, IAudioClient
from pycaw.api.mmdeviceapi import IMMDevice

from .config_apo import NIVEAU_VOIX, Effets, coefficients, filtres, gain_db, preampli_voix
from .sessions import texte_com
from .spectre import IMAGES_PAR_SECONDE, Accord, Analyse, Facteur, IAudioCaptureClient, format_mixage, peripherique
from .voix import analyser, au_meme_volume, portrait

DUREE_TEST = 15.0  # s au plus : l'utilisateur arrête quand il veut
MINIMUM = 1.0  # s ; arrêté plus tôt, le test est annulé
COUPURE = 0.15  # s laissées à Equalizer APO pour relire sa config avant la première note de voix
DEMARRAGE = 20  # blocs joués avant de surveiller l'avance de l'écoute en direct
SECOURS = 0.005  # s de silence ajoutées quand l'écoute en direct manque de son
ENVOIS_PAR_SECONDE = 30
SATURE = 0.99  # niveau à partir duquel le son est écrêté
FONDU = 0.02  # s, d'un profil à l'autre pendant la réécoute
SANS = 10 ** (NIVEAU_VOIX / 20)  # ligne « Sans » : au même volume, comme « Comparer sans effet »
RAPPEL = 2.0  # s pendant lesquelles l'alerte de saturation reste affichée

_journal = logging.getLogger(__name__)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, c_int, c_int, ctypes.c_wchar_p]
_kernel32.CreateEventW.restype = ctypes.c_void_p
_kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, c_uint32]
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]


class _Proprietes(ctypes.Structure):
    _fields_ = [("taille", c_uint32), ("deporte", c_int), ("categorie", c_int), ("options", c_int)]


class IAudioClient2(IAudioClient):
    _iid_ = GUID("{726778CD-F60A-4EDA-82DE-E47610CD78AA}")
    _methods_ = (
        COMMETHOD([], HRESULT, "IsOffloadCapable", (["in"], c_int, "categorie"), (["out"], POINTER(c_int), "oui")),
        COMMETHOD([], HRESULT, "SetClientProperties", (["in"], POINTER(_Proprietes), "proprietes")),
        COMMETHOD([], HRESULT, "GetBufferSizeLimits", (["in"], POINTER(WAVEFORMATEX), "format"),
                  (["in"], c_int, "evenement"), (["out"], POINTER(c_int64), "mini"), (["out"], POINTER(c_int64), "maxi")),
    )


class IAudioRenderClient(comtypes.IUnknown):
    _iid_ = GUID("{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}")
    _methods_ = (
        COMMETHOD([], HRESULT, "GetBuffer", (["in"], c_uint32, "trames"), (["out"], POINTER(POINTER(c_ubyte)), "donnees")),
        COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "trames"), (["in"], c_uint32, "drapeaux")),
    )


class IAudioClock(comtypes.IUnknown):
    _iid_ = GUID("{CD63314F-3FBA-4A1B-812C-EF96358728E7}")
    _methods_ = (
        COMMETHOD([], HRESULT, "GetFrequency", (["out"], POINTER(c_uint64), "frequence")),
        COMMETHOD([], HRESULT, "GetPosition", (["out"], POINTER(c_uint64), "position"), (["out"], POINTER(c_uint64), "horloge")),
    )


def _client(appareil, brut, appels=False):
    """Un flux brut contourne les traitements de Windows, donc Equalizer APO. appels : ouvert comme le fait Discord."""
    client = appareil.Activate(IAudioClient2._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioClient2)
    if brut or appels:  # AudioCategory_Communications, AUDCLNT_STREAMOPTIONS_RAW
        client.SetClientProperties(ctypes.byref(_Proprietes(ctypes.sizeof(_Proprietes), 0, 3 if appels else 0, int(brut))))
    return client


class Entree:
    """Capture du micro par défaut, après Equalizer APO, ou avant avec brut=True. appels : micro et mode des appels."""

    def __init__(self, brut=False, appels=False):
        self._role = 2 if appels else 1
        micro = peripherique(1, self._role)
        self._id = texte_com(micro, IMMDevice, "GetId")
        self._client = _client(micro, brut, appels)
        with format_mixage(self._client) as (format_, f):
            self.frequence, self._canaux = f.nSamplesPerSec, f.nChannels
            # Mode partagé, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, tampon de 200 ms.
            self._client.Initialize(0, 0x00040000, 2_000_000, 0, format_, None)
        self._lecteur = self._client.GetService(IAudioCaptureClient._iid_).QueryInterface(IAudioCaptureClient)
        self._energies, self._porteurs = np.zeros(self._canaux), np.ones(self._canaux, bool)
        self._signal = _kernel32.CreateEventW(None, False, False, None)
        try:
            self._client.SetEventHandle(self._signal)
            self._client.Start()
        except Exception:
            _kernel32.CloseHandle(self._signal)
            raise

    def meme_micro(self, autre):
        return self._id == autre._id

    def attendre(self, delai):
        _kernel32.WaitForSingleObject(self._signal, int(delai * 1000))

    def lire(self):
        """[(échantillons mono, heure de capture du premier en secondes, pic de tous les canaux)]"""
        blocs = []
        while self._lecteur.GetNextPacketSize():
            donnees, trames, drapeaux, _, horloge = self._lecteur.GetBuffer()
            if drapeaux & 2:  # AUDCLNT_BUFFERFLAGS_SILENT
                x, pic = np.zeros(trames, np.float32), 0.0
            else:
                brut = ctypes.string_at(donnees, trames * self._canaux * 4)
                y = np.nan_to_num(np.frombuffer(brut, np.float32), nan=0, posinf=0, neginf=0)
                x, pic = self._en_mono(y.reshape(-1, self._canaux))
            self._lecteur.ReleaseBuffer(trames)
            blocs.append((x, horloge / 1e7, pic))
        return blocs

    def _en_mono(self, y):
        """Moyenne des canaux qui portent la voix : un micro branché sur une seule entrée stéréo garde son niveau."""
        self._energies = 0.99 * self._energies + (y ** 2).sum(axis=0)
        # Deux seuils, pour qu'un canal faible n'entre pas et ne sorte pas sans arrêt.
        fort = self._energies.max()
        garde = self._energies >= np.where(self._porteurs, fort / 300, fort / 30)
        self._porteurs = garde if garde.any() else np.ones_like(garde)
        return y[:, self._porteurs].mean(axis=1), float(np.abs(y).max()) if y.size else 0.0

    def perimee(self):
        return texte_com(peripherique(1, self._role), IMMDevice, "GetId") != self._id

    def fermer(self):
        with contextlib.suppress(Exception):
            self._client.Stop()
        if self._signal:
            _kernel32.CloseHandle(self._signal)
            self._signal = None


class Sortie:
    """Joue du son mono sur la sortie par défaut. brut : sans l'égaliseur du casque, quand Windows le permet."""

    def __init__(self, frequence, brut=True):
        sortie = peripherique(0)  # eRender
        self._id = texte_com(sortie, IMMDevice, "GetId")
        try:
            self.brute = brut
            self._ouvrir(_client(sortie, brut), frequence)
        except comtypes.COMError:
            if not brut:
                raise
            self.brute = False
            self._ouvrir(_client(sortie, False), frequence)
        self.frequence = frequence
        self.place = self._client.GetBufferSize()
        self._ecrivain = self._client.GetService(IAudioRenderClient._iid_).QueryInterface(IAudioRenderClient)
        self._horloge = self._client.GetService(IAudioClock._iid_).QueryInterface(IAudioClock)
        self._unites = self._horloge.GetFrequency()
        self._ecrites, self._lancee = 0, False

    def _ouvrir(self, client, frequence):
        f = WAVEFORMATEX(3, 1, frequence, frequence * 4, 4, 32, 0)
        # AUTOCONVERTPCM et SRC_DEFAULT_QUALITY : Windows convertit vers le format de la sortie.
        client.Initialize(0, 0x88000000, 2_000_000, 0, ctypes.pointer(f), None)
        self._client = client

    def avance(self):
        """Trames écrites et pas encore prises par Windows."""
        return self._client.GetCurrentPadding()

    def ecrire(self, x):
        n = len(x)
        if not n:
            return
        x = np.clip(x, -1, 1).astype(np.float32)
        ctypes.memmove(self._ecrivain.GetBuffer(n), x.ctypes.data, n * 4)
        self._ecrivain.ReleaseBuffer(n, 0)
        self._ecrites += n
        if not self._lancee:
            self._client.Start()
            self._lancee = True

    def heure_de_sortie(self):
        """Heure, en secondes, où sera jouée la prochaine trame écrite."""
        position, horloge = self._horloge.GetPosition()
        return horloge / 1e7 + self._ecrites / self.frequence - position / self._unites

    def perimee(self):
        return texte_com(peripherique(0), IMMDevice, "GetId") != self._id

    def fermer(self):
        with contextlib.suppress(Exception):
            self._client.Stop()


class Retour:
    """Écoute en direct : garde très peu de son d'avance, sans craquer."""

    def __init__(self, sortie):
        self.sortie = sortie
        self._bloc = 0.010 * sortie.frequence  # Windows prend le son par blocs de 10 ms
        self._avances, self._retards = [], deque(maxlen=100)
        self._joues = 0
        self._pas = 0  # trames retirées à chaque bloc
        self.trous = 0

    def jouer(self, x, heure, gain):
        avance = self.sortie.avance()
        if avance + len(x) + self._bloc > self.sortie.place:
            return
        self._joues += 1
        if self._joues > DEMARRAGE:  # au départ, Windows vide plusieurs blocs d'un coup : c'est normal
            if avance == 0:
                self.trous += 1
                self._avances.clear()
                self._pas = 0
                self.sortie.ecrire(np.zeros(int(SECOURS * self.sortie.frequence), np.float32))
            else:
                # Deux horloges différentes finissent par dériver : on étire ou on resserre
                # chaque bloc de quelques trames, ce qui ne s'entend pas.
                self._avances.append(avance)
                if len(self._avances) >= 50:
                    mini = min(self._avances)
                    self._pas = 3 if mini > 1.5 * self._bloc else -3 if mini < 0.5 * self._bloc else 0
                    self._avances.clear()
        self._retards.append(self.sortie.heure_de_sortie() - heure)
        if self._pas:
            n = max(1, len(x) - self._pas)
            x = np.interp(np.arange(n) * len(x) / n, np.arange(len(x)), x)
        self.sortie.ecrire(x * gain)

    def retard(self):
        """Du micro à la sortie, en secondes, vu par Windows : la liaison sans fil n'y est pas."""
        return float(np.median(self._retards)) if self._retards else None


def verifier(apres, avant, frequence, bandes, effets):
    """Dit si la voix enregistrée est passée par l'égaliseur, en la comparant au flux brut.

    {"avis": "apres" | "avant" | "plat" | "incertain", "ecart": dB, "decalage": dB}
    Seule la forme de la courbe compte ; decalage est l'écart de niveau dû à autre chose qu'Onde.
    """
    centres = 100 * 2 ** (np.arange(20) / 3)  # tiers d'octave, 100 à 8 000 Hz
    centres = centres[centres < frequence * 0.45]
    pre = preampli_voix(bandes, effets, frequence)
    attendu = np.array([pre + sum(gain_db(b, f, frequence) for b in filtres(bandes, effets, frequence))
                        for f in centres])
    if np.ptp(attendu) < 1.5:
        return {"avis": "plat", "ecart": 0, "decalage": 0}
    a, b = _energies(apres, frequence, centres), _energies(avant, frequence, centres)
    if a is None or b is None or b.max() <= 1e-9:
        return {"avis": "incertain", "ecart": 0, "decalage": 0}
    utiles = (b > b.max() * 10 ** -3.5) & (a > 0)  # le reste n'est que du bruit de fond
    mesure = 10 * np.log10(a[utiles] / b[utiles])
    decalage = float(np.median(mesure - attendu[utiles]))
    avec = np.abs(mesure - attendu[utiles] - decalage).mean()
    sans = np.abs(mesure - np.median(mesure)).mean()
    avis = "apres" if avec < 2 and avec < sans else "avant" if sans < 2 and sans < avec else "incertain"
    return {"avis": avis, "ecart": round(float(min(avec, sans)), 1), "decalage": round(decalage, 1)}


def comparer_appels(appels, normal, brut, frequence):
    """Ce que reçoit une appli d'appel : « pareil » que le test, « sans » égaliseur, « autre » traitement ou « incertain »."""
    centres = 100 * 2 ** (np.arange(20) / 3)
    centres = centres[centres < frequence * 0.45]
    a, n, b = (None if x is None else _energies(x, frequence, centres) for x in (appels, normal, brut))
    if a is None or n is None or n.max() <= 1e-9:
        return "incertain"

    def ecart(reference):
        utiles = (reference > reference.max() * 10 ** -3.5) & (a > 0)
        return np.abs(10 * np.log10(a[utiles] / reference[utiles])).mean() if utiles.any() else 99
    if ecart(n) < 1:
        return "pareil"
    return "sans" if b is not None and ecart(b) < 1 else "autre"


def filtrer(x, frequence, bandes, effets):
    """Le son tel que le ferait Equalizer APO avec ce réglage, préampli compris : mêmes filtres, calculés ici."""
    liste = filtres(bandes, effets, frequence)
    if not liste or not len(x):
        return np.array(x * 10 ** (preampli_voix(bandes, effets, frequence) / 20), np.float32)
    n = len(x) + int(frequence)  # une seconde de marge : la fin d'un filtre ne revient pas au début
    z = np.exp(-2j * np.pi * np.arange(n // 2 + 1) / n)
    h = 10 ** (preampli_voix(bandes, effets, frequence) / 20)
    for b in liste:
        num, den = coefficients(b, frequence)
        h = h * (num[0] + z * (num[1] + z * num[2])) / (den[0] + z * (den[1] + z * den[2]))
    return np.fft.irfft(np.fft.rfft(x, n) * h, n)[:len(x)].astype(np.float32)


def _energies(x, frequence, centres):
    n = 4096 * max(1, round(frequence / 48000))  # sinon les tiers d'octave graves sont vides
    if len(x) < n:
        return None
    trames = np.lib.stride_tricks.sliding_window_view(x, n)[::n // 2]
    p = (np.abs(np.fft.rfft(trames * np.hanning(n))) ** 2).mean(axis=0)
    f = np.fft.rfftfreq(n, 1 / frequence)
    return np.array([p[(f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))].mean() for c in centres])


class Micro:
    """Ouvre le micro seulement quand la page Micro est affichée et la fenêtre visible.

    envoyer(etat) reçoit l'état environ 30 fois par seconde, puis une dernière fois à la fermeture.
    spectre(barres) reçoit 60 fois par seconde les barres après l'égaliseur, suivies d'autant de valeurs « Sans »
    si le micro donne le son brut, et une liste vide à la fermeture.
    """

    def __init__(self, envoyer, entree=Entree, sortie=Sortie, reprise=1.0, duree=DUREE_TEST,
                 spectre=lambda barres: None, voisins=lambda: []):
        self._facteur, self._images = Facteur(envoyer), Facteur(spectre)
        self.barres = 0
        self._entree, self._sortie, self._reprise, self._duree = entree, sortie, reprise, duree
        self._verrou = threading.Lock()
        self._actif = threading.Event()
        self._fil = None
        self._page, self._visible = False, True
        self._fermetures = 0  # une page quittée puis rouverte aussitôt doit quand même tout effacer
        self._direct, self._volume = False, 0.5
        self._demande_test = None  # True : enregistrer, False : arrêter
        self._demande_lecture = None  # (choix, réglage), ou "effacer"
        self._demande_voix = None  # « Calibrer ma voix » : type de voix
        self.calibrage = None  # gains trouvés sur l'enregistrement gardé, déplacés à la main ou non, à accepter ou non
        self.portrait = None  # barres moyennes de cette lecture, sans égaliseur
        self.casque = lambda actif, brute=True: (True, False)  # coupe l'égaliseur du casque pendant l'écoute s'il le faut (Api)
        self._voisins = voisins  # noms des autres applis qui utilisent le micro
        self.reglage = None  # (bandes, effets) appliqués au micro, pour vérifier l'enregistrement

    def afficher(self, page):
        """Page Micro affichée ou non. La quitter coupe l'écoute et efface le test."""
        self._changer(page=bool(page))

    def montrer(self, visible):
        self._changer(visible=visible)

    def arreter(self):
        self._changer(page=False)

    def regler_direct(self, actif, volume):
        volume = min(100, max(0, float(volume))) / 100
        with self._verrou:
            self._volume = volume
            self._direct = bool(actif) and self._actif.is_set()

    def regler_spectre(self, nombre):
        self.barres = min(1000, max(0, int(nombre)))

    def tester(self, lancer):
        with self._verrou:
            if self._actif.is_set():
                self._demande_test = bool(lancer)

    def calibrer(self, genre, lancer):
        """Compare la voix à la référence de ce type. lancer : nouvel enregistrement ; sinon, celui qui est gardé."""
        with self._verrou:
            if self._actif.is_set():
                self._demande_voix = genre
                if lancer:
                    self._demande_test = True

    def ajuster(self, gains):
        """Points de la correction déplacés à la main ; une écoute en cours les suit. Faux s'il n'y a plus de lecture."""
        with self._verrou:
            if self.calibrage:
                self.calibrage = list(gains)
            return bool(self.calibrage)

    def rejouer(self, choix, reglage=None):
        """Réécoute l'enregistrement gardé. choix : « avant » (sans égaliseur), « actuel » (le réglage de la page, suivi
        en direct) ou un nom, avec son réglage (bandes, effets). Pendant la lecture, continue au même endroit."""
        with self._verrou:
            if self._actif.is_set():
                self._demande_lecture = (str(choix), reglage)

    def effacer(self):
        with self._verrou:
            if self._actif.is_set():
                self._demande_lecture = "effacer"

    def _changer(self, page=None, visible=None):
        with self._verrou:
            if page is not None:
                self._page = page
            if visible is not None:
                self._visible = visible
            if not (self._page and self._visible):
                self._actif.clear()
                self._fermetures += 1
                self._direct, self._demande_test, self._demande_lecture = False, None, None
                return
            self._actif.set()
            if self._fil is None:
                self._fil = threading.Thread(target=self._boucle, name="micro", daemon=True)
                self._fil.start()

    def _boucle(self):
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        with contextlib.suppress(OSError):  # priorité audio, sinon l'écoute en direct peut craquer
            ctypes.WinDLL("avrt").AvSetMmThreadCharacteristicsW("Pro Audio", ctypes.byref(c_uint32()))
        while True:
            self._actif.wait()
            erreur = ""
            try:
                self._ecouter()
            except Exception as e:  # micro débranché, absent, ou refusé par Windows
                _journal.debug("Micro interrompu : %s", e)
                erreur = message(e)
            with self._verrou:
                self._direct, self._demande_test, self._demande_lecture = False, None, None
            self._facteur.poster({"ouvert": False, "erreur": erreur})
            self._images.poster([])
            if erreur:
                time.sleep(self._reprise)

    def _ecouter(self):
        """Rend la main quand la page est quittée ou quand Windows change de micro."""
        entree = brute = appels = None
        seance, fermetures = _Seance(self), self._fermetures
        try:
            entree = self._entree()
            with contextlib.suppress(Exception):  # facultatif : saturation à la source et vérification
                brute = self._entree(brut=True)
            verifie = time.monotonic()
            while self._actif.is_set() and self._fermetures == fermetures:
                entree.attendre(0.1)
                blocs, bruts = entree.lire(), []
                if brute:
                    try:
                        bruts = brute.lire()
                    except Exception:  # le flux principal, lui, peut très bien marcher
                        brute.fermer()
                        brute = None
                seance.tour(blocs, bruts, entree.frequence, brute is not None)
                # Un flux d'appel fait baisser les autres sons (réglage de Windows) : ouvert pendant le test seulement.
                try:
                    if seance.enregistre and not appels and seance.appels is None:
                        appels = self._entree(appels=True)
                        seance.appels = [] if appels.meme_micro(entree) else "autre_micro"
                    if appels and isinstance(seance.appels, list):
                        seance.appels += [x for x, _, _ in appels.lire()]
                except Exception as e:
                    _journal.debug("Mode des appels : %s", e)
                    seance.appels = "incertain"
                if appels and not seance.enregistre:
                    appels.fermer()
                    appels = None
                if time.monotonic() - verifie > 1:
                    verifie = time.monotonic()
                    if entree.perimee():
                        return
                    seance.suivre_sortie()
        finally:
            seance.fermer()
            for e in (entree, brute, appels):
                if e:
                    e.fermer()


class _Seance:
    """Ce qui vit entre l'ouverture et la fermeture du micro. Utilisée par le seul fil du micro."""

    def __init__(self, micro):
        self._m = micro
        self._retour = self._lecture = None
        self._apres, self._avant = [], []  # blocs du test
        self.appels = None  # pendant le test : blocs du mode des appels, ou pourquoi il n'y en a pas
        self._recu = self._brut = None  # enregistrement gardé : après l'égaliseur, et avant
        self._pur, self._coupe, self._pret = None, False, 0.0  # voix sans l'égaliseur du casque ? coupé pour elle ? prêt à cette heure
        self._son, self._choix, self._joue_avec, self._position = None, "", None, 0  # ce qui est rejoué
        self._phase, self._debut, self._reglage = "", 0.0, None
        self._genre, self._calibrage = None, None  # « Calibrer ma voix » : type demandé, résultat
        self._avis, self._avis_erreur = None, ""
        self._pic, self._sature, self._dernier_son = 0.0, {}, time.monotonic()
        self._pic_brut = 0.0
        self._envoi, self._a_brut = 0.0, False
        self._analyses, self._echeance, self._image, self._barres = None, 0.0, 0.0, None

    @property
    def enregistre(self):
        return self._phase == "enregistre"

    def tour(self, blocs, bruts, frequence, a_brut):
        m, maintenant = self._m, time.monotonic()
        with m._verrou:
            direct, volume, demande, lecture = m._direct, m._volume, m._demande_test, m._demande_lecture
            genre, m._demande_voix = m._demande_voix, None
            m._demande_test = m._demande_lecture = None
        if demande:
            self._oublier()
            self._avis, self._avis_erreur = None, ""
            self._phase, self._debut, self._reglage = "enregistre", maintenant, m.reglage
            self._genre = genre
        elif demande is False and self._phase == "enregistre" and maintenant - self._debut >= MINIMUM:
            self._finir_enregistrement(frequence)
        elif demande is False or lecture == "effacer":
            self._oublier() if lecture == "effacer" or self._phase == "enregistre" else self._arreter_lecture()
        elif lecture and self._recu is not None and self._phase != "enregistre":
            self._choisir(*lecture, frequence)
        if genre and self._recu is not None and self._phase != "enregistre":  # autre type de voix, même enregistrement
            self._arreter_lecture()
            self._calibrer(genre, frequence)
        self._a_brut = a_brut
        for _, _, pic in bruts:
            self._pic_brut = max(self._pic_brut, self._mesurer(pic, "micro", maintenant))
        for _, _, pic in blocs:
            self._pic = max(self._pic, self._mesurer(pic, "sortie", maintenant))
        if self._phase == "enregistre":
            self._apres += [x for x, _, _ in blocs]
            self._avant += [x for x, _, _ in bruts]
            if maintenant - self._debut >= m._duree:
                self._finir_enregistrement(frequence)
        elif self._phase == "rejoue":
            if self._choix == "actuel" and m.reglage != self._joue_avec:  # une bande bouge pendant l'écoute
                self._choisir("actuel", None, frequence)
            elif self._choix.startswith("cal:") and m.calibrage and m.calibrage != self._joue_avec:  # un point de la correction
                self._choisir(self._choix, None, frequence)
            self._rejouer()
        try:
            # Pendant la relecture, le direct se tait : on entendrait deux voix.
            self._ecouter_en_direct(blocs if direct and self._phase != "rejoue" else None, frequence, volume)
        except Exception as e:
            _journal.debug("Écoute en direct interrompue : %s", e)
            self._couper_retour()
            with m._verrou:
                m._direct = False
            self._avis_erreur = "La sortie audio ne répond pas : l'écoute en direct est coupée."
        self._rendre_casque()
        self._dessiner(blocs, bruts, frequence, maintenant)
        if maintenant - self._envoi >= 1 / ENVOIS_PAR_SECONDE:
            self._envoi = maintenant
            m._facteur.poster(self._etat(maintenant, direct))
            self._pic = self._pic_brut = 0.0

    def _dessiner(self, blocs, bruts, frequence, maintenant):
        """Spectre après l'égaliseur, et sans lui : la voix en direct, ou l'enregistrement pendant la réécoute."""
        n = self._m.barres
        if not n:
            self._analyses = None
            return
        if self._analyses is None:
            self._analyses = Analyse(frequence), Analyse(frequence)
            self._accord = Accord(frequence)
            self._echeance = self._image = maintenant
        apres, sans = self._analyses
        if self._phase == "rejoue":
            with contextlib.suppress(Exception):  # panne de sortie : _rejouer la verra
                fin = max(0, self._position - self._lecture.avance())  # ce qui s'entend maintenant
                for a, x in ((apres, self._son), (sans, self._brut)):
                    a.vider()
                    if x is not None and fin:
                        a.ajouter(x[max(0, fin - 4 * frequence // 10):fin])
        else:
            for a, l in ((apres, blocs), (sans, bruts)):
                if l:
                    a.ajouter(np.concatenate([x for x, _, _ in l]))
        if maintenant < self._echeance:
            return
        self._echeance = max(self._echeance + 1 / IMAGES_PAR_SECONDE, maintenant - 1 / IMAGES_PAR_SECONDE)
        for a in (apres, sans):
            a.avancer(maintenant - self._image)
        gain = self._accord.gain(apres.niveaux, sans.niveaux, maintenant - self._image) if self._a_brut else 1
        barres = apres.hauteurs(n, gain)
        if self._a_brut:
            barres += sans.hauteurs(n, SANS)
        self._image = maintenant
        if barres != self._barres:
            self._barres = barres
            self._m._images.poster(barres)

    def _mesurer(self, pic, source, maintenant):
        if pic >= SATURE:
            self._sature[source] = maintenant
        if pic > 0:
            self._dernier_son = maintenant
        return pic

    def _etat(self, maintenant, direct):
        recentes = [s for s, t in self._sature.items() if maintenant - t < RAPPEL]
        retard = self._retour and self._retour.retard()
        lecteur = self._retour.sortie if self._retour else self._lecture
        return {
            "ouvert": True, "erreur": self._avis_erreur,
            "db": round(20 * np.log10(max(self._pic, 1e-5)), 1),
            "db_brut": round(20 * np.log10(max(self._pic_brut, 1e-5)), 1),  # avant l'égaliseur
            "sature": "micro" if "micro" in recentes else "sortie" if recentes else "",
            "muet": maintenant - self._dernier_son > 2,
            "phase": self._phase,
            "reste": max(0.0, round(self._m._duree - (maintenant - self._debut), 1)) if self._phase == "enregistre" else 0,
            "avis": self._avis, "direct": direct,
            "garde": self._recu is not None, "brut": self._brut is not None,
            "choix": self._choix if self._phase == "rejoue" else "",
            "source": self._a_brut,  # False : une saturation avant l'égaliseur ne se voit pas
            "retard": round(retard * 1000) if retard else None,
            "sans_egaliseur": self._pur if lecteur else None, "casque_coupe": self._coupe,
            "calibrage": self._calibrage, "voix": self._genre is not None and self._phase == "enregistre",
        }

    def _finir_enregistrement(self, frequence):
        self._recu = np.concatenate(self._apres) if self._apres else np.zeros(0, np.float32)
        self._brut = np.concatenate(self._avant) if self._avant and self._a_brut else None
        reglage = self._m.reglage
        if not self._recu.any():
            self._avis = {"avis": "rien"}
            vide = self._genre and {"probleme": "rien"}
            self._oublier()
            self._calibrage = vide
            return
        if reglage != self._reglage:
            self._avis = {"avis": "modifie"}
        elif self._brut is None:
            self._avis = {"avis": "sans_brut"}
        elif reglage:
            self._avis = verifier(self._recu, self._brut, frequence, *reglage)
        if self._avis:
            recus = self.appels
            if isinstance(recus, list):
                son = np.concatenate(recus) if recus else None
                recus = comparer_appels(son, self._recu, self._brut, frequence)
                if son is not None:
                    son.fill(0)
            self._avis["appels"] = recus or "incertain"
            self._avis["voisins"] = self._regarder_voisins()
        self._effacer_blocs()
        if self._genre:
            self._phase = ""  # l'utilisateur lance lui-même « avant » ou « après »
            self._calibrer(self._genre, frequence)
        else:
            self._choisir("recu", None, frequence)

    def _calibrer(self, genre, frequence):
        self._calibrage = analyser(self._brut, frequence, genre) if self._brut is not None else {"probleme": "sans_brut"}
        with self._m._verrou:
            self._m.portrait = portrait(self._brut, frequence, SANS) if "gains" in self._calibrage else None
            self._m.calibrage = self._calibrage.get("gains")

    def _regarder_voisins(self):
        """Applis qui utilisent le micro. Windows ne dit pas si l'une d'elles prend le son « brut », avant Equalizer APO."""
        try:
            noms = self._m._voisins()
        except Exception as e:
            _journal.debug("Applis du micro : %s", e)
            return None
        if not noms:
            return None
        return {"noms": sorted(set(noms))}

    def _choisir(self, choix, reglage, frequence):
        """Prépare ce qui est rejoué. Déjà en lecture : le son change sans reprendre du début."""
        if choix == "recu":
            son = self._recu.copy()
        elif self._brut is None:
            return  # sans le son d'avant l'égaliseur, un autre profil s'ajouterait au premier
        elif choix in ("cal:avant", "cal:apres"):
            if not self._m.calibrage:
                return
            reglage = self._m.calibrage
            son = au_meme_volume(self._brut, frequence, reglage, filtrer)[choix == "cal:apres"]
        else:
            reglage = ([], Effets()) if choix == "avant" else self._m.reglage if choix == "actuel" else reglage
            son = filtrer(self._brut, frequence, *(reglage or ([], Effets())))
        self._jouer(son, choix, reglage, frequence)

    def _jouer(self, son, choix, reglage, frequence):
        if self._phase == "rejoue":
            n = min(int(FONDU * frequence), len(son) - self._position, len(self._son) - self._position)
            if n > 0:  # fondu : pas de claquement en passant de l'un à l'autre
                k, ici = np.linspace(0, 1, n, dtype=np.float32), slice(self._position, self._position + n)
                son[ici] = son[ici] * k + self._son[ici] * (1 - k)
            self._son.fill(0)
        else:
            try:
                self._lecture = self._ouvrir(frequence)
            except Exception as e:
                _journal.debug("Relecture impossible : %s", e)
                self._avis_erreur = "La sortie audio ne répond pas : impossible de rejouer ta voix."
                son.fill(0)
                self._phase = ""
                return
            self._phase, self._position, self._avis_erreur = "rejoue", 0, ""
        self._son, self._choix, self._joue_avec = son, choix, reglage

    def _ouvrir(self, frequence):
        """Sortie pour la voix : ce que les autres reçoivent, sans l'égaliseur du casque."""
        sortie = self._m._sortie(frequence)
        self._pur, self._coupe = self._m.casque(True, sortie.brute)
        if self._coupe:
            self._pret = time.monotonic() + COUPURE
        return sortie

    def _rendre_casque(self):
        """L'égaliseur revient dès que plus rien ne se joue. Appelé en fin de tour : passer d'une écoute à l'autre ne le fait pas clignoter."""
        if self._pur is not None and not (self._lecture or self._retour):
            self._pur, self._coupe = None, False
            self._m.casque(False)

    def _rejouer(self):
        if time.monotonic() < self._pret:
            return
        try:
            avance = self._lecture.avance()
            if self._position < len(self._son):
                n = min(self._lecture.place - avance, len(self._son) - self._position)
                self._lecture.ecrire(self._son[self._position:self._position + n])
                self._position += n
            elif avance == 0:
                self._arreter_lecture()
        except Exception as e:
            _journal.debug("Relecture interrompue : %s", e)
            self._avis_erreur = "La sortie audio ne répond pas : relecture arrêtée."
            self._arreter_lecture()

    def _ecouter_en_direct(self, blocs, frequence, volume):
        if blocs is None:
            self._couper_retour()
            return
        if self._retour is None:
            self._retour = Retour(self._ouvrir(frequence))
            self._avis_erreur = ""
            blocs = blocs[-1:]
        if time.monotonic() < self._pret:
            return
        # Après un à-coup, ou l'ouverture de la sortie, jouer tout le son accumulé garderait ce retard.
        for x, heure, _ in blocs[-2:] if len(blocs) > 3 else blocs:
            self._retour.jouer(x, heure, volume)

    def suivre_sortie(self):
        """Windows change de sortie : l'écoute s'éteint, car sur des haut-parleurs elle sifflerait."""
        with contextlib.suppress(Exception):
            if self._retour and self._retour.sortie.perimee():
                self._couper_retour()
                with self._m._verrou:
                    self._m._direct = False
                self._avis_erreur = "La sortie de Windows a changé : l'écoute en direct est coupée."

    def _couper_retour(self):
        if self._retour:
            self._retour.sortie.fermer()
            self._retour = None

    def _effacer_blocs(self):
        for x in self._apres + self._avant + (self.appels if isinstance(self.appels, list) else []):
            if x.flags.writeable:
                x.fill(0)
        self._apres, self._avant, self.appels = [], [], None

    def _arreter_lecture(self):
        """L'enregistrement reste, pour l'écouter encore."""
        if self._lecture:
            self._lecture.fermer()
            self._lecture = None
        if self._son is not None:
            self._son.fill(0)
            self._son = None
        self._phase = self._choix = ""

    def _oublier(self):
        """Arrête le test et efface la voix de la mémoire."""
        self._arreter_lecture()
        self._effacer_blocs()
        for x in (self._recu, self._brut):
            if x is not None:
                x.fill(0)
        self._recu = self._brut = None
        with self._m._verrou:
            self._calibrage = self._genre = self._m.calibrage = self._m.portrait = None

    def fermer(self):
        self._oublier()
        self._couper_retour()
        self._rendre_casque()
        for a in self._analyses or ():
            a.vider()


def message(e):
    code = getattr(e, "hresult", None)
    if code == -2147024891:  # E_ACCESSDENIED
        return ("Windows bloque le micro. Ouvre Paramètres, Confidentialité et sécurité, Microphone, "
                "et autorise les applications de bureau.")
    if code == -2147023728:  # ERROR_NOT_FOUND
        return "Aucun micro détecté par Windows."
    if code == -2004287478:  # AUDCLNT_E_DEVICE_IN_USE
        return "Une autre application a pris le micro pour elle seule."
    return "Le micro ne répond pas. Nouvel essai en cours."
