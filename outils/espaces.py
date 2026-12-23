"""Met les espaces insécables du français dans la page et dans les textes de l'installeur : .venv\\Scripts\\python outils/espaces.py

À relancer après un changement de texte ; un test le rappelle. Le style et le code Pascal ne sont pas touchés.
"""
import re
import sys
from pathlib import Path

R = Path(__file__).parents[1]
sys.path.insert(0, str(R))
from onde.identite import espaces  # noqa: E402


def page(t):
    i = t.index("</style>")
    return t[:i] + espaces(t[i:])


def installeur(t):
    a, b, c = t.index("[Messages]"), t.index("[Tasks]"), t.index("[Code]")
    return t[:a] + espaces(t[a:b]) + t[b:c] + re.sub(r"'(?:[^'\n]|'')*'", lambda m: espaces(m[0]), t[c:])


if __name__ == "__main__":
    for nom, corriger in (("onde/web/index.html", page), ("installeur/onde.iss", installeur), ("installeur/Lis-moi - bêta.txt", espaces)):
        f = R / nom
        avant = f.read_bytes().decode("utf-8")
        apres = corriger(avant)
        if apres != avant:
            f.write_bytes(apres.encode("utf-8"))
        print(nom, sum(x != y for x, y in zip(avant, apres)), "espaces changées")
