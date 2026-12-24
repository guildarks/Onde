"""« Couper mon micro » : coupe dans Windows le micro par défaut et celui des appels, pour toutes les applis.

Le micro n'est jamais ouvert ici : seul son bouton « muet » de Windows est lu et changé, sur demande. Un seul fil fait les appels
COM, relit l'état deux fois par seconde (il peut changer dans Windows) et reçoit le raccourci clavier. Les micros qu'Onde a coupés
sont écrits dans coupure.json avant de l'être : après un plantage, le lancement suivant sait qu'ils le sont peut-être encore.
"""
import contextlib
import ctypes
import logging
import threading
from ctypes import wintypes
from pathlib import Path

import comtypes
from pycaw.api.endpointvolume import IAudioEndpointVolume
from pycaw.api.mmdeviceapi import IMMDevice, IMMDeviceEnumerator
from pycaw.constants import CLSID_MMDeviceEnumerator

from . import reglages
from .sessions import texte_com
from .spectre import Facteur, peripherique

RELECTURE = 0.5  # s
ATTENTE = 3  # s au plus pour un geste ; Windows répond en quelques millisecondes
_journal = logging.getLogger(__name__)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_user32.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD, wintypes.DWORD]
_user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetKeyboardLayout.argtypes, _user32.GetKeyboardLayout.restype = [wintypes.DWORD], wintypes.HANDLE
_user32.ToUnicodeEx.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_char_p, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT, wintypes.HANDLE]


class Micro:
    """Un micro de Windows. Lève COMError s'il disparaît."""

    def __init__(self, appareil):
        self.id = texte_com(appareil, IMMDevice, "GetId")
        self._v = appareil.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)

    def muet(self):
        return bool(self._v.GetMute())

    def couper(self, oui):
        self._v.SetMute(oui, None)


def lire_micros():
    """Micro par défaut, puis celui des appels s'il est différent. Vide sans micro."""
    micros = []
    for role in (1, 2):  # multimédia, communications
        with contextlib.suppress(comtypes.COMError):
            m = Micro(peripherique(1, role))
            if m.id not in [x.id for x in micros]:
                micros.append(m)
    return micros


def trouver(identifiant):
    """Ce micro, même s'il n'est plus celui par défaut. None s'il n'est pas branché."""
    with contextlib.suppress(comtypes.COMError):
        return Micro(comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER).GetDevice(identifiant))


# --- Raccourci clavier

_TOUCHES = {**{v: chr(v) for v in (*range(0x30, 0x3A), *range(0x41, 0x5B))}, **{0x70 + i: f"F{i + 1}" for i in range(24)},
            **{0x60 + i: f"{i} du pavé" for i in range(10)}, 0x13: "Pause"}


def ecrit(vk, maj, tampon=None):
    """Caractère que Ctrl+Alt (AltGr) et cette touche écrivent sur ce clavier, comme « @ », ou « »."""
    etat = bytearray(256)
    etat[0x11] = etat[0x12] = 0x80
    etat[0x10] = 0x80 if maj else 0
    tampon = ctypes.create_unicode_buffer(8)
    n = _user32.ToUnicodeEx(vk, 0, bytes(etat), tampon, 8, 4, _user32.GetKeyboardLayout(0))  # 4 : ne change pas l'état du clavier
    return "" if not n or ord(tampon[0]) < 32 else tampon[0]


def verifier(r, ecrit=ecrit):
    """Raccourci contrôlé : {"ctrl", "alt", "maj", "vk"}, ou None pour aucun."""
    if r is None:
        return None
    if not isinstance(r, dict) or type(r.get("vk")) is not int or r["vk"] not in _TOUCHES:
        raise ValueError("Choisis une lettre, un chiffre, une touche F1 à F24 ou Pause, avec Ctrl ou Alt.")
    r = {k: r.get(k) is True for k in ("ctrl", "alt", "maj")} | {"vk": r["vk"]}
    if not (r["ctrl"] or r["alt"] or r["vk"] >= 0x7C or r["vk"] == 0x13):  # F13 et au-delà : touches que rien n'utilise
        raise ValueError("Ajoute Ctrl ou Alt : seule, cette touche ne servirait plus dans tes applis.")
    if r["alt"] and not r["ctrl"] and r["vk"] == 0x73:
        raise ValueError("Alt+F4 ferme les fenêtres : choisis une autre touche.")
    if r["ctrl"] and r["alt"] and (c := ecrit(r["vk"], r["maj"])):
        raise ValueError(f"Ce raccourci sert à écrire « {c} » : choisis une autre touche.")
    return r


def nom(r):
    return "" if r is None else "+".join([n for k, n in (("ctrl", "Ctrl"), ("alt", "Alt"), ("maj", "Maj")) if r[k]] + [_TOUCHES[r["vk"]]])


