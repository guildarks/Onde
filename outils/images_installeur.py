"""Dessine les images de l'installeur : .venv\\Scripts\\python outils/images_installeur.py  (à refaire si le logo ou les couleurs changent)

Mêmes couleurs, même logo et même police que la page d'Onde (index.html). Une image par taille d'affichage : Windows n'a rien à agrandir.
"""
import sys
from pathlib import Path

import clr

clr.AddReference("System.Drawing")
from System import Array, Single  # noqa: E402
from System.Drawing import Bitmap, Color, ColorTranslator, Graphics, PointF, Pen, Rectangle, SolidBrush, StringAlignment, StringFormat, Font, FontStyle, GraphicsUnit, RectangleF  # noqa: E402
from System.Drawing.Drawing2D import GraphicsPath, LinearGradientBrush, LineCap, Matrix, SmoothingMode  # noqa: E402
from System.Drawing.Imaging import ImageFormat  # noqa: E402
from System.Drawing.Text import PrivateFontCollection, TextRenderingHint  # noqa: E402

R = Path(__file__).parents[1]
sys.path.insert(0, str(R))
from onde import identite  # noqa: E402

SORTIE = R / "installeur" / "images"
FOND, SOMBRE, ENCRE, DOUX, CHAUD, CIEL = map(ColorTranslator.FromHtml, ("#38202b", "#190b12", "#fff0ea", "#d3b1b3", "#ff7a59", "#8fd3e8"))
GRANDES, PETITES = ((202, 386), (269, 515), (336, 643), (430, 824), (534, 1022)), (58, 77, 97, 124, 159)


def vague(y, de=3, n=1, demi=10, haut=5):
    """La vague du logo (index.html), répétée n fois."""
    t, x = GraphicsPath(), de
    for i in range(2 * n):
        s = -haut if i % 2 == 0 else haut
        t.AddBezier(*map(Single, (x, y, x + demi * .33, y + s, x + demi * .67, y + s, x + demi, y)))
        x += demi
    return t


def trait(g, t, couleur, epais, echelle, dx, dy):
    with_matrice = Matrix(Single(echelle), Single(0), Single(0), Single(echelle), Single(dx), Single(dy))
    t.Transform(with_matrice)
    p = Pen(couleur, Single(epais * echelle))
    p.StartCap = p.EndCap = LineCap.Round
    g.DrawPath(p, t)


def toile(l, h):
    b = Bitmap(l, h)
    g = Graphics.FromImage(b)
    g.SmoothingMode, g.TextRenderingHint = SmoothingMode.AntiAlias, TextRenderingHint.AntiAlias
    return b, g


def logo(g, echelle, dx, dy):
    trait(g, vague(9), CHAUD, 3.4, echelle, dx, dy)
    trait(g, vague(17), CIEL, 3.4, echelle, dx, dy)


def grande(l, h, polices):
    b, g = toile(l, h)
    u = l / 202
    g.FillRectangle(LinearGradientBrush(Rectangle(-1, -1, l + 2, h + 2), FOND, SOMBRE, Single(90)), -1, -1, l + 2, h + 2)
    for i in range(7):  # de larges vagues discrètes, en bas
        c = CHAUD if i % 2 == 0 else CIEL
        trait(g, vague(0, -20, 3, 42, 14 + 4 * i), Color.FromArgb(28 + 12 * i, c), 1.6, u, 0, (258 + 17 * i) * u)
    logo(g, 3.6 * u, (202 - 26 * 3.6) / 2 * u, 52 * u)
    centre = StringFormat()
    centre.Alignment = StringAlignment.Center
    titre = Font(polices[0], Single(34 * u), FontStyle.Regular, GraphicsUnit.Pixel)
    texte = Font(polices[1], Single(12.5 * u), FontStyle.Regular, GraphicsUnit.Pixel)
    g.DrawString(identite.NOM, titre, SolidBrush(ENCRE), RectangleF(Single(0), Single(148 * u), Single(l), Single(50 * u)), centre)
    g.DrawString("Le son de ton PC,\nà ton goût", texte, SolidBrush(DOUX), RectangleF(Single(0), Single(196 * u), Single(l), Single(50 * u)), centre)
    return b


def petite(c):
    b, g = toile(c, c)
    e = c / 30
    logo(g, e, 2 * e, 2 * e)
    return b


if __name__ == "__main__":
    polices = PrivateFontCollection()
    for f in ("RedHatDisplay.ttf", "RedHatText.ttf"):
        polices.AddFontFile(str(R / "onde" / "web" / "polices" / f))
    familles = {f.Name: f for f in polices.Families}
    SORTIE.mkdir(exist_ok=True)
    for l, h in GRANDES:
        grande(l, h, (familles["Onde Titre ExtraBold"], familles["Onde Texte Medium"])).Save(str(SORTIE / f"grande-{l}.png"), ImageFormat.Png)
    for c in PETITES:
        petite(c).Save(str(SORTIE / f"petite-{c}.png"), ImageFormat.Png)
    print("Images dans", SORTIE)
