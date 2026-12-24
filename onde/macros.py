"""Macros : une touche du clavier lance une action d'Onde, même en jeu et fenêtre fermée.

Windows prévient Onde pour les seules touches demandées (RegisterHotKey), comme pour le raccourci du micro. Aucun crochet clavier :
les autres touches ne sont jamais vues. Aucune touche n'est envoyée à un programme. Une touche prise ne va plus aux autres applis.
Ici, seulement les touches ; la page garde les macros et fait ce qu'elles demandent, comme pour le menu de l'icône.
"""
import contextlib
import ctypes
import logging
import queue
import threading
from ctypes import wintypes

from .coupure import _kernel32, _user32, ecrit

ATTENTE = 3  # s au plus pour un geste
_journal = logging.getLogger(__name__)
_user32.MapVirtualKeyW.argtypes, _user32.MapVirtualKeyW.restype = [wintypes.UINT, wintypes.UINT], wintypes.UINT

CONSEIL = "Prends F1 à F11, le pavé numérique, ou ajoute Ctrl ou Alt."
_CHIFFRES = {0x60 + i: f"Pavé {i}" for i in range(10)}
_SEULES = {**{0x70 + i: f"F{i + 1}" for i in range(24) if i != 11}, **_CHIFFRES,
           0x6A: "Pavé *", 0x6B: "Pavé +", 0x6D: "Pavé -", 0x6E: "Pavé .", 0x6F: "Pavé /",
           0x13: "Pause", 0x91: "Arrêt défil", 0x2D: "Inser", 0x24: "Début", 0x23: "Fin", 0x21: "Page haut", 0x22: "Page bas"}
_ECRIVENT = {v: chr(v) for v in (*range(0x30, 0x3A), *range(0x41, 0x5B))}
_PONCTUATION = (*range(0xBA, 0xC1), *range(0xDB, 0xE0), 0xE2)  # leur caractère dépend du clavier
_AVEC = {0x20: "Espace", 0x25: "Gauche", 0x26: "Haut", 0x27: "Droite", 0x28: "Bas", 0x2E: "Suppr"}


def _touche(vk):
    if vk in _PONCTUATION:
        return chr(c) if (c := _user32.MapVirtualKeyW(vk, 2) & 0xFFFF) > 32 else ""
    return _SEULES.get(vk) or _ECRIVENT.get(vk) or _AVEC.get(vk) or ""


def nom(t):
    return "+".join([n for k, n in (("ctrl", "Ctrl"), ("alt", "Alt"), ("maj", "Maj")) if t[k]] + [_touche(t["vk"])])


def verifier(t, ecrit=ecrit):
    """Touche contrôlée : {"ctrl", "alt", "maj", "vk"}. ValueError, avec la raison à afficher, si elle ne convient pas."""
    if not isinstance(t, dict) or type(t.get("vk")) is not int:
        raise ValueError(f"Cette touche ne peut pas servir. {CONSEIL}")
    t = {k: t.get(k) is True for k in ("ctrl", "alt", "maj")} | {"vk": t["vk"]}
    vk = t["vk"]
    if vk == 0x7B:
        raise ValueError("Windows garde F12 pour lui. Prends une autre touche.")
    if not _touche(vk) or t["ctrl"] and vk in (0x13, 0x91):  # avec Ctrl, le clavier envoie une autre touche
        raise ValueError(f"Cette touche ne peut pas servir. {CONSEIL}")
    if not (vk in _SEULES or t["ctrl"] or t["alt"]):
        raise ValueError(f"« {nom(t)} » seule te gênerait pour écrire. {CONSEIL}")
    if t["maj"] and vk in (*_CHIFFRES, 0x6E):  # Maj les change en flèches : Windows ne la verrait jamais
        raise ValueError("Avec Maj, le pavé numérique fait autre chose. Prends cette touche sans Maj.")
    if t["alt"] and not t["ctrl"] and vk == 0x73:
        raise ValueError("Alt+F4 ferme les fenêtres. Prends une autre touche.")
    if t["ctrl"] and t["alt"] and (vk in _ECRIVENT or vk in _PONCTUATION) and (c := ecrit(vk, t["maj"])):
        raise ValueError(f"{nom(t)} sert à écrire « {c} ». Prends une autre touche.")
    return t


def poser(numero, t):
    """À appeler dans le fil qui recevra WM_HOTKEY. Faux : Windows refuse, un autre programme l'a déjà."""
    return bool(_user32.RegisterHotKey(None, numero, t["alt"] * 1 | t["ctrl"] * 2 | t["maj"] * 4 | 0x4000, t["vk"]))  # sans répétition


def retirer(numero):
    _user32.UnregisterHotKey(None, numero)


