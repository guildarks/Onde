"""Carte d'alerte au-dessus des autres fenêtres. Ne dépend pas des notifications de Windows.

Elle ne prend jamais le focus : ni le clavier, ni le plein écran d'un jeu en fenêtre sans bordure.
"""
import ctypes
import logging
import threading
import time
import winsound
from ctypes import wintypes
from pathlib import Path

POSITIONS = ("haut-gauche", "haut-centre", "haut-droite", "bas-gauche", "bas-centre", "bas-droite")
LARGEUR, HAUTEUR = 340, 76
OMBRE = 18  # place laissée autour de la carte pour son ombre
MARGE = 16  # entre la carte et le bord de l'écran
FONDU = 0.18  # s
DUREES = {False: 6, True: 15}  # s, alerte normale et renforcée

_POLICES = Path(__file__).parent / "web" / "polices"
from .identite import nommer

_journal = logging.getLogger(__name__)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32")
_shcore = ctypes.WinDLL("shcore")
_shell32 = ctypes.WinDLL("shell32")
_kernel32 = ctypes.WinDLL("kernel32")
_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)


class _Classe(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("proc", _PROC), ("a", ctypes.c_int), ("b", ctypes.c_int),
                ("instance", wintypes.HINSTANCE), ("icone", wintypes.HICON), ("curseur", wintypes.HANDLE),
                ("fond", wintypes.HBRUSH), ("menu", wintypes.LPCWSTR), ("nom", wintypes.LPCWSTR)]


class _Ecran(ctypes.Structure):  # MONITORINFOEXW
    _fields_ = [("taille", wintypes.DWORD), ("tout", wintypes.RECT), ("travail", wintypes.RECT),
                ("options", wintypes.DWORD), ("nom", wintypes.WCHAR * 32)]


class _Affichage(ctypes.Structure):  # DISPLAY_DEVICEW
    _fields_ = [("taille", wintypes.DWORD), ("nom", wintypes.WCHAR * 32), ("texte", wintypes.WCHAR * 128),
                ("etat", wintypes.DWORD), ("id", wintypes.WCHAR * 128), ("cle", wintypes.WCHAR * 128)]


class _Barre(ctypes.Structure):  # APPBARDATA
    _fields_ = [("taille", wintypes.DWORD), ("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                ("bord", wintypes.UINT), ("rect", wintypes.RECT), ("param", wintypes.LPARAM)]


class _Melange(ctypes.Structure):  # BLENDFUNCTION
    _fields_ = [("op", ctypes.c_ubyte), ("options", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_ubyte)]


_user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
_user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
_user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, _ENUM, wintypes.LPARAM]
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_Ecran)]
_user32.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_Affichage), wintypes.DWORD]
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.FindWindowExW.restype = wintypes.HWND
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(wintypes.UINT),
                                     ctypes.POINTER(wintypes.UINT)]
_shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(_Barre)]
_shell32.SHAppBarMessage.restype = ctypes.c_size_t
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
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
_user32.LoadCursorW.restype = wintypes.HANDLE
_user32.SetCursor.argtypes = [wintypes.HANDLE]
_user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                        ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                        wintypes.DWORD, ctypes.POINTER(_Melange), wintypes.DWORD]
_gdi32.CreateCompatibleDC.argtypes = _gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]


# --- écrans

def _ecrans():
    """Écrans en pixels réels. À appeler dans un fil réglé en « DPI par écran »."""
    trouves = []

    def voir(h, *_):
        e = _Ecran(taille=ctypes.sizeof(_Ecran))
        if not _user32.GetMonitorInfoW(h, ctypes.byref(e)):
            return True
        a, dpi = _Affichage(taille=ctypes.sizeof(_Affichage)), wintypes.UINT(96)
        # 1 : identifiant de l'écran lui-même, plus durable que « DISPLAY1 ».
        _user32.EnumDisplayDevicesW(e.nom, 0, ctypes.byref(a), 1)
        _shcore.GetDpiForMonitor(h, 0, ctypes.byref(dpi), ctypes.byref(wintypes.UINT()))
        r = lambda x: (x.left, x.top, x.right, x.bottom)
        trouves.append({"h": h, "id": a.id or e.nom, "principal": bool(e.options & 1), "nom": e.nom,
                        "tout": r(e.tout), "travail": r(e.travail), "dpi": dpi.value})
        return True
    _user32.EnumDisplayMonitors(None, None, _ENUM(voir), 0)
    return sorted(trouves, key=lambda e: (not e["principal"], e["nom"]))


