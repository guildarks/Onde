"""La fenêtre de DeviceSelector (Equalizer APO 1.4.2), lue par l'accessibilité de Windows et commandée par des clics.

Ses lignes se lisent bien, mais leurs actions d'accessibilité restent sans effet ; un clic envoyé
à cette seule fenêtre marche. La souris de l'utilisateur ne bouge pas. L'ordre des deux groupes (lecture, capture) et les
noms internes des contrôles ne dépendent pas de la langue.
"""
import contextlib
import ctypes
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

import comtypes
import comtypes.client
import psutil

from . import installation_apo, programme_apo, telechargement
from .activation import MODES, Echec, Ligne

_u = ctypes.WinDLL("user32", use_last_error=True)
_u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
_u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
_CASE, _BOUTON, _LISTE, _CHOIX, _LIGNE, _TEXTE = 50002, 50000, 50003, 50007, 50024, 50020


def charger():
    """Description de l'accessibilité de Windows ; Onde.exe la recrée en mémoire."""
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient
    return UIAutomationClient


def accessibilite():
    """Pour le contrôle d'Onde.exe : l'accessibilité répond-elle ? Lit seulement le bureau."""
    comtypes.CoInitialize()
    U = charger()
    return bool(comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation).GetRootElement())


def _attendre(condition, duree, quoi):
    fin = time.monotonic() + duree
    while True:
        r = condition()
        if r:
            return r
        if time.monotonic() > fin:
            raise Echec(quoi)
        time.sleep(0.1)


@contextlib.contextmanager
def ouvrir(installeur=None, delai=90, **options):
    """Lance DeviceSelector, ou l'installeur d'Equalizer APO qui le lance lui-même, et rend sa fenêtre."""
    if installeur:
        if programme_apo.effacements():  # dernier contrôle, juste avant de lancer
            raise Echec("Windows doit d'abord effacer d'anciens fichiers d'Equalizer APO. Redémarre le PC, puis recommence.")
        with telechargement.verrouille(installeur, programme_apo.EMPREINTE):
            p = subprocess.Popen([installeur, "/S"], cwd=Path(installeur).parent)
            chercher = lambda: next((q for q in psutil.process_iter(["name"]) if q.info["name"] == "DeviceSelector.exe"
                                     and p.pid in {x.pid for x in q.parents()}), None)
            f = Fenetre(_attendre(chercher, delai, "L'installeur d'Equalizer APO n'a pas ouvert DeviceSelector."), avec_controle=True)
            yield f
            try:
                code = p.wait(delai)
            except subprocess.TimeoutExpired:
                raise Echec("L'installeur d'Equalizer APO ne se termine pas.") from None
            if code not in (0, 3010):
                raise Echec(f"L'installeur d'Equalizer APO s'est arrêté (code {code}).")
    else:
        exe = installation_apo.selecteur()
        p = subprocess.Popen([str(exe)], cwd=exe.parent, **options)
        try:
            yield Fenetre(psutil.Process(p.pid))
        except Echec as e:
            if not e.valide:  # annulé : ne pas laisser sa fenêtre derrière nous
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
            raise