class Macros:
    """envoyer(touche) prévient la page qu'on a appuyé. Un fil prend et rend les touches, un autre envoie."""

    def __init__(self, envoyer, poser=poser, retirer=retirer):
        self._envoyer, self._poser, self._retirer = envoyer, poser, retirer
        self._voulues, self._suspendu = [], False
        self._connues = []  # celles des macros, même coupées
        self._prises, self._numero = {}, 0  # {numéro: touche}
        self._gestes, self._fini, self._fil = [], False, None
        self._reveil = _kernel32.CreateEventW(None, False, False, None)
        self._appuis = queue.Queue(8)  # page bloquée : au-delà, les appuis sont perdus plutôt que joués bien plus tard

    # --- pour la page et la fermeture

    def regler(self, actif, touches, micro=None):
        """Prend exactement ces touches (None : pas encore choisie). Rend {indice: raison} pour celles qui ne marchent pas.

        micro : raccourci de « Couper mon micro », qui passe avant."""
        refus, voulues, pour = {}, [], {}
        for i, t in enumerate(touches):
            if t is None:
                continue
            try:
                t = verifier(t)
                if t == micro:
                    raise ValueError(f"{nom(t)} sert déjà à couper le micro. Prends une autre touche.")
                if t in voulues:
                    raise ValueError(f"{nom(t)} sert déjà. Prends une autre touche.")
            except ValueError as e:
                refus[i] = str(e)
                continue
            voulues.append(t)
            pour[i] = t
        self._connues, self._voulues = voulues, voulues if actif else []
        if self._fil or self._voulues:
            self._faire(self._accorder)
        if actif and not self._suspendu:
            refus |= {i: _refusee(t) for i, t in pour.items() if t not in self._prises.values()}
        return dict(sorted(refus.items()))

    def sert(self, touche):
        return any(all(bool(touche.get(k)) == bool(t[k]) for k in ("ctrl", "alt", "maj")) and touche.get("vk") == t["vk"] for t in self._connues)

    def suspendre(self, oui):
        """Pendant qu'on choisit une touche : une touche prise n'arriverait pas à la page."""
        self._suspendu = oui is True
        if self._fil:
            self._faire(self._accorder)

    def choisir(self, touche, autres, micro=None):
        """Touche choisie pour une macro, contrôlée puis essayée dans Windows."""
        t = verifier(touche)
        if t == micro:
            raise ValueError(f"{nom(t)} sert déjà à couper le micro. Prends une autre touche.")
        if t in [verifier(a) for a in autres if a]:
            raise ValueError(f"{nom(t)} sert déjà. Prends une autre touche.")
        r = []
        self._faire(lambda: r.append(self._essayer(t)))
        if not r[0]:
            raise ValueError(_refusee(t))
        return {"touche": t, "nom": nom(t)}

    def arreter(self):
        """Toutes les touches sont rendues. Si Onde est tué, Windows les rend lui-même."""
        self._fini = True
        _kernel32.SetEvent(self._reveil)
        if self._fil:
            self._fil.join(ATTENTE)

    def _faire(self, geste):
        if self._fini:
            return
        if self._fil is None:  # aucun fil tant qu'aucune macro n'a servi
            self._fil = threading.Thread(target=self._boucle, name="macros", daemon=True)
            self._fil.start()
            threading.Thread(target=self._transmettre, name="envoi des macros", daemon=True).start()
        fait, r = threading.Event(), []
        self._gestes.append((geste, fait, r))
        _kernel32.SetEvent(self._reveil)
        if not fait.wait(ATTENTE):
            raise OSError("Windows ne répond pas pour les macros. Réessaie dans un instant.")
        if r:
            raise r[0]

    # --- dans le fil

    def _boucle(self):
        m, poignees = wintypes.MSG(), (wintypes.HANDLE * 1)(self._reveil)
        while not self._fini:
            while self._gestes:
                geste, fait, r = self._gestes.pop(0)
                try:
                    geste()
                except Exception as e:
                    r.append(e)
                finally:
                    fait.set()
            _user32.MsgWaitForMultipleObjects(1, poignees, False, 0xFFFFFFFF, 0x4FF)
            while _user32.PeekMessageW(ctypes.byref(m), None, 0, 0, 1):
                if m.message == 0x0312:  # WM_HOTKEY
                    self._appuyer(m.wParam)
        self._voulues = []
        self._accorder()

    def _appuyer(self, numero):
        if t := self._prises.get(numero):  # rendue entre-temps : rien
            with contextlib.suppress(queue.Full):
                self._appuis.put_nowait(t)

    def _transmettre(self):
        while True:
            t = self._appuis.get()
            try:
                self._envoyer(t)
            except Exception as e:  # la page se ferme
                _journal.warning("Macro non transmise : %s", e)

    def _accorder(self):
        """Rend les touches en trop, puis prend celles qui manquent."""
        voulues = [] if self._suspendu else self._voulues
        for numero, t in list(self._prises.items()):
            if t not in voulues:
                self._retirer(numero)
                del self._prises[numero]
        for t in voulues:
            if t not in self._prises.values():
                self._numero += 1  # jamais réutilisé : un appui en attente ne lance pas une autre macro
                if self._poser(self._numero, t):
                    self._prises[self._numero] = t

    def _essayer(self, t):
        if t in self._prises.values():
            return True
        self._numero += 1
        if ok := self._poser(self._numero, t):
            self._retirer(self._numero)
        return ok


def _refusee(t):
    return f"Windows refuse {nom(t)} : un autre programme s'en sert déjà. Prends une autre touche."
