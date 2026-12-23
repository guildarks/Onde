"""Spectre en direct de la sortie Windows par défaut, capturée en WASAPI loopback.

Le son reste en mémoire, le temps d'une analyse : rien n'est écrit sur le disque.
La capture se fait après Equalizer APO, et avant le volume de Windows : la ligne « Sans l'égaliseur » se calcule, en
divisant par la courbe appliquée. Cadrage remonte l'image, jamais le son, à la hauteur d'une voix normale.
"""
import contextlib
import ctypes
import logging
import threading
import time
from ctypes import POINTER, c_ubyte, c_uint32, c_uint64

import comtypes
import numpy as np
from comtypes import COMMETHOD, GUID, HRESULT
from pycaw.api.audioclient import IAudioClient
from pycaw.api.endpointvolume import IAudioMeterInformation
from pycaw.api.mmdeviceapi import IMMDevice, IMMDeviceEnumerator
from pycaw.constants import CLSID_MMDeviceEnumerator

from .config_apo import NIVEAU_VOIX, OREILLE, coefficients
from .sessions import texte_com

IMAGES_PAR_SECONDE = 60
SILENCE = 0.1  # s sans aucun paquet : WASAPI n'envoie rien quand aucune appli ne joue
BAS, PLAGE = -105, 60  # dB : l'échelle de tous les graphiques, réglée pour une voix
VOIX_NORMALE = -41  # dB, dans l'unité de Cadrage : moyenne de quatre vraies voix à -26 dB, niveau nominal de l'UIT-T P.56
MEMOIRE = 8  # s : durée sur laquelle le niveau de la musique est moyenné, assez longue pour ne pas gommer ses nuances
PORTE, PAUSE = 20, 3  # dB, s : une pause ne compte pas dans ce niveau, sauf si elle dure (musique vraiment plus faible)
SOMMEIL = 10  # s de silence avant d'arrêter le flux, qui peut empêcher la mise en veille du PC

_journal = logging.getLogger(__name__)
_ole32 = ctypes.WinDLL("ole32")
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_ole32.CoTaskMemFree.restype = None


class IAudioCaptureClient(comtypes.IUnknown):
    _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
    _methods_ = (
        COMMETHOD([], HRESULT, "GetBuffer",
                  (["out"], POINTER(POINTER(c_ubyte)), "donnees"),
                  (["out"], POINTER(c_uint32), "trames"),
                  (["out"], POINTER(c_uint32), "drapeaux"),
                  (["out"], POINTER(c_uint64), "position"),
                  (["out"], POINTER(c_uint64), "horloge")),
        COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "trames")),
        COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "trames")),
    )


def peripherique(flux, role=1):
    """Appareil par défaut : 0 pour la sortie, 1 pour le micro. role : 1 multimédia, 2 communications."""
    enumerateur = comtypes.CoCreateInstance(
        CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)
    return enumerateur.GetDefaultAudioEndpoint(flux, role)


@contextlib.contextmanager
def format_mixage(client):
    """(pointeur, structure) du format de mixage, en virgule flottante 32 bits, puis le libère."""
    format_ = client.GetMixFormat()
    try:
        f = format_.contents
        brut = ctypes.string_at(format_, 18 + f.cbSize)
        # WAVE_FORMAT_EXTENSIBLE range le vrai type au début de SubFormat.
        type_ = brut[24] if f.wFormatTag == 0xFFFE else f.wFormatTag
        if type_ != 3 or f.wBitsPerSample != 32:
            raise OSError("Format de mixage inattendu")
        yield format_, f
    finally:
        _ole32.CoTaskMemFree(format_)


class Facteur:
    """Envoie la dernière image à la page et jette celles en retard. Fil à part : si la page ne répond plus, la capture s'arrête quand même."""

    def __init__(self, envoyer):
        self._envoyer = envoyer
        self._image, self._a_envoyer = None, threading.Event()
        self._fil = None

    def poster(self, image):
        self._image = image
        self._a_envoyer.set()
        if self._fil is None:
            self._fil = threading.Thread(target=self._boucle, name="envoi", daemon=True)
            self._fil.start()

    def _boucle(self):
        while True:
            self._a_envoyer.wait()
            self._a_envoyer.clear()
            with contextlib.suppress(Exception):
                self._envoyer(self._image)


