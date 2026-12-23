"""Dessine onde/micro-coupe.ico, l'icône près de l'horloge quand le micro est coupé : .venv\\Scripts\\python outils/icone_micro.py"""
import struct
import sys
from pathlib import Path

from images_installeur import Bitmap, Color, ColorTranslator, Graphics, GraphicsPath, LineCap, Pen, Single, SmoothingMode, SolidBrush
from System.IO import MemoryStream
from System.Drawing.Imaging import ImageFormat

TAILLES = (16, 20, 24, 32, 48, 64)


def dessiner(n):
    """Rond rouge, micro blanc barré : lisible à 16 pixels."""
    b, k = Bitmap(n, n), n / 32
    g = Graphics.FromImage(b)
    g.SmoothingMode = SmoothingMode.AntiAlias
    rouge, blanc = ColorTranslator.FromHtml("#e0301e"), Color.White
    g.FillEllipse(SolidBrush(rouge), Single(0), Single(0), Single(n - .5), Single(n - .5))

    def stylo(couleur, large):
        p = Pen(couleur, Single(large * k))
        p.StartCap = p.EndCap = LineCap.Round
        return p

    def ligne(p, *v):
        g.DrawLine(p, *(Single(x * k) for x in v))
    ligne(stylo(blanc, 8), 16, 10, 16, 15)
    arc = GraphicsPath()
    arc.AddArc(Single(8.5 * k), Single(8 * k), Single(15 * k), Single(14 * k), Single(0), Single(180))
    g.DrawPath(stylo(blanc, 2.4), arc)
    ligne(stylo(blanc, 2.4), 16, 22, 16, 26)
    ligne(stylo(rouge, 7), 7, 7, 25, 25)
    ligne(stylo(blanc, 3.2), 7, 7, 25, 25)
    g.Dispose()
    m = MemoryStream()
    b.Save(m, ImageFormat.Png)
    return bytes(m.ToArray())


if __name__ == "__main__":
    images = [dessiner(n) for n in TAILLES]
    place, tetes = 6 + 16 * len(images), b""
    for n, i in zip(TAILLES, images):
        tetes += struct.pack("<BBBBHHII", n, n, 0, 0, 1, 32, len(i), place)
        place += len(i)
    f = Path(__file__).parents[1] / "onde" / "micro-coupe.ico"
    f.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + tetes + b"".join(images))
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_bytes(images[-1] if sys.argv[1].endswith("64.png") else images[0])
    print(f, len(images), "tailles")
