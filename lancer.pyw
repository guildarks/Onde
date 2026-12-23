"""Ouvre Onde sans console. « Lancer Onde avec Windows » ajoute --cache. C'est aussi l'entrée d'Onde.exe."""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).parent))

if __name__ == "__main__":
    if "--verifier" in sys.argv:
        from onde.verification import verifier
        sys.exit(verifier(sys.argv[sys.argv.index("--verifier") + 1]))
    if "--activer" in sys.argv:  # lancé par Onde avec l'accord administrateur, sans fenêtre
        from onde.activation import executer
        sys.exit(executer(sys.argv[sys.argv.index("--activer") + 1]))
    if "--fermer" in sys.argv or "--desinstaller" in sys.argv:  # lancé par l'installeur ou le désinstalleur
        from onde.desinstallation import Lieux, desinstaller, fermer
        lieux = Lieux(sys.argv[sys.argv.index("--essai") + 1] if "--essai" in sys.argv else None)
        if "--fermer" in sys.argv:
            sys.exit(0 if fermer(evenement=lieux.noms[0], instance=lieux.noms[1]) else 1)
        sys.exit(desinstaller(lieux, silencieux="--silencieux" in sys.argv, effacer="--effacer-reglages" in sys.argv))
    from onde.fenetre import ouvrir
    ouvrir(cachee="--cache" in sys.argv, devant="--devant" in sys.argv)  # --devant : ouvert par l'installeur