def _dpi_par_ecran():
    return _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))


def ecrans():
    """[{"id", "nom"}] pour la page, l'écran principal d'abord."""
    avant = _dpi_par_ecran()
    try:
        return [{"id": e["id"], "nom": f"Écran {n}{', principal' if e['principal'] else ''}"
                                       f" ({e['tout'][2] - e['tout'][0]} × {e['tout'][3] - e['tout'][1]})"}
                for n, e in enumerate(_ecrans(), 1)]
    finally:
        if avant:
            _user32.SetThreadDpiAwarenessContext(avant)


def _zone(e):
    """Place utilisable. Une barre des tâches masquée n'est pas comptée par Windows : on lui garde sa place."""
    g, h, d, b = e["travail"]
    if _shell32.SHAppBarMessage(4, ctypes.byref(_Barre(taille=ctypes.sizeof(_Barre)))) & 1:  # masquage automatique
        for classe in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            barre = None
            while barre := _user32.FindWindowExW(None, barre, classe, None):
                r = wintypes.RECT()
                _user32.GetWindowRect(barre, ctypes.byref(r))
                epaisseur = r.bottom - r.top
                if _user32.MonitorFromWindow(barre, 2) == e["h"] and 0 < epaisseur < (r.right - r.left):
                    if r.top > (e["tout"][1] + e["tout"][3]) // 2:
                        b = min(b, e["tout"][3] - epaisseur)
                    else:
                        h = max(h, e["tout"][1] + epaisseur)
    return g, h, d, b