def poser_raccourci(r):
    """À appeler dans le fil qui recevra WM_HOTKEY. Faux : déjà pris par un autre programme."""
    _user32.UnregisterHotKey(None, 1)
    return r is None or bool(_user32.RegisterHotKey(None, 1, r["alt"] * 1 | r["ctrl"] * 2 | r["maj"] * 4 | 0x4000, r["vk"]))  # sans répétition


class Coupure:
    """envoyer(etat) prévient la page et l'icône ; annoncer(titre, texte) montre une carte."""

    def __init__(self, fichier, envoyer=lambda e: None, annoncer=lambda titre, texte: None, icone=lambda coupe: None,
                 lire=lire_micros, trouver=trouver, poser=poser_raccourci):
        self._fichier, self._facteur, self._annoncer, self._icone = Path(fichier), Facteur(envoyer), annoncer, icone
        self._lire, self._trouver, self._poser = lire, trouver, poser
        self._verrou, self._gestes, self._fil = threading.Lock(), [], None
        self._fini, self._reveil = False, _kernel32.CreateEventW(None, False, False, None)
        self._micros, self._vu, self._n = None, None, 0  # [(identifiant, muet)] ; ce que la page montre
        self._coupes, self._raccourci, self._discord = [], None, False  # micros coupés par Onde
        self._suspendu = False
        self._reste, self._refus = False, ""  # coupé depuis un plantage ; raccourci pris par un autre programme

    # --- pour la page, l'icône et la fermeture

    def etat(self):
        with self._verrou:
            return self._decrire()

    def regler(self, oui):
        """Geste de l'utilisateur, le seul qui coupe."""
        return self._faire(lambda: self._couper(oui is True))

    def basculer(self):
        return self._faire(self._basculer)

    def choisir_raccourci(self, r):
        r = verifier(r)
        return self._faire(lambda: self._changer_raccourci(r))

    @property
    def raccourci(self):
        return self._raccourci

    def suspendre(self, oui):
        """Pendant qu'on choisit une touche : le raccourci n'arriverait pas à la page, et couperait le micro."""
        self._suspendu = oui is True
        if self._raccourci:
            self._faire(self._reposer)

    def rendre(self):
        """Onde se ferme : les micros qu'il a coupés sont remis. Rien d'autre n'est touché."""
        if self._fil and self._fil.is_alive():
            self._faire(self._rendre)

    def demarrer(self):
        self._fil = threading.Thread(target=self._boucle, name="coupure du micro", daemon=True)
        self._fil.start()

    def arreter(self):
        with contextlib.suppress(OSError):
            self.rendre()
        self._fini = True
        _kernel32.SetEvent(self._reveil)
        if self._fil:
            self._fil.join(ATTENTE)

    def _faire(self, geste):
        fait, r = threading.Event(), {}
        self._gestes.append((geste, fait, r))
        _kernel32.SetEvent(self._reveil)
        if not fait.wait(ATTENTE):
            raise OSError("Windows ne répond pas pour le micro. Réessaie dans un instant.")
        if "erreur" in r:
            raise r["erreur"]
        return self.etat()

    # --- dans le fil

    def _boucle(self):
        comtypes.CoInitialize()
        try:
            self._charger()
        except Exception as e:  # fichier verrouillé, service audio pas encore prêt : le bouton doit marcher quand même
            _journal.warning("Réglages de la coupure du micro : %s", e)
        m, poignees = wintypes.MSG(), (wintypes.HANDLE * 1)(self._reveil)
        while not self._fini:
            try:
                while self._gestes:
                    geste, fait, r = self._gestes.pop(0)
                    try:
                        geste()
                    except comtypes.COMError:
                        r["erreur"] = OSError("Windows refuse de changer ce micro.")
                    except Exception as e:
                        r["erreur"] = e
                    try:
                        self.tour()
                    finally:
                        fait.set()
                self.tour()
            except Exception as e:
                _journal.warning("Coupure du micro : %s", e)
            _user32.MsgWaitForMultipleObjects(1, poignees, False, int(RELECTURE * 1000), 0x4FF)
            while _user32.PeekMessageW(ctypes.byref(m), None, 0, 0, 1):
                if m.message == 0x0312:  # WM_HOTKEY
                    try:
                        self._basculer()
                    except Exception as e:
                        _journal.warning("Raccourci du micro : %s", e)
                        self._annoncer("Micro non changé", str(e) if isinstance(e, (ValueError, OSError)) and not isinstance(e, comtypes.COMError) else "Windows refuse de changer ce micro")
        self._poser(None)

    def _charger(self):
        lu = reglages.lire(self._fichier)
        lu = lu if isinstance(lu, dict) else {}
        self._coupes = [i for i in lu["coupes"] if isinstance(i, str)] if isinstance(lu.get("coupes"), list) else []
        self._discord = lu.get("discord") is True
        with contextlib.suppress(ValueError):
            self._raccourci = verifier(lu.get("raccourci"))
        if self._raccourci and not self._poser(self._raccourci):
            self._refus = "Ce raccourci est pris par un autre programme."
        encore = [i for i in self._coupes if (m := self._trouver(i)) is None or m.muet()]
        self._reste = any(self._trouver(i) for i in encore)
        self._garder(encore)

    def _garder(self, coupes, **plus):
        """Écrit avant d'agir. Une erreur remonte : rien n'est alors coupé."""
        if coupes == self._coupes and not plus:
            return
        reglages.ecrire(self._fichier, {"coupes": coupes, "raccourci": self._raccourci, "discord": self._discord, **plus})
        self._coupes = coupes

    def _reposer(self):
        if self._suspendu:
            self._poser(None)
        else:
            self._refus = "" if self._poser(self._raccourci) else "Ce raccourci est pris par un autre programme."

    def _basculer(self):
        micros = self._lire()
        self._couper(not (micros and all(m.muet() for m in micros)))
        self.tour()

    def _couper(self, oui):
        micros = self._lire()
        if not micros:
            raise ValueError("Aucun micro détecté par Windows.")
        if oui:
            a_couper = [m for m in micros if not m.muet()]  # un micro déjà coupé ailleurs ne sera pas remis en quittant
            self._garder(self._coupes + [m.id for m in a_couper if m.id not in self._coupes])
            for m in a_couper:
                m.couper(True)
        else:
            for m in micros:
                m.couper(False)
            self._rendre()

    def _rendre(self):
        restent = []
        for i in self._coupes:
            try:
                m = self._trouver(i)
                if m is None:  # débranché : le prochain lancement préviendra
                    restent.append(i)
                elif m.muet():
                    m.couper(False)
            except comtypes.COMError:
                restent.append(i)
        self._garder(restent)

    def _changer_raccourci(self, r):
        if not self._poser(r):
            self._poser(self._raccourci)
            raise ValueError(f"{nom(r)} est déjà pris par un autre programme.")
        self._garder(self._coupes, raccourci=r)
        self._raccourci, self._refus = r, ""

    def tour(self):
        """Relit Windows. Tout changement, d'où qu'il vienne, donne une carte ; la première lecture, non."""
        micros = [(m.id, m.muet()) for m in self._lire()]
        avant = self._micros
        with self._verrou:
            self._micros = micros
        muets = dict(micros)
        if any(muets.get(i) is False for i in self._coupes):  # remis dans Windows : ne plus s'en occuper
            self._garder([i for i in self._coupes if muets.get(i) is not False])
        if self._reste:
            self._reste = any((m := self._trouver(i)) and m.muet() for i in self._coupes)
        coupe, etait = _coupe(micros), _coupe(avant or [])
        if avant is None:
            if self._reste:
                self._annoncer("Ton micro est resté coupé", "Onde l'avait coupé et n'a pas pu le remettre")
        elif micros and avant and coupe != etait:
            autre = [i for i, _ in micros] != [i for i, _ in avant]
            if coupe:
                texte = "Aucune appli ne t'entend"
                if not self._discord:  # dit une seule fois ; court, la carte n'a que deux lignes
                    texte = "Pour toutes les applis. Discord n'affichera pas son icône"
                    with contextlib.suppress(OSError):
                        self._garder(self._coupes, discord=True)
                    self._discord = True
                self._annoncer("Micro coupé", texte)
            else:
                self._annoncer("Micro actif", "Windows utilise un autre micro, qui n'est pas coupé" if autre else "Les applis t'entendent à nouveau")
        self._publier()

    def _publier(self):
        with self._verrou:
            e = self._decrire()
            if {**e, "n": 0} == self._vu:
                return
            self._vu, self._n = {**e, "n": 0}, self._n + 1
            e["n"] = self._n
        self._icone(e["coupe"] if e["present"] else None)
        self._facteur.poster(e)

    def _decrire(self):
        micros = self._micros or []
        return {"n": self._n, "present": bool(micros), "coupe": _coupe(micros), "partiel": any(m for _, m in micros) and not _coupe(micros),
                "defaut": bool(micros) and micros[0][1], "reste": self._reste, "raccourci": nom(self._raccourci), "refus": self._refus}


def _coupe(micros):
    return bool(micros) and all(muet for _, muet in micros)


def rendre_apres_plantage(fichier, trouver=trouver):
    """Désinstallation : Onde est fermé, mais un ancien plantage a pu laisser un micro coupé."""
    lu = reglages.lire(fichier)
    if isinstance(lu, dict) and lu.get("coupes"):
        comtypes.CoInitialize()
        for i in lu["coupes"]:
            with contextlib.suppress(comtypes.COMError):
                if (m := trouver(i)) and m.muet():
                    m.couper(False)
