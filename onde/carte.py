"""Carte d'alerte au-dessus des autres fenêtres. Ne dépend pas des notifications de Windows.

Elle ne prend jamais le focus : ni le clavier, ni le plein écran d'un jeu en fenêtre sans bordure.
"""
import ctypes
import itertools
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
LIGNE = 19  # hauteur en plus quand le texte prend deux lignes
DUREES = (5, 10, 15, 0)  # s ; 0 : jusqu'à ce qu'on la ferme
DUREE = 10
PAS = 15  # ms entre deux images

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


class _Souris(ctypes.Structure):  # CURSORINFO
    _fields_ = [("taille", wintypes.DWORD), ("options", wintypes.DWORD), ("curseur", wintypes.HANDLE), ("place", wintypes.POINT)]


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
_user32.MsgWaitForMultipleObjectsEx.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
_user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
_user32.GetCursorInfo.argtypes = [ctypes.POINTER(_Souris)]
_user32.WindowFromPoint.argtypes = [wintypes.POINT]
_user32.WindowFromPoint.restype = wintypes.HWND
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

def couper(texte, fin, large, place):
    """Une ou deux lignes. Un texte plus long encore est abrégé, jamais « fin » (le niveau de batterie). large(t) : sa largeur."""
    if large(texte + fin) <= place:
        return [texte + fin]
    mots = texte.split(" ")
    # Coupé entre deux mots ; un seul mot trop long, n'importe où. Il reste toujours de quoi remplir la seconde ligne.
    n = next((n for n in range(len(mots) - 1, 0, -1) if large(" ".join(mots[:n])) <= place), 0)
    debut, reste = " ".join(mots[:n]), " ".join(mots[n:])
    if not n:
        n = next((n for n in range(len(texte) - 1, 1, -1) if large(texte[:n]) <= place), 1)
        debut, reste = texte[:n], texte[n:]
    if large(reste + fin) > place:
        while reste and large(reste + "…" + fin) > place:
            reste = reste[:-1].rstrip()
        reste += "…"
    return [debut, reste + fin]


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
    mesure = Graphics.FromImage(Bitmap(1, 1))
    mesure.TextRenderingHint = TextRenderingHint.AntiAlias
    lignes = couper(nom, fin, lambda t: mesure.MeasureString(t, petite, PointF(0.0, 0.0), serre).Width, (LARGEUR - 74 - 34) * k)
    seul = couper(titre, "", lambda t: mesure.MeasureString(t, grande, PointF(0.0, 0.0), serre).Width, (LARGEUR - 74 - 34) * k) if not nom + fin else []
    mesure.Dispose()
    hauteur = HAUTEUR + LIGNE * (len(lignes) - 1)

    image = Bitmap(round((LARGEUR + 2 * OMBRE) * k), round((hauteur + 2 * OMBRE) * k), PixelFormat.Format32bppPArgb)
    g = Graphics.FromImage(image)
    g.SmoothingMode, g.TextRenderingHint = SmoothingMode.AntiAlias, TextRenderingHint.AntiAlias
    for e in range(OMBRE - 4, 0, -1):  # ombre légère : couches superposées, un peu plus basses que la carte
        g.FillPath(SolidBrush(c("000000", 7)), arrondi(OMBRE - e, OMBRE - e + 3, LARGEUR + 2 * e, hauteur + 2 * e, 12 + e))
    fond = arrondi(OMBRE, OMBRE, LARGEUR, hauteur, 12)
    g.FillPath(SolidBrush(c("24121b")), fond)
    trait = 2.0 if grave else 1.0
    bord = arrondi(OMBRE + trait / 2, OMBRE + trait / 2, LARGEUR - trait, hauteur - trait, 12 - trait / 2)
    g.DrawPath(Pen(corail if grave else c("5a3a48"), float(trait * k)), bord)

    x, y = OMBRE + 18, OMBRE + (hauteur - 21) / 2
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

    gauche = OMBRE + 74
    for i, ligne in enumerate(seul or [titre]):  # un titre sans texte dessous est centré, sur deux lignes au plus
        y = OMBRE + (HAUTEUR - 22 * len(seul)) / 2 + 22 * i if seul else OMBRE + 15
        g.DrawString(ligne, grande, SolidBrush(encre), PointF(float(gauche * k), float(y * k)), serre)
    for i, ligne in enumerate(lignes):
        g.DrawString(ligne, petite, SolidBrush(doux), PointF(float(gauche * k), float((OMBRE + 39 + LIGNE * i) * k)), serre)
    croix = Pen(doux, float(1.6 * k))
    croix.StartCap = croix.EndCap = LineCap.Round
    cx, cy, r = (OMBRE + LARGEUR - 21) * k, (OMBRE + 21) * k, 4.5 * k
    g.DrawLine(croix, float(cx - r), float(cy - r), float(cx + r), float(cy + r))
    g.DrawLine(croix, float(cx - r), float(cy + r), float(cx + r), float(cy - r))
    g.Dispose()
    for f in (grande, petite, polices):
        f.Dispose()
    return image