def placer(zone, largeur, hauteur, position, marge):
    """Coin haut gauche de la carte dans cette zone."""
    g, h, d, b = zone
    vertical, horizontal = position.split("-")
    x = {"gauche": g + marge, "centre": (g + d - largeur) // 2, "droite": d - largeur - marge}[horizontal]
    return x, h + marge if vertical == "haut" else b - hauteur - marge


# --- dessin

def _dessiner(k, titre, nom, fin, niveau, grave):
    """Image de la carte et de son ombre, à l'échelle k. Sans niveau : le signe d'Onde au lieu de la batterie."""
    import clr
    clr.AddReference("System.Drawing")
    from System.Drawing import Bitmap, Color, Font, FontStyle, Graphics, GraphicsUnit, Pen, PointF, SolidBrush, StringFormat
    from System.Drawing.Drawing2D import GraphicsPath, LineCap, SmoothingMode
    from System.Drawing.Imaging import PixelFormat
    from System.Drawing.Text import PrivateFontCollection, TextRenderingHint
    c = lambda h, a=255: Color.FromArgb(a, *bytes.fromhex(h))
    corail, bleu, encre, doux = c("ff7a59"), c("8fd3e8"), c("fff0ea"), c("d3b1b3")

    def arrondi(x, y, l, h, r):
        p, d = GraphicsPath(), 2.0 * r * k
        x, y, l, h = x * k, y * k, l * k, h * k
        for ax, ay, angle in ((x, y, 180.0), (x + l - d, y, 270.0), (x + l - d, y + h - d, 0.0), (x, y + h - d, 90.0)):
            p.AddArc(float(ax), float(ay), d, d, angle, 90.0)
        p.CloseFigure()
        return p

    image = Bitmap(round((LARGEUR + 2 * OMBRE) * k), round((HAUTEUR + 2 * OMBRE) * k), PixelFormat.Format32bppPArgb)
    g = Graphics.FromImage(image)
    g.SmoothingMode, g.TextRenderingHint = SmoothingMode.AntiAlias, TextRenderingHint.AntiAlias
    for e in range(OMBRE - 4, 0, -1):  # ombre légère : couches superposées, un peu plus basses que la carte
        g.FillPath(SolidBrush(c("000000", 7)), arrondi(OMBRE - e, OMBRE - e + 3, LARGEUR + 2 * e, HAUTEUR + 2 * e, 12 + e))
    fond = arrondi(OMBRE, OMBRE, LARGEUR, HAUTEUR, 12)
    g.FillPath(SolidBrush(c("24121b")), fond)
    trait = 2.0 if grave else 1.0
    bord = arrondi(OMBRE + trait / 2, OMBRE + trait / 2, LARGEUR - trait, HAUTEUR - trait, 12 - trait / 2)
    g.DrawPath(Pen(corail if grave else c("5a3a48"), float(trait * k)), bord)

    x, y = OMBRE + 18, OMBRE + (HAUTEUR - 21) / 2
    if niveau is None:  # les deux vagues du menu, sur 40 × 21
        for teinte, haut in ((corail, y + 4), (bleu, y + 17)):
            stylo = Pen(teinte, float(5 * k))
            stylo.StartCap = stylo.EndCap = LineCap.Round
            p = GraphicsPath()
            for i, sens in ((0, -1), (1, 1)):
                a = x + 2 + 18 * i
                p.AddBezier(*(float(v * k) for v in (a, haut, a + 6, haut + 9 * sens, a + 12, haut + 9 * sens, a + 18, haut)))
            g.DrawPath(stylo, p)
    else:  # batterie de 40 × 21, remplie selon le niveau
        couleur = corail if grave else bleu
        g.DrawPath(Pen(couleur, float(2 * k)), arrondi(x + 1, y + 1, 36, 19, 5))
        g.FillPath(SolidBrush(couleur), arrondi(x + 38.5, y + 6.5, 3, 8, 1.5))
        g.FillPath(SolidBrush(couleur), arrondi(x + 4, y + 4, max(3.0, 30 * niveau / 100), 13, min(2.5, max(3.0, 30 * niveau / 100) / 2)))

    polices = PrivateFontCollection()

    def police(fichier, nom_police, taille, style):
        try:
            polices.AddFontFile(str(_POLICES / fichier))
            famille = next(f for f in polices.Families if f.Name.startswith(nom_police))
            return Font(famille, float(taille * k), FontStyle.Regular, GraphicsUnit.Pixel)
        except Exception as e:
            _journal.warning("Police de l'alerte remplacée : %s", e)
            return Font("Segoe UI", float(taille * k), style, GraphicsUnit.Pixel)
    grande, petite = police("RedHatDisplay.ttf", "Onde Titre", 17, FontStyle.Bold), police("RedHatText.ttf", "Onde Texte", 14, FontStyle.Regular)
    serre = StringFormat(StringFormat.GenericTypographic)
    mesurer = lambda t: g.MeasureString(t, petite, PointF(0.0, 0.0), serre).Width
    gauche, place = OMBRE + 74, (LARGEUR - 74 - 40) * k
    if mesurer(nom + fin) > place:  # le niveau reste toujours lisible
        while nom and mesurer(nom + "…" + fin) > place:
            nom = nom[:-1].rstrip()
        nom += "…"
    g.DrawString(titre, grande, SolidBrush(encre), PointF(float(gauche * k), float((OMBRE + 15) * k)), serre)
    g.DrawString(nom + fin, petite, SolidBrush(doux), PointF(float(gauche * k), float((OMBRE + 40) * k)), serre)
    croix = Pen(doux, float(1.6 * k))
    croix.StartCap = croix.EndCap = LineCap.Round
    cx, cy, r = (OMBRE + LARGEUR - 21) * k, (OMBRE + 21) * k, 4.5 * k
    g.DrawLine(croix, float(cx - r), float(cy - r), float(cx + r), float(cy + r))
    g.DrawLine(croix, float(cx - r), float(cy + r), float(cx + r), float(cy - r))
    g.Dispose()
    for f in (grande, petite, polices):
        f.Dispose()
    return image


# --- fenêtre

_verrou = threading.Lock()
_cartes = {}  # hwnd: _Carte


class _Carte:
    def __init__(self, k, duree, clic=None):
        self.k, self.duree, self.clic, self.debut, self.fin = k, duree, clic, time.monotonic(), None

    def alpha(self):
        t = time.monotonic()
        if self.fin is None and t - self.debut >= self.duree - FONDU:
            self.fin = t
        if self.fin is not None:
            return max(0.0, 1 - (t - self.fin) / FONDU)
        return min(1.0, (t - self.debut) / FONDU)

    def sur_la_croix(self, l):
        x, y = ctypes.c_short(l & 0xFFFF).value / self.k - OMBRE, ctypes.c_short(l >> 16 & 0xFFFF).value / self.k - OMBRE
        return LARGEUR - 40 <= x <= LARGEUR and 0 <= y <= 40


def _peindre(hwnd, alpha, image=None, place=None):
    m = _Melange(0, 0, round(255 * alpha), 1)
    if image is None:
        _user32.UpdateLayeredWindow(hwnd, None, None, None, None, None, 0, ctypes.byref(m), 2)
        return
    from System.Drawing import Color
    dc, bitmap = _gdi32.CreateCompatibleDC(None), image.GetHbitmap(Color.FromArgb(0)).ToInt64()
    ancien = _gdi32.SelectObject(dc, bitmap)
    _user32.UpdateLayeredWindow(hwnd, None, ctypes.byref(wintypes.POINT(*place)),
                                ctypes.byref(wintypes.SIZE(image.Width, image.Height)), dc,
                                ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(m), 2)
    _gdi32.SelectObject(dc, ancien)
    _gdi32.DeleteObject(bitmap)
    _gdi32.DeleteDC(dc)


def _recevoir(hwnd, message, w, l):
    carte = _cartes.get(hwnd)
    if carte:
        if message == 0x21:  # WM_MOUSEACTIVATE : cliquer ne prend pas le focus
            return 3
        if message == 0x20:  # WM_SETCURSOR : choisi à chaque mouvement
            return 1
        if message == 0x200:
            _user32.SetCursor(_user32.LoadCursorW(None, 32649 if carte.clic or carte.sur_la_croix(l) else 32512))
            return 0
        if message == 0x202 and carte.sur_la_croix(l) or message == 0x10:
            carte.fin = carte.fin or time.monotonic()
            return 0
        if message == 0x202 and carte.clic and carte.fin is None:
            carte.fin = time.monotonic()
            threading.Thread(target=carte.clic, daemon=True).start()
            return 0
        if message == 0x113:
            a = carte.alpha()
            _peindre(hwnd, a)
            if carte.fin is not None and a <= 0:
                _user32.DestroyWindow(hwnd)
            return 0
        if message == 0x02:
            del _cartes[hwnd]
            _user32.PostQuitMessage(0)
            return 0
    return _user32.DefWindowProcW(hwnd, message, w, l)


_proc = _PROC(_recevoir)  # gardé en vie : Windows l'appelle
_classe = None


def _montrer(titre, nom, fin, niveau, grave, position, ecran, duree, clic=None):
    global _classe
    _dpi_par_ecran()
    liste = _ecrans()
    e = next((x for x in liste if x["id"] == ecran), liste[0])  # écran débranché : le principal
    k = e["dpi"] / 96
    image = _dessiner(k, titre, nom, fin, niveau, grave)
    x, y = placer(_zone(e), round(LARGEUR * k), round(HAUTEUR * k), position, round(MARGE * k))
    instance = _kernel32.GetModuleHandleW(None)
    with _verrou:
        if _classe is None:
            _classe = _Classe(proc=_proc, instance=instance, nom="OndeCarte")
            _user32.RegisterClassW(ctypes.byref(_classe))
        for ancienne in list(_cartes):
            _user32.PostMessageW(ancienne, 0x10, 0, 0)
        # Transparente, au-dessus, absente d'Alt+Tab, jamais active.
        hwnd = _user32.CreateWindowExW(0x80000 | 0x8 | 0x80 | 0x08000000, "OndeCarte", "Alerte d'Onde", 0x80000000,
                                       0, 0, 0, 0, None, None, instance, None)
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        _cartes[hwnd] = _Carte(k, duree, clic)
    _peindre(hwnd, 0, image, (x - round(OMBRE * k), y - round(OMBRE * k)))
    image.Dispose()
    _user32.ShowWindow(hwnd, 8)  # SW_SHOWNA
    _user32.SetTimer(hwnd, 1, 15, None)
    m = wintypes.MSG()
    while _user32.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
        _user32.DispatchMessageW(ctypes.byref(m))


def _lancer(*args):
    def fil():
        try:
            _montrer(*args)
        except Exception as e:
            _journal.error("Alerte non affichée : %s", e)
    threading.Thread(target=fil, name="carte", daemon=True).start()


def message(titre, nom, fin="", clic=None, position="haut-droite", ecran=None, duree=15):
    """Une phrase d'Onde. Trop longue, seule « nom » est coupée. clic : ce que fait un clic hors de la croix."""
    _lancer(nommer(titre), nom, nommer(fin), None, False, position, ecran, duree, clic)


def montrer(nom, niveau, grave=False, son=False, position="haut-droite", ecran=None, essai=False):
    """Montre la carte et rend la main tout de suite. Une nouvelle carte remplace l'ancienne."""
    _lancer("Batterie faible", nom, f" : {niveau} %{' (essai)' if essai else ''}", niveau, grave, position, ecran, DUREES[grave])
    if son:
        winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
