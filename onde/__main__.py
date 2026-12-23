"""Onde, égaliseur audio pour Windows."""
import argparse
from pathlib import Path

from .config_apo import VOIX, Effets, generer
from .profils import FOURNIS, bandes_du_profil


def main():
    p = argparse.ArgumentParser(prog="python -m onde", description=__doc__)
    p.add_argument("--apercu", metavar="PROFIL", choices=list(FOURNIS),
                   help="affiche le onde.txt d'un profil, sans ouvrir de fenêtre ni rien écrire")
    for effet in ("basses", "voix", "largeur"):
        p.add_argument(f"--{effet}", type=int, default=0, choices=range(101), metavar="0-100",
                       help="pour l'aperçu")
    p.add_argument("--style", choices=list(VOIX), default="claire", help="style de la voix, pour l'aperçu")
    p.add_argument("--essai", metavar="DOSSIER", type=Path,
                   help="travaille dans ce dossier au lieu de la vraie config d'Equalizer APO ;"
                        " les volumes de Windows, eux, restent les vrais")
    a = p.parse_args()

    if a.apercu:
        print(generer(bandes_du_profil(a.apercu),
                      Effets(a.basses / 100, a.voix / 100, a.largeur / 100, a.style)))
        return
    from .fenetre import ouvrir
    ouvrir(a.essai)


if __name__ == "__main__":
    main()