def _barre(image, k, grave, part):
    """Dessine le temps restant (de 1 à 0) en bas de la carte."""
    from System.Drawing import Color, Graphics, SolidBrush
    from System.Drawing.Drawing2D import CompositingMode
    g = Graphics.FromImage(image)
    g.CompositingMode = CompositingMode.SourceCopy
    x, y, l, h = (round(v * k) for v in (OMBRE + 18, image.Height / k - OMBRE - 9, LARGEUR - 36, 3))
    for teinte, large in (("5a3a48", l), ("ff7a59" if grave else "8fd3e8", round(l * part))):
        g.FillRectangle(SolidBrush(Color.FromArgb(255, *bytes.fromhex(teinte))), x, y, large, h)
    g.Dispose()


# --- fenêtre

_verrou = threading.Lock()
_cartes = {}  # hwnd: _Carte
_numeros = itertools.count(1)
_dernier = 0  # numéro de la carte montrée en dernier


def _pointeur():
    """(x, y) de la souris en pixels, ou None si elle est cachée, comme dans un jeu."""
    s = _Souris(taille=ctypes.sizeof(_Souris))
    return (s.place.x, s.place.y) if _user32.GetCursorInfo(ctypes.byref(s)) and s.options & 1 else None


class _Carte:
    """duree : 0, la carte reste jusqu'à ce qu'on la ferme."""

    def __init__(self, k, duree, clic=None, zone=(0, 0, 0, 0)):
        self.k, self.clic, self.zone = k, clic, zone
        self.duree, self.reste = duree, duree or None
        self.debut = self.vue = time.monotonic()
        self.fin = None
        self.depart, self.bouge = _pointeur(), False

    def dessus(self, hwnd):
        """Souris sur la carte. Une souris déjà là et jamais bougée ne compte pas : la carte resterait devant un PC sans personne."""
        p = _pointeur()
        self.bouge = self.bouge or p != self.depart
        g, h, d, b = self.zone
        return bool(p and self.bouge and g <= p[0] < d and h <= p[1] < b and _user32.WindowFromPoint(wintypes.POINT(*p)) == hwnd)

    def avancer(self, dessus):
        """Décompte, puis opacité de la carte. 0 : à fermer."""
        t = time.monotonic()
        ecoule, self.vue = min(t - self.vue, 1), t  # au plus 1 s d'un coup : au réveil du PC, la carte est encore lisible
        if self.reste is not None and not dessus:
            self.reste -= ecoule
        if self.fin is None and self.reste is not None and self.reste <= FONDU:
            self.fin = t
        if self.fin is not None:
            return max(0.0, 1 - (t - self.fin) / FONDU)
        return min(1.0, (t - self.debut) / FONDU)

    def sur_la_croix(self, l):
        x, y = ctypes.c_short(l & 0xFFFF).value / self.k - OMBRE, ctypes.c_short(l >> 16 & 0xFFFF).value / self.k - OMBRE
        return LARGEUR - 40 <= x <= LARGEUR and 0 <= y <= 40


