"""Programmes ouverts : surveillance de ceux qui ont un profil, et liste à proposer."""
import ctypes
import logging
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path

import psutil

from .sessions import appli, description
from .spectre import Facteur

PERIODE = 0.2  # s entre deux regards sur les fenêtres connues
PHOTO = 1.0  # s entre deux lectures de tous les programmes, pour voir ceux qui s'ouvrent
GRACE = 0.5  # s sans fenêtre avant de dire l'appli fermée : un jeu recrée la sienne en changeant d'affichage, ou se relance
IGNOREES = {"applicationframehost.exe", "textinputhost.exe", "explorer.exe"}

_journal = logging.getLogger(__name__)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32")
_dwmapi = ctypes.WinDLL("dwmapi")


class _Processus(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
for _f in (_kernel32.Process32FirstW, _kernel32.Process32NextW):
    _f.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Processus)]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_RAPPEL = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_RAPPEL, wintypes.LPARAM]
_user32.EnumChildWindows.argtypes = [wintypes.HWND, _RAPPEL, wintypes.LPARAM]
for _f in (_user32.IsWindowVisible, _user32.GetWindowTextLengthW):
    _f.argtypes = [wintypes.HWND]
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD]
_kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


def programmes():
    """{nom en minuscules: {pid}} des programmes ouverts. Une seule photo de Windows : aucun programme n'est touché."""
    photo = _kernel32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if photo in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        p, noms = _Processus(dwSize=ctypes.sizeof(_Processus)), {}
        suite = _kernel32.Process32FirstW(photo, ctypes.byref(p))
        while suite:
            noms.setdefault(p.szExeFile.lower(), set()).add(p.th32ProcessID)
            suite = _kernel32.Process32NextW(photo, ctypes.byref(p))
    finally:
        _kernel32.CloseHandle(photo)
    if not noms:
        raise OSError("Liste des programmes vide")
    return noms


def _pid(fenetre):
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(fenetre, ctypes.byref(pid))
    return pid.value


def _compte(fenetre):
    """Vraie fenêtre, réduite comprise. Ni invisible, ni vide, ni simple outil flottant."""
    if not _user32.IsWindowVisible(fenetre) or _user32.GetWindowLongW(fenetre, -20) & 0x80:  # WS_EX_TOOLWINDOW
        return False
    r = wintypes.RECT()
    return bool(_user32.GetWindowRect(fenetre, ctypes.byref(r))) and r.right > r.left and r.bottom > r.top


class Systeme:
    """Ce que le Veilleur demande à Windows. Un seul fil appelle attendre."""

    def __init__(self):
        self.programmes = programmes
        self._poignees = {}  # pid: poignée, ou None si Windows la refuse

    def fenetres(self, pids):
        """{pid: fenêtre} pour ceux de ces programmes qui en ont une."""
        trouvees, classe = {}, ctypes.create_unicode_buffer(64)

        def voir(f, _):
            if _compte(f):
                pid = _pid(f)
                if pid in pids:
                    trouvees[pid] = f
                else:  # appli du Microsoft Store : sa fenêtre est dans celle d'ApplicationFrameHost
                    _user32.GetClassNameW(f, classe, 64)
                    if classe.value == "ApplicationFrameWindow":
                        _user32.EnumChildWindows(f, _RAPPEL(dedans), 0)
            return True

        def dedans(f, _):
            if _pid(f) in pids:
                trouvees[_pid(f)] = f
            return True
        _user32.EnumWindows(_RAPPEL(voir), 0)
        return trouvees

    def encore(self, pid, fenetre):
        return _pid(fenetre) == pid and _compte(fenetre)

    def attendre(self, pids, duree):
        """Attend cette durée, ou la fin d'un de ces programmes. Rend les pid terminés."""
        for pid in set(self._poignees) - set(pids):
            self._fermer(pid)
        for pid in pids:
            if pid not in self._poignees:
                # SYNCHRONIZE seulement : attendre sa fin, sans rien pouvoir lire ni modifier dans le programme.
                self._poignees[pid] = _kernel32.OpenProcess(0x00100000, False, pid)
        suivis = [(p, h) for p, h in self._poignees.items() if h][:64]  # limite de Windows
        if not suivis:
            time.sleep(duree)
            return set()
        liste = (wintypes.HANDLE * len(suivis))(*(h for _, h in suivis))
        r = _kernel32.WaitForMultipleObjects(len(suivis), liste, False, int(duree * 1000))
        if r == 0xFFFFFFFF:  # jamais de boucle sans pause
            time.sleep(duree)
        return {suivis[r][0]} if r < len(suivis) else set()

    def _fermer(self, pid):
        h = self._poignees.pop(pid)
        if h:
            _kernel32.CloseHandle(h)


def applis_visibles():
    """[{"exe", "nom"}] des programmes qui ont une fenêtre visible, triés par nom."""
    pids = set()

    def voir(fenetre, _):
        cachee = wintypes.DWORD()
        _dwmapi.DwmGetWindowAttribute(fenetre, 14, ctypes.byref(cachee), 4)  # DWMWA_CLOAKED
        if _user32.IsWindowVisible(fenetre) and _user32.GetWindowTextLengthW(fenetre) and not cachee.value:
            pids.add(_pid(fenetre))
            # Appli du Microsoft Store : sa vraie fenêtre est à l'intérieur de celle d'ApplicationFrameHost.
            _user32.GetClassNameW(fenetre, classe, 64)
            if classe.value == "ApplicationFrameWindow":
                _user32.EnumChildWindows(fenetre, _RAPPEL(lambda f, _: pids.add(_pid(f)) or True), 0)
        return True
    classe = ctypes.create_unicode_buffer(64)
    _user32.EnumWindows(_RAPPEL(voir), 0)
    trouvees = {}
    for pid in pids - {0, os.getpid()}:
        try:
            exe, nom = appli(pid)
        except psutil.Error:  # tout juste fermé
            continue
        if exe not in IGNOREES:
            trouvees[exe] = nom
    return sorted(({"exe": e, "nom": n} for e, n in trouvees.items()), key=lambda a: (a["nom"].lower(), a["exe"]))