class Fenetre:
    def __init__(self, processus, avec_controle=False):
        self._p, self._avec_controle = processus, avec_controle
        comtypes.CoInitialize()
        self._U = U = charger()
        self._a = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        self._tout, self._du_processus = self._a.CreateTrueCondition(), self._a.CreatePropertyCondition(U.UIA_ProcessIdPropertyId, processus.pid)
        self._f = _attendre(lambda: self._avec("deviceTreeWidget"), 20, "DeviceSelector ne s'ouvre pas.")
        self._h = self._f.CurrentNativeWindowHandle
        # Assez haute pour montrer tous les appareils : ceux qui dépassent ne sont pas lisibles.
        _u.SetWindowPos(self._h, None, 40, 20, 760, max(700, _u.GetSystemMetrics(1) - 120), 0x14)
        time.sleep(0.5)

    # --- lecture

    def _fenetres(self):
        t = self._a.GetRootElement().FindAll(self._U.TreeScope_Children, self._du_processus)
        return [t.GetElement(i) for i in range(t.Length)]

    def _elements(self, f=None):
        t = (f or self._f).FindAll(self._U.TreeScope_Descendants, self._tout)
        return [t.GetElement(i) for i in range(t.Length)]

    def _avec(self, nom):
        """Fenêtre de premier niveau qui contient ce contrôle."""
        return next((f for f in self._fenetres() if any(e.CurrentAutomationId.endswith(nom) for e in self._elements(f))), None)

    def _nomme(self, nom):
        e = next((e for e in self._elements() if e.CurrentAutomationId.endswith(nom)), None)
        if e is None:
            raise Echec("Cette version de DeviceSelector n'est pas celle attendue.")
        return e

    def _motif(self, e, nom):
        p = e.GetCurrentPattern(getattr(self._U, f"UIA_{nom}PatternId"))
        return p.QueryInterface(getattr(self._U, f"IUIAutomation{nom}Pattern")) if p else None

    def _rangees(self):
        """[(Ligne, élément)]. Une rangée : connecteur (avec sa case), appareil, statut."""
        r, groupe, cellules = [], -1, [e for e in self._elements() if e.CurrentControlType == _LIGNE]
        for i, e in enumerate(cellules):
            if self._motif(e, "ExpandCollapse"):
                groupe += bool(e.CurrentName)
            elif (case := self._motif(e, "Toggle")) and i + 1 < len(cellules):
                if groupe not in (0, 1):
                    raise Echec("Cette version de DeviceSelector n'est pas celle attendue.")
                r.append((Ligne(("Render", "Capture")[groupe], e.CurrentName, cellules[i + 1].CurrentName, case.CurrentToggleState == 1), e))
        return r

    def lignes(self):
        return [l for l, _ in self._rangees()]

    def choisie(self):
        return next((l.qui for l, e in self._rangees() if self._motif(e, "SelectionItem").CurrentIsSelected), None)

    def auto(self):
        return self._motif(self._nomme("autoCheckBox"), "Toggle").CurrentToggleState == 1

    def mode(self):
        v = self._motif(self._nomme("installModeComboBox"), "Value").CurrentValue
        return next((m for m in MODES if m in v), None)

    def _boutons(self, f=None):
        """Boutons de la boîte elle-même : ceux de la barre de titre n'ont pas de position dans son contenu."""
        f = f or self._f
        barre = [e for e in self._elements(f) if e.CurrentControlType == 50026]
        r = [e for e in self._elements(f) if e.CurrentControlType == _BOUTON]
        if barre:
            b = barre[-1].CurrentBoundingRectangle
            r = [e for e in r if b.top <= (e.CurrentBoundingRectangle.top + e.CurrentBoundingRectangle.bottom) / 2 <= b.bottom]
        return r

    def _ok(self):
        return next((e for e in self._boutons() if e.CurrentName.replace("&", "") == "OK" and e.CurrentIsEnabled), None)

    def peut_valider(self):
        return self._ok() is not None

    # --- gestes

    def _clic(self, e, dx=None, f=None):
        h, r = (f or self._f).CurrentNativeWindowHandle, e.CurrentBoundingRectangle
        p = wintypes.POINT(r.left + dx if dx is not None else (r.left + r.right) // 2, (r.top + r.bottom) // 2)
        _u.ScreenToClient(h, ctypes.byref(p))
        l = (p.y & 0xFFFF) << 16 | p.x & 0xFFFF
        for message, w in ((0x200, 0), (0x201, 1), (0x202, 0)):
            _u.PostMessageW(h, message, w, l)
        time.sleep(0.3)

    def _element(self, qui):
        return next(e for l, e in self._rangees() if l.qui == qui)

    def basculer(self, qui):
        e = self._element(qui)
        r = e.CurrentBoundingRectangle
        self._clic(e, dx=(r.bottom - r.top) // 2)  # la case, carrée, à gauche de la ligne

    def choisir(self, qui):
        e = self._element(qui)
        r = e.CurrentBoundingRectangle
        self._clic(e, dx=r.right - r.left - 4)  # le bout du nom, loin de la case
        depannage = self._motif(self._nomme("troubleshootingGroupBox"), "Toggle")
        if depannage.CurrentToggleState != 1:
            depannage.Toggle()
            time.sleep(0.6)

    def basculer_auto(self):
        # Un vrai clic : l'action d'accessibilité change l'affichage de cette case, pas le réglage gardé derrière.
        self._clic(self._nomme("autoCheckBox"))

    def regler_mode(self, mode):
        self._clic(self._nomme("installModeComboBox"))
        def choix():
            for f in self._fenetres():
                if f.CurrentNativeWindowHandle != self._h:
                    for e in self._elements(f):
                        if e.CurrentControlType == _CHOIX and mode in e.CurrentName:
                            return f, e
        f, e = _attendre(choix, 5, "La liste des modes ne s'ouvre pas.")
        self._clic(e, f=f)

    def valider(self):
        self._motif(self._ok(), "Invoke").Invoke()

    def annuler(self):
        """Dernier bouton : Annuler, ou Fermer quand rien n'est changé."""
        with contextlib.suppress(Exception):
            boutons = self._boutons()
            if boutons:
                self._motif(boutons[-1], "Invoke").Invoke()

    def terminer(self, delai=90):
        """Répond aux fenêtres qui suivent, jusqu'à la fin de DeviceSelector. Rend vrai s'il faut redémarrer."""
        redemarrer, fin, messages = False, time.monotonic() + delai, []
        while self._p.is_running() and self._p.status() != psutil.STATUS_ZOMBIE:
            if time.monotonic() > fin:
                raise Echec("DeviceSelector ne se termine pas. Regarde sa fenêtre.")
            try:
                for f in self._fenetres():
                    if f.CurrentNativeWindowHandle == self._h and not f.CurrentIsEnabled:
                        continue  # une autre boîte est devant
                    ids = [e.CurrentAutomationId for e in self._elements(f)]
                    boutons = [e for e in self._boutons(f) if e.CurrentIsEnabled]
                    if any(i.endswith("troubleshootingGroupBox") for i in ids) or not boutons:
                        continue  # la fenêtre principale se ferme, ou le contrôle est en cours
                    if not any(i.endswith("statusOutputBox") for i in ids):
                        messages += [e.CurrentName for e in self._elements(f) if e.CurrentControlType == _TEXTE and e.CurrentName]
                        redemarrer |= len(boutons) == 2  # « Redémarrer maintenant ? » : non, Onde le demandera lui-même
                    self._motif(boutons[-1], "Invoke").Invoke()
            except (comtypes.COMError, AttributeError):
                pass  # la fenêtre vient de se fermer
            time.sleep(0.2)
        with contextlib.suppress(psutil.Error):
            code = self._p.wait(5)
            redemarrer |= self._avec_controle and code == 1
        self.messages = messages
        return bool(redemarrer)


def sans_droits():
    """Options d'un essai à blanc : lancé sans droits administrateur, DeviceSelector ne peut rien écrire.

    RunAsInvoker n'enlève pas les droits qu'on a déjà : refusé depuis un programme administrateur.
    """
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError("Essai à blanc refusé : ce programme a les droits administrateur.")
    return {"env": {**os.environ, "__COMPAT_LAYER": "RunAsInvoker"}}
