"""Taille de la fenêtre : petite et centrée pendant l'assistant, normale ensuite, avec un passage en douceur."""
import ctypes
import threading
import time
from ctypes import wintypes

GRANDE, PETITE, MINIMUM = (1200, 860), (820, 600), (420, 520)
DUREE = 0.35  # s

_u = ctypes.WinDLL("user32")
_u.SetThreadDpiAwarenessContext.argtypes, _u.SetThreadDpiAwarenessContext.restype = [ctypes.c_void_p], ctypes.c_void_p
_u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
_u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u.MonitorFromWindow.argtypes, _u.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HANDLE
_u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
_u.GetDpiForWindow.argtypes = _u.IsZoomed.argtypes = _u.IsWindowVisible.argtypes = _u.IsIconic.argtypes = [wintypes.HWND]


class _Ecran(ctypes.Structure):
    _fields_ = [("taille", wintypes.DWORD), ("entier", wintypes.RECT), ("utile", wintypes.RECT), ("options", wintypes.DWORD)]


def _bornes(r):
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def au_lancement(voulue, zone=None, echelle=None):
    """Taille, place au centre et minimum, en pixels d'interface : la fenêtre entre toujours dans l'écran principal, sans la barre des tâches."""
    if zone is None:
        avant = _u.SetThreadDpiAwarenessContext(-2)  # vrais pixels, comme pywebview
        try:
            r = wintypes.RECT()
            _u.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
            zone, echelle = _bornes(r), _u.GetDpiForSystem() / 96
        finally:
            _u.SetThreadDpiAwarenessContext(avant)
    place = [int(v / echelle) for v in zone[2:]]
    taille = tuple(map(min, voulue, place))
    centre = tuple(int((z + (p * echelle - t * echelle) / 2) / echelle) for z, p, t in zip(zone, place, taille))
    return taille, centre, tuple(map(min, MINIMUM, place))


def cible(rect, voulue, zone):
    """Même centre qu'avant, sans sortir de l'écran. Tout est en vrais pixels."""
    l, h = min(voulue[0], zone[2]), min(voulue[1], zone[3])
    x, y = rect[0] + (rect[2] - l) // 2, rect[1] + (rect[3] - h) // 2
    return max(zone[0], min(x, zone[0] + zone[2] - l)), max(zone[1], min(y, zone[1] + zone[3] - h)), l, h


class Taille:
    def __init__(self, poignee, petite):
        self._poignee, self._petite, self._avant = poignee, petite, None
        self._verrou, self._tour = threading.Lock(), 0

    def regler(self, petite):
        """Rend la main tout de suite. Une fenêtre agrandie en plein écran n'est pas touchée."""
        with self._verrou:
            if petite == self._petite:
                return
            self._petite = petite
            self._tour += 1
            threading.Thread(target=self._glisser, args=(petite, self._tour), name="taille", daemon=True).start()

    def _glisser(self, petite, tour):
        h = self._poignee()
        if _u.IsZoomed(h) or _u.IsIconic(h):
            return
        r, e = wintypes.RECT(), _Ecran(ctypes.sizeof(_Ecran))
        _u.GetWindowRect(h, ctypes.byref(r))
        _u.GetMonitorInfoW(_u.MonitorFromWindow(h, 2), ctypes.byref(e))
        de, k = _bornes(r), _u.GetDpiForWindow(h) / 96
        if petite:
            self._avant = de[2:]  # la taille choisie par l'utilisateur lui est rendue
        a = cible(de, [int(v * k) for v in PETITE] if petite else self._avant or [int(v * k) for v in GRANDE], _bornes(e.utile))
        anime = ctypes.c_int(1)
        _u.SystemParametersInfoW(0x1042, 0, ctypes.byref(anime), 0)  # animations coupées dans Windows : une seule étape
        debut = time.perf_counter()
        while tour == self._tour:
            t = min(1, (time.perf_counter() - debut) / DUREE) if anime.value and _u.IsWindowVisible(h) else 1
            p = 1 - (1 - t) ** 3
            _u.SetWindowPos(h, None, *(round(x + (y - x) * p) for x, y in zip(de, a)), 0x14)  # ni ordre, ni focus
            if t == 1:
                return
            time.sleep(0.012)