def appli_du_fichier(chemin):
    chemin = Path(chemin)
    if chemin.suffix.lower() != ".exe":
        raise ValueError("Choisis un fichier .exe.")
    try:
        nom = description(str(chemin))
    except OSError:
        nom = None
    return {"exe": chemin.name.lower(), "nom": nom or chemin.stem}


class _Appli:
    """Ce qu'on sait d'une appli surveillée."""

    def __init__(self):
        self.pids = set()
        self.fenetre = None  # (pid, fenêtre) connue
        self.anciens = set()  # programmes déjà là quand elle avait une fenêtre
        self.perdue = None  # heure où elle a semblé fermée
        self.ouverte = False


class Veilleur:
    """Dit quelles applis surveillées sont ouvertes. Ne lit rien tant qu'il n'y en a aucune.

    Une appli est fermée quand son programme se termine, ou quand elle n'a plus de fenêtre. Réduite, elle en a une.
    Un programme qui n'a pas encore eu de fenêtre compte comme ouvert : il se charge.

    envoyer(etat) reçoit {"n": numéro croissant, "ouvertes": [exe]} à chaque changement.
    """

    def __init__(self, envoyer, systeme=None, periode=PERIODE, horloge=time.monotonic):
        self._facteur = Facteur(envoyer)
        self._systeme, self._periode, self._horloge = systeme or Systeme(), periode, horloge
        self._verrou = threading.Lock()
        self._applis = {}  # exe: _Appli
        self._photo = float("-inf")  # heure de la dernière lecture de tous les programmes
        self._n, self._fil = 0, None  # n reste à 0 tant que rien n'a été lu
        self._a_dire = False
        self._travail = threading.Event()

    def surveiller(self, exes):
        """Remplace la liste surveillée et rend l'état. Si la lecture échoue, le bon état sera envoyé plus tard."""
        with self._verrou:
            exes = {str(e).lower() for e in exes}
            self._applis = {e: self._applis.get(e) or _Appli() for e in exes}
            if exes:
                self._travail.set()
                if self._fil is None:
                    self._fil = threading.Thread(target=self._boucle, name="applis", daemon=True)
                    self._fil.start()
            else:
                self._travail.clear()
            self._a_dire = True
            self._photo = float("-inf")
            self._lecture()
            return self._etat()

    def etat(self):
        with self._verrou:
            return self._etat()

    def arreter(self):
        self._travail.clear()

    def tour(self, fini=False):
        """fini : un programme suivi vient de se terminer, relire sans attendre."""
        with self._verrou:
            if fini:
                self._photo = float("-inf")
            if self._lecture():
                self._facteur.poster(self._etat())

    def _lecture(self):
        """Vrai si l'état a changé. Une lecture ratée garde l'état connu."""
        avant = self._ouvertes()
        try:
            self._comparer()
        except Exception as e:
            _journal.debug("Programmes illisibles : %s", e)
            return False
        change = self._a_dire or self._ouvertes() != avant
        self._a_dire = False
        self._n += change
        return change

    def _ouvertes(self):
        return sorted(e for e, a in self._applis.items() if a.ouverte)

    def _etat(self):
        return {"n": self._n, "ouvertes": self._ouvertes()}

    def _comparer(self):
        if not self._applis:
            return
        t, s = self._horloge(), self._systeme
        perdues = False
        for a in self._applis.values():
            if a.fenetre and not s.encore(*a.fenetre):
                a.fenetre, perdues = None, True
        if not perdues and t - self._photo < PHOTO and not any(a.perdue is not None for a in self._applis.values()):
            return  # rien n'a bougé : quelques appels légers suffisent
        noms = s.programmes()
        for exe, a in self._applis.items():
            a.pids = noms.get(exe, set())
        a_chercher = {p for a in self._applis.values() if not a.fenetre for p in a.pids}
        fenetres = s.fenetres(a_chercher) if a_chercher else {}
        self._photo = t
        for a in self._applis.values():
            if not a.fenetre:
                a.fenetre = next(((p, fenetres[p]) for p in a.pids if p in fenetres), None)
            if a.fenetre:
                a.anciens = set(a.pids)
            a.anciens &= a.pids  # un numéro de programme peut resservir
            if a.fenetre or a.pids - a.anciens:
                a.ouverte, a.perdue = True, None
            elif a.ouverte:
                a.perdue = t if a.perdue is None else a.perdue
                if t - a.perdue >= GRACE:
                    a.ouverte, a.perdue = False, None

    def _boucle(self):
        while True:
            if not self._travail.is_set():
                self._systeme.attendre(set(), 0)  # rend les poignées
                self._travail.wait()
            with self._verrou:
                pids = {p for a in self._applis.values() for p in a.pids}
                doute = any(a.perdue is not None for a in self._applis.values())
            fini = self._systeme.attendre(pids, self._periode / 2 if doute else self._periode)
            if fini:
                with self._verrou:
                    for a in self._applis.values():
                        a.pids = a.pids - fini  # sa poignée est rendue au prochain tour
            self.tour(bool(fini))
