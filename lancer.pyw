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
    if "--vbcable" in sys.argv:  # case de l'installeur ; 10 : redémarrage à faire ; 4 : à faire avant de l'installer
        from onde.vbcable import Cable
        cable = Cable()
        resultat = cable.installer()
        if resultat == "fait":
            try:
                cable.garder_le_son()
            except Exception:  # installé quand même
                pass
        sys.exit({"fait": 10, "deja": 0, "refuse": 2, "redemarrer": 4}.get(resultat, 3))
    if "--ouvrir-vbcable" in sys.argv:  # lancé par Onde avec l'accord administrateur
        from onde import demarrage, vbcable
        try:
            c = vbcable.Cable()
            c.ouvrir()
            if c.installe:
                demarrage.preparer_reprise(sys.argv[sys.argv.index("--ouvrir-vbcable") + 1])
        except Exception:
            sys.exit(1)
        sys.exit(0)
    if "--reprise" in sys.argv:  # à l'ouverture de session ; sans demande en attente, ou sans vrai redémarrage, rien ne s'ouvre
        from onde import demarrage, journal
        journal.ouvrir()
        if not demarrage.prendre_reprise("".join(sys.argv[sys.argv.index("--reprise") + 1:][:1])):
            sys.exit(0)
        sys.argv.append("--devant")
    if "--fermer-surround" in sys.argv:  # l'installeur va retirer l'ancienne version ; la nouvelle reprendra la suite
        from onde.surround import arreter_veille
        sys.exit(0 if arreter_veille() else 1)
    if "--fermer" in sys.argv or "--desinstaller" in sys.argv:  # lancé par l'installeur ou le désinstalleur
        from onde.desinstallation import Lieux, desinstaller, fermer
        lieux = Lieux(sys.argv[sys.argv.index("--essai") + 1] if "--essai" in sys.argv else None)
        if "--fermer" in sys.argv:
            sys.exit(0 if fermer(evenement=lieux.noms[0], instance=lieux.noms[1]) else 1)
        sys.exit(desinstaller(lieux, silencieux="--silencieux" in sys.argv, effacer="--effacer-reglages" in sys.argv,
                              retirer_cable="--retirer-cable" in sys.argv, retirer_apo="--retirer-apo" in sys.argv))
    from onde.fenetre import ouvrir
    ouvrir(cachee="--cache" in sys.argv, devant="--devant" in sys.argv)  # --devant : ouvert par l'installeur