class Capture:
    """Écoute de la sortie par défaut. Lève une exception s'il n'y en a pas."""

    def __init__(self):
        sortie = peripherique(0)
        self._id = texte_com(sortie, IMMDevice, "GetId")
        self._client = sortie.Activate(
            IAudioClient._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioClient)
        with format_mixage(self._client) as (format_, f):
            self.frequence, self._canaux = f.nSamplesPerSec, f.nChannels
            # Mode partagé, AUDCLNT_STREAMFLAGS_LOOPBACK, tampon de 200 ms.
            self._client.Initialize(0, 0x00020000, 2_000_000, 0, format_, None)
        self._lecteur = self._client.GetService(
            IAudioCaptureClient._iid_).QueryInterface(IAudioCaptureClient)
        self._vumetre = sortie.Activate(
            IAudioMeterInformation._iid_, comtypes.CLSCTX_ALL, None
        ).QueryInterface(IAudioMeterInformation)
        self._client.Start()

    def lire(self):
        """Échantillons mono arrivés depuis le dernier appel, ou None."""
        blocs = []
        while self._lecteur.GetNextPacketSize():
            donnees, trames, drapeaux, _, _ = self._lecteur.GetBuffer()
            if drapeaux & 2:  # AUDCLNT_BUFFERFLAGS_SILENT : le contenu ne compte pas
                bloc = np.zeros(trames, np.float32)
            else:
                brut = ctypes.string_at(donnees, trames * self._canaux * 4)
                x = np.frombuffer(brut, np.float32).reshape(-1, self._canaux)
                bloc = x.sum(axis=1) / min(2, self._canaux)
            self._lecteur.ReleaseBuffer(trames)
            blocs.append(bloc)
        return np.concatenate(blocs) if blocs else None

    def perimee(self):
        """Vrai si Windows utilise maintenant une autre sortie."""
        return texte_com(peripherique(0), IMMDevice, "GetId") != self._id

    def du_son(self):
        """Vrai si la sortie joue ; marche aussi quand la capture est arrêtée."""
        return self._vumetre.GetPeakValue() > 0

    def reprendre(self):
        self._client.Start()

    def fermer(self):
        self._client.Stop()


def taille(frequence):
    """Échantillons par analyse."""
    return 4096 * max(1, round(frequence / 48000))


