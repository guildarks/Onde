"""Fabrique Onde puis son installeur : .venv\\Scripts\\python outils/fabriquer.py [--essai] [--sortie DOSSIER] [--source DOSSIER]

--essai : installeur sans registre ni droits administrateur. --source : dossier d'Onde déjà fabriqué, à empaqueter tel quel.
Rien n'est signé ni publié ici. Il faut Inno Setup 7 dans .outils/inno (mode portable).
"""
import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

R = Path(__file__).parents[1]
sys.path.insert(0, str(R))
from onde import __version__, identite, vbcable  # noqa: E402
from outils import fabriquer_surround, telecharger_vbcable  # noqa: E402


def empaqueter(source, sortie, version=__version__, essai=False):
    iscc = R / ".outils" / "inno" / "ISCC.exe"
    if not iscc.is_file():
        sys.exit("Inno Setup manque dans .outils/inno : l'installer avec /PORTABLE=1.")
    d = {"NOM": identite.NOM, "EDITEUR": identite.EDITEUR, "VERSION": version, "SOURCE": Path(source).resolve(), "SORTIE": Path(sortie).resolve()}
    subprocess.run([str(iscc), "/Q", *(["/DESSAI"] if essai else []), *(f"/D{k}={v}" for k, v in d.items()), str(R / "installeur" / "onde.iss")], check=True)
    return Path(sortie) / f"Onde-Setup-{version}{'-essai' if essai else ''}.exe"


def lis_moi(setup, version):
    """« Lis-moi - bêta.txt », à donner avec l'installeur : version et empreinte remplies."""
    texte = (R / "installeur" / "Lis-moi - bêta.txt").read_text("utf-8")
    texte = texte.replace("{VERSION}", version).replace("{SHA256}", hashlib.sha256(Path(setup).read_bytes()).hexdigest().upper())
    (Path(setup).parent / "Lis-moi - bêta.txt").write_text(texte, "utf-8-sig", newline="\r\n")


def fabriquer(sortie):
    fabriquer_surround.fabriquer()
    telecharger_vbcable.paquet()  # s'arrête si le fichier de VB-Audio a changé
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--distpath", str(sortie),
                    "--workpath", str(R / "build"), str(R / "onde.spec")], check=True, cwd=R)
    controler(Path(sortie) / identite.NOM)
    return Path(sortie) / identite.NOM


def controler(dossier):
    """Arrête tout si des corrections personnelles sont dans la version : elles restent dans les réglages de chacun."""
    noms = [f.name for f in Path(dossier).rglob("*") if f.is_file()]
    if any("corrections-perso" in n for n in noms) or noms.count("corrections.json") != 1:
        sys.exit("Fichiers de corrections inattendus dans la version.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--essai", action="store_true")
    p.add_argument("--sortie", default=R / "dist")
    p.add_argument("--source")
    a = p.parse_args()
    source = Path(a.source) if a.source else fabriquer(a.sortie)
    if a.source and not a.essai:
        controler(source)
    version = next(re.fullmatch(r"v([\d.]+)", x.name)[1] for x in source.iterdir() if re.fullmatch(r"v[\d.]+", x.name))
    setup = empaqueter(source, a.sortie, version, a.essai)
    if not a.essai:
        lis_moi(setup, version)
    print(setup)
