"""Icône près de l'horloge : infobulle et menu."""
import ctypes
import logging
import threading
import time
from ctypes import wintypes
from pathlib import Path

ICONE = Path(__file__).parent / "onde.ico"
ICONE_COUPE = Path(__file__).parent / "micro-coupe.ico"
_RAPPEL = 0x8001  # WM_APP + 1
_OUVRIR, _QUITTER, _SURVOL, _EGALISEUR, _AUTO, _MICRO, _PROFILS = 1, 3, 4, 5, 6, 7, 100  # _PROFILS + rang du profil
_COCHE, _GRIS, _SOUS_MENU, _TRAIT = 0x8, 0x1, 0x10, 0x800

from .identite import NOM, nommer

_journal = logging.getLogger(__name__)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32")
_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _Classe(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("proc", _PROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("instance", wintypes.HINSTANCE), ("icone", wintypes.HICON), ("curseur", wintypes.HANDLE),
                ("fond", wintypes.HBRUSH), ("menu", wintypes.LPCWSTR), ("nom", wintypes.LPCWSTR)]


class _Icone(ctypes.Structure):  # NOTIFYICONDATAW
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


_shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_Icone)]
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE
_user32.RegisterClassW.argtypes = [ctypes.POINTER(_Classe)]
_user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                    wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                               wintypes.UINT]
_user32.LoadImageW.restype = wintypes.HANDLE
_user32.CreatePopupMenu.restype = wintypes.HMENU
_user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
_user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, ctypes.c_void_p]
_user32.DestroyMenu.argtypes = [wintypes.HMENU]
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]


def _couper(texte, n):
    return texte if len(texte) < n else texte[:n - 2] + "…"


