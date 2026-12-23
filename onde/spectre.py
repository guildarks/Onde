"""Spectre en direct de la sortie Windows par défaut, capturée en WASAPI loopback.

Le son reste en mémoire, le temps d'une analyse : rien n'est écrit sur le disque.
La capture se fait après Equalizer APO : la ligne « Sans l'égaliseur » se calcule, en divisant par la courbe appliquée.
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

from .config_apo import coefficients
from .sessions import texte_com

IMAGES_PAR_SECONDE = 60
SILENCE = 0.1  # s sans aucun paquet : WASAPI n'envoie rien quand aucune appli ne joue
ECHELLE_VOIX = {"bas": -105, "plage": 60}  # une voix est plus faible qu'une musique, surtout dans les aigus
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
    """Hauteurs de barres, de 0 à 255, comme l'analyseur Web Audio de la maquette. bas, plage : échelle en dB.

    60 dB partout, pour le casque comme pour la voix (ECHELLE_VOIX, plus bas) : un écart y a la même hauteur.
    """

    def __init__(self, frequence, bas=-90, plage=60):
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
        """(filtres, dB) appliqués au son capturé ; dB : ce qu'il faut ajouter, filtres retirés, pour le même volume. None : pas de ligne « Sans ».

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
            analyse = Analyse(capture.frequence)
            avant = dernier_son = verifie = time.monotonic()
            vide = endormi = False
            courbe = but = sans = None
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
                son = capture.lire()
                if son is not None and son.any():
                    analyse.ajouter(son)
                    dernier_son = maintenant
                elif maintenant - dernier_son > SILENCE:
                    analyse.vider()
                nombre = self._nombre
                if not nombre:
                    return
                if self._courbe != courbe:
                    courbe = self._courbe
                    but = 10 ** (courbe[1] / 20) / reponse(courbe[0], capture.frequence) if courbe else None
                barres = analyse.barres(nombre, maintenant - avant)
                if but is None:
                    sans = None
                else:  # suit un nouveau réglage à la vitesse des barres, sinon la ligne sauterait
                    sans = but if sans is None else but + (sans - but) * 0.82 ** ((maintenant - avant) * 60)
                    barres += analyse.hauteurs(nombre, sans)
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