def reponse(liste, frequence):
    """Amplitude que ces filtres donnent à chaque raie de l'analyse."""
    n = taille(frequence)
    z = np.exp(-2j * np.pi * np.arange(n // 2 + 1) / n)
    r = np.ones(len(z))
    for b in liste:
        if b.f < 0.49 * frequence:
            num, den = coefficients(b, frequence)
            r *= np.abs(num[0] + num[1] * z + num[2] * z * z) / np.abs(den[0] + den[1] * z + den[2] * z * z)
    return r


class Analyse:
    """Hauteurs de barres, de 0 à 255, comme l'analyseur Web Audio de la maquette. bas, plage : échelle en dB, la même pour le casque et la voix."""

    def __init__(self, frequence, bas=BAS, plage=PLAGE):
        self._frequence, self._bas, self._plage = frequence, bas, plage
        self._n = n = taille(frequence)
        t = 2 * np.pi * np.arange(n) / n
        self._fenetre = 0.42 - 0.5 * np.cos(t) + 0.08 * np.cos(2 * t)
        self._lisse = np.zeros(n // 2 + 1)
        self.vider()

    def vider(self):
        self._tampon = np.zeros(self._n)

    def ajouter(self, x):
        # Un NaN resterait dans le lissage bien après la fin du son fautif.
        x = np.nan_to_num(x, nan=0, posinf=0, neginf=0)
        self._tampon = np.concatenate((self._tampon, x))[-self._n:]

    def barres(self, nombre, duree, gain=1):
        """duree : secondes depuis l'appel précédent, pour un lissage régulier."""
        self.avancer(duree)
        return self.hauteurs(nombre, gain)

    def avancer(self, duree):
        niveau = np.abs(np.fft.rfft(self._tampon * self._fenetre)) / self._n
        garde = 0.82 ** (duree * 60)  # la maquette lisse de 0,82 à 60 images par seconde
        self._lisse = garde * self._lisse + (1 - garde) * niveau

    @property
    def niveaux(self):
        """Amplitude lissée de chaque raie."""
        return self._lisse

    def hauteurs(self, nombre, gain=1):
        """gain : un nombre, ou une valeur par raie (voir reponse)."""
        db = 20 * np.log10(np.maximum(self._lisse * gain, 1e-10))
        octets = np.append(np.clip((db - self._bas) / self._plage, 0, 1) * 255, 0)
        # Une barre prend le maximum de sa plage ; au-delà du spectre, elle lit le 0 ajouté.
        bords = 20 * 1000 ** (np.arange(nombre + 1) / nombre) * self._n / self._frequence
        plages = np.empty(2 * nombre, int)
        plages[::2], plages[1::2] = bords[:-1], bords[1:] + 1
        plages = np.minimum(plages, len(octets) - 1)
        return np.maximum.reduceat(octets, plages)[::2].astype(int).tolist()


def oreille(frequence):
    """Poids de chaque raie dans le volume perçu (pondération K)."""
    f = np.fft.rfftfreq(taille(frequence), 1 / frequence)
    return reponse([OREILLE], frequence) ** 2 / (1 + (38.1 / np.maximum(f, 1)) ** 2) ** 2 * (f >= 20)


class Accord:
    """Le même cadrage pour le micro, où les deux sons sont captés : ses barres au volume perçu de sa ligne « Sans ».

    Sans lui, un réglage dont le préampli évite la saturation écraserait les barres. Mesuré, donc juste même si l'égaliseur n'agit pas.
    """

    def __init__(self, frequence):
        self._oreille, self._ecart, self._age = oreille(frequence), 0.0, 0.0

    def gain(self, apres, brut, duree):
        """Gain d'affichage des barres. apres, brut : amplitudes de chaque raie, avec et sans l'égaliseur."""
        a, b = ((x ** 2 * self._oreille).sum() for x in (apres, brut))
        if a > 1e-12 and b > 10 ** ((VOIX_NORMALE - 25) / 10):  # pendant que la voix parle, pas sur le bruit de la pièce
            self._age += duree
            self._ecart += min(1, duree / min(self._age, 1)) * (10 * np.log10(b / a) + NIVEAU_VOIX - self._ecart)
        return 10 ** (np.clip(self._ecart, -15, 15) / 20)


class Cadrage:
    """Gains d'affichage du casque : barres et ligne « Sans » au même volume à l'oreille, celui de la ligne « Sans » d'une voix normale.

    Suit lentement le son d'origine, égaliseur retiré : changer de réglage ne déplace pas l'image, et ni le préampli
    ni le volume d'une appli ne l'écrasent. Le son, lui, n'est jamais modifié.
    """

    def __init__(self, frequence):
        self._oreille = oreille(frequence)
        self._niveau, self._forme, self._age, self._bas = 0.0, None, 0.0, 0.0

    def oublier(self):
        """Après un long silence, le son suivant peut avoir un tout autre volume."""
        self._age = 0.0

    def suivre(self, niveau, applique, duree):
        """niveau : amplitude de chaque raie captée ; applique : ce qu'Equalizer APO lui a fait, préampli compris."""
        p = (niveau / applique) ** 2 * self._oreille
        total = p.sum()
        if total < 1e-12:  # rien d'audible
            return
        db = 10 * np.log10(total)
        self._bas = self._bas + duree if self._forme is not None and db < self._niveau - PORTE else 0.0
        if 0 < self._bas < PAUSE:
            return
        if self._bas or self._forme is not None and db > self._niveau + PORTE:  # autre son : ne pas traîner le niveau d'avant
            self._forme, self._age = None, 0.0
        self._age += duree
        part = min(1, duree / min(self._age, MEMOIRE))  # simple moyenne au début, puis moyenne glissante
        if self._forme is None:
            self._niveau, self._forme = db, p / total
        self._niveau += part * (db - self._niveau)
        self._forme = self._forme + part * (p / total - self._forme)

    def gains(self, applique):
        """(gain des barres, gain de la ligne « Sans »), à multiplier par le son capté."""
        if self._forme is None:
            return 1.0, 1 / applique
        sans = 10 ** ((VOIX_NORMALE + NIVEAU_VOIX - self._niveau) / 20)
        return sans / np.sqrt((self._forme * applique ** 2).sum() / self._forme.sum()), sans / applique


class Spectre:
    """Capture seulement quand la page veut des barres et que la fenêtre est visible.

    envoyer(barres) reçoit les barres, suivies d'autant de valeurs « Sans l'égaliseur » si la courbe est connue,
    et une liste vide quand la sortie disparaît.
    """

    def __init__(self, envoyer, ouvrir=Capture, reprise=1.0, sommeil=SOMMEIL):
        self._facteur = Facteur(envoyer)
        self._ouvrir, self._reprise = ouvrir, reprise
        self._sommeil = sommeil
        self._nombre, self._visible = 0, True
        self._courbe = None
        self._actif = threading.Event()
        self._verrou = threading.Lock()
        self._fil = None

    def regler(self, nombre):
        """Nombre de barres voulu, 0 pour masquer le spectre."""
        self._changer(nombre=min(1000, max(0, int(nombre))))

    def egaliseur(self, courbe):
        """(filtres, préampli) appliqués au son capturé. None : inconnus, donc pas de ligne « Sans ».

        L'élargissement n'y compte pas : il ne change pas la somme des deux côtés, la seule analysée.
        """
        self._courbe = courbe

    def montrer(self, visible):
        """Fenêtre visible ou réduite."""
        self._changer(visible=visible)

    def arreter(self):
        self._changer(nombre=0)

    def _changer(self, nombre=None, visible=None):
        with self._verrou:
            if nombre is not None:
                self._nombre = nombre
            if visible is not None:
                self._visible = visible
            if not (self._nombre and self._visible):
                self._actif.clear()
                return
            self._actif.set()
            if self._fil is None:
                self._fil = threading.Thread(target=self._boucle, name="spectre", daemon=True)
                self._fil.start()

    def _boucle(self):
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        while True:
            self._actif.wait()
            try:
                self._capturer()
            except Exception as e:  # casque débranché, aucune sortie, service audio relancé
                _journal.debug("Capture interrompue : %s", e)
                self._facteur.poster([])
                time.sleep(self._reprise)

    def _capturer(self):
        """Rend la main quand le spectre est coupé ou quand Windows change de sortie."""
        capture = self._ouvrir()
        try:
            analyse, cadrage = Analyse(capture.frequence), Cadrage(capture.frequence)
            avant = dernier_son = verifie = time.monotonic()
            vide = endormi = False
            courbe, applique, gains = None, np.ones(taille(capture.frequence) // 2 + 1), None
            change = -1.0
            echeance = time.perf_counter()
            while self._actif.is_set():
                # Cadence tenue sur une échéance ; en retard, on repart de maintenant, sans rattraper.
                echeance = max(echeance + (0.05 if endormi else 1 / IMAGES_PAR_SECONDE), time.perf_counter())
                time.sleep(max(0, echeance - time.perf_counter()))
                maintenant = time.monotonic()
                if maintenant - verifie > 1:
                    verifie = maintenant
                    if capture.perimee():
                        return
                if endormi:
                    if not capture.du_son():
                        continue
                    capture.reprendre()
                    endormi, avant, dernier_son = False, maintenant, maintenant
                    cadrage.oublier()
                son = capture.lire()
                joue = son is not None and son.any()
                if joue:
                    analyse.ajouter(son)
                    dernier_son = maintenant
                elif maintenant - dernier_son > SILENCE:
                    analyse.vider()
                nombre = self._nombre
                if not nombre:
                    return
                if self._courbe != courbe:
                    courbe = self._courbe
                    filtres, pre = courbe or ((), 0)
                    applique, change = reponse(filtres, capture.frequence) * 10 ** (pre / 20), maintenant
                analyse.avancer(maintenant - avant)
                if joue and maintenant - change > 0.5:  # juste après un changement, le son capté est encore l'ancien
                    cadrage.suivre(analyse.niveaux, applique, maintenant - avant)
                buts = cadrage.gains(applique)
                # Suit un nouveau réglage à la vitesse des barres, sinon l'image sauterait.
                garde = 0.82 ** ((maintenant - avant) * 60)
                gains = [b + (g - b) * garde for g, b in zip(gains, buts)] if gains else buts
                barres = analyse.hauteurs(nombre, gains[0])
                if courbe is not None:
                    barres += analyse.hauteurs(nombre, gains[1])
                avant = maintenant
                if any(barres) or not vide:  # en silence, un seul envoi de barres à zéro
                    self._facteur.poster(barres)
                vide = not any(barres)
                if vide and maintenant - dernier_son > self._sommeil:
                    capture.fermer()
                    endormi = True
        finally:
            with contextlib.suppress(Exception):
                capture.fermer()