def _peindre(hwnd, alpha, image=None, place=None):
    """image, place : absents, seule l'opacité change."""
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
        if message == 0x10:  # une nouvelle carte la remplace : jamais deux l'une sur l'autre
            _user32.DestroyWindow(hwnd)
            return 0
        if message == 0x202 and carte.sur_la_croix(l):
            carte.fin = carte.fin or time.monotonic()
            return 0
        if message == 0x202 and carte.clic and carte.fin is None:
            carte.fin = time.monotonic()
            threading.Thread(target=carte.clic, daemon=True).start()
            return 0
        if message == 0x02:
            del _cartes[hwnd]
            return 0
    return _user32.DefWindowProcW(hwnd, message, w, l)


_proc = _PROC(_recevoir)  # gardé en vie : Windows l'appelle
_classe = None


def _montrer(numero, titre, nom, fin, niveau, grave, position, ecran, duree, clic=None):
    global _classe, _dernier
    _dpi_par_ecran()
    liste = _ecrans()
    e = next((x for x in liste if x["id"] == ecran), liste[0])  # écran débranché : le principal
    k = e["dpi"] / 96
    image = _dessiner(k, titre, nom, fin, niveau, grave)
    if duree:
        _barre(image, k, grave, 1)
    ombre, large, haut = round(OMBRE * k), round(LARGEUR * k), image.Height - 2 * round(OMBRE * k)
    x, y = placer(_zone(e), large, haut, position, round(MARGE * k))
    place = x - ombre, y - ombre
    instance = _kernel32.GetModuleHandleW(None)
    with _verrou:
        if numero < _dernier:  # une carte plus récente, dessinée plus vite, est déjà là
            return
        _dernier = numero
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
        carte = _cartes[hwnd] = _Carte(k, duree, clic, (x, y, x + large, y + haut))
    try:
        _peindre(hwnd, 0, image, place)
        _user32.ShowWindow(hwnd, 8)  # SW_SHOWNA
        _suivre(hwnd, carte, image, place, grave)
    finally:  # quoi qu'il arrive, aucune carte ne reste à l'écran
        if hwnd in _cartes:
            _user32.DestroyWindow(hwnd)
        image.Dispose()


def _suivre(hwnd, carte, image, place, grave):
    """Vie de la carte. Le temps est relu à chaque tour, sans minuteur de Windows : lui attend que les autres messages soient passés."""
    m, vu = wintypes.MSG(), None
    pixels = (LARGEUR - 36) * carte.k
    while hwnd in _cartes:
        _user32.MsgWaitForMultipleObjectsEx(0, None, PAS, 0x4FF, 4)
        for _ in range(50):  # pas plus : le décompte passe quand même
            if not _user32.PeekMessageW(ctypes.byref(m), None, 0, 0, 1):
                break
            _user32.DispatchMessageW(ctypes.byref(m))
        if hwnd not in _cartes:
            return
        alpha = carte.avancer(carte.dessus(hwnd))
        if carte.fin is not None and alpha <= 0:
            _user32.DestroyWindow(hwnd)
            return
        part = max(0.0, carte.reste / carte.duree) if carte.reste is not None else 0
        nouveau = round(255 * alpha), round(pixels * part)
        if vu is None or nouveau[1] != vu[1]:
            if carte.duree:
                _barre(image, carte.k, grave, part)
            _peindre(hwnd, alpha, image, place)
        elif nouveau != vu:
            _peindre(hwnd, alpha)
        vu = nouveau


def _lancer(*args):
    numero = next(_numeros)

    def fil():
        try:
            _montrer(numero, *args)
        except Exception as e:
            _journal.error("Alerte non affichée : %s", e)
    threading.Thread(target=fil, name="carte", daemon=True).start()


def message(titre, nom, fin="", clic=None, position="haut-droite", ecran=None, duree=DUREE):
    """Une phrase d'Onde, sur deux lignes au plus. clic : ce que fait un clic hors de la croix. duree : 0, jusqu'à la croix."""
    _lancer(nommer(titre), nom, nommer(fin), None, False, position, ecran, duree, clic)


def montrer(nom, niveau, grave=False, son=False, position="haut-droite", ecran=None, essai=False, duree=DUREE):
    """Montre la carte et rend la main tout de suite. Une nouvelle carte remplace l'ancienne."""
    _lancer("Batterie faible", nom, f" : {niveau} %{' (essai)' if essai else ''}".replace(" ", "\u00a0"), niveau, grave, position, ecran, duree)
    if son:
        winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