class Zone:
    """Icône dans son propre fil. survoler suit la souris ; commander(demande) transmet à la page un choix du menu."""

    def __init__(self, ouvrir, quitter, survoler=lambda: None, commander=lambda demande: None, basculer_micro=lambda: None):
        self._actions = {_OUVRIR: ouvrir, _QUITTER: quitter, _SURVOL: survoler, _MICRO: basculer_micro}
        self._commander = commander
        self.menu = None  # {"profils", "profil", "coupe", "auto"}, donné par la page ; None : réglages pas encore lus
        self._souris = float("-inf")  # dernier mouvement sur l'icône
        self._texte, self._hwnd, self._icone, self._icone_coupe = NOM, None, None, None
        self._coupe = None  # micro coupé dans Windows ; None : aucun micro
        self.posee = False  # l'icône est bien à l'écran

    def demarrer(self):
        threading.Thread(target=self._boucle, name="zone", daemon=True).start()

    def texte(self, texte):
        self._texte = nommer(texte)
        if self._hwnd:
            self._envoyer(1)  # NIM_MODIFY

    def micro(self, coupe):
        if coupe != self._coupe:
            self._coupe = coupe
            if self._hwnd:
                self._envoyer(1)

    def arreter(self):
        if self._hwnd:
            _user32.PostMessageW(self._hwnd, 0x10, 0, 0)  # WM_CLOSE

    def _envoyer(self, action):
        texte = _couper(self._texte, 112) + ("\nMICRO COUPÉ" if self._coupe else "")
        d = _Icone(cbSize=ctypes.sizeof(_Icone), hWnd=self._hwnd, uID=1, uFlags=0x07, uCallbackMessage=_RAPPEL,
                   hIcon=self._icone_coupe if self._coupe and self._icone_coupe else self._icone, szTip=texte)
        return _shell32.Shell_NotifyIconW(action, ctypes.byref(d))

    def _poser(self, essais=60, pause=0.5):
        """À l'ouverture de session, la barre des tâches peut tarder. Sans icône, une fenêtre cachée serait perdue."""
        for _ in range(essais):
            if self._envoyer(0) or self._envoyer(1):  # NIM_ADD, ou déjà posée malgré un délai dépassé
                self.posee = True
                return
            time.sleep(pause)
        _journal.warning("Icône près de l'horloge impossible : la barre des tâches ne répond pas.")
        self._faire(_OUVRIR)

    def _faire(self, choix):
        # Fil à part : une action attend la fenêtre, le menu ne doit pas l'attendre.
        if choix in self._actions:
            threading.Thread(target=self._actions[choix], daemon=True).start()

    def _survol(self, t):
        """Une fois par survol : Windows envoie un message à chaque mouvement."""
        if t - self._souris > 2:
            self._faire(_SURVOL)
        self._souris = t

    @staticmethod
    def _entrees(m, coupe=None):
        """[(options, numéro ou sous-menu, nom)] du menu, et {numéro: demande} pour la page."""
        gris, m = 0 if m else _GRIS, m or {"profils": [], "profil": "", "coupe": False, "auto": False}
        profils = [(_COCHE if n == m["profil"] else 0, _PROFILS + i, n.replace("&", "&&")) for i, n in enumerate(m["profils"])]
        demandes = {_PROFILS + i: {"profil": n} for i, n in enumerate(m["profils"])}
        demandes |= {_EGALISEUR: {"coupe": not m["coupe"]}, _AUTO: {"auto": not m["auto"]}}
        return [(0, _OUVRIR, nommer("Ouvrir Onde")), (_TRAIT, 0, None),
                (_GRIS if coupe is None else 0, _MICRO, "Remettre mon micro" if coupe else "Couper mon micro"), (_TRAIT, 0, None),
                (_SOUS_MENU | gris, profils, "Profil"),
                (gris, _EGALISEUR, "Réactiver l'égaliseur" if m["coupe"] else "Couper l'égaliseur"),
                (gris | (_COCHE if m["auto"] else 0), _AUTO, "Profils automatiques"), (_TRAIT, 0, None),
                (0, _QUITTER, nommer("Quitter Onde"))], demandes

    def _construire(self, entrees):
        menu = _user32.CreatePopupMenu()
        for options, quoi, nom in entrees:
            _user32.AppendMenuW(menu, options, self._construire(quoi) if options & _SOUS_MENU else quoi, nom)
        return menu

    def _menu(self):
        entrees, demandes = self._entrees(self.menu, self._coupe)
        menu, p = self._construire(entrees), wintypes.POINT()
        _user32.GetCursorPos(ctypes.byref(p))
        _user32.SetForegroundWindow(self._hwnd)  # sinon le menu ne se ferme pas en cliquant ailleurs
        choix = _user32.TrackPopupMenu(menu, 0x100 | 0x2, p.x, p.y, 0, self._hwnd, None)  # TPM_RETURNCMD
        _user32.DestroyMenu(menu)  # et son sous-menu
        if choix in demandes:
            threading.Thread(target=self._commander, args=(demandes[choix],), daemon=True).start()
        else:
            self._faire(choix)

    def _boucle(self):
        relance = _user32.RegisterWindowMessageW("TaskbarCreated")

        def recevoir(h, message, w, l):
            if message == _RAPPEL:
                if l & 0xFFFF == 0x0200:
                    self._survol(time.monotonic())
                elif l & 0xFFFF == 0x0202:  # clic
                    self._faire(_OUVRIR)
                elif l & 0xFFFF == 0x0205:  # clic droit
                    self._menu()
                return 0
            if message == relance:  # la barre des tâches a redémarré
                self._envoyer(0)
            elif message == 0x10:
                self._envoyer(2)  # NIM_DELETE
                self._hwnd, self.posee = None, False
                _user32.DestroyWindow(h)
                _user32.PostQuitMessage(0)
                return 0
            return _user32.DefWindowProcW(h, message, w, l)
        proc = _PROC(recevoir)
        instance = _kernel32.GetModuleHandleW(None)
        classe = _Classe(proc=proc, instance=instance, nom=f"OndeZone{id(self)}")
        _user32.RegisterClassW(ctypes.byref(classe))
        self._icone = _user32.LoadImageW(None, str(ICONE), 1, 0, 0, 0x50)  # fichier, taille par défaut
        self._icone_coupe = _user32.LoadImageW(None, str(ICONE_COUPE), 1, 0, 0, 0x50)
        # Fenêtre ordinaire jamais montrée : une fenêtre « message seul » ne reçoit pas TaskbarCreated.
        self._hwnd = _user32.CreateWindowExW(0, classe.nom, "Onde", 0, 0, 0, 0, 0, None, None, instance, None)
        if not self._hwnd:
            _journal.warning("Icône près de l'horloge impossible : %s", ctypes.WinError(ctypes.get_last_error()))
            self._faire(_OUVRIR)
            return
        self._poser()
        m = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
            _user32.DispatchMessageW(ctypes.byref(m))
