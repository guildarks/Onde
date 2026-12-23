"""Onde.exe --desinstaller, lancé par le désinstalleur avant qu'il retire les fichiers. Code 0 : il peut continuer.

Le choix « Garder mes réglages » ou « Tout supprimer » est fait avant, dans la page du désinstalleur (installeur/onde.iss).
Le son d'abord. Une étape qui échoue est dite à l'utilisateur, qui choisit de réessayer, de continuer ou d'arrêter.
"""
import contextlib
import ctypes
import os
import shutil
import time
import winreg
from pathlib import Path

from . import assistant, coupure, demarrage, ecoute, fenetre, identite, programme_apo, reglages, secours
from . import installation_apo as apo
from .batterie import headsetcontrol
from .melangeur import Melangeur

ARRETER, REESSAYER, CONTINUER = 3, 4, 5  # réponses de MessageBox


def fermer(delai=25, evenement=fenetre.FERMER, instance="Onde-instance-unique"):
    """Ferme l'Onde ouvert, proprement. Faux s'il ne se ferme pas."""
    fin = time.monotonic() + delai
    while not fenetre.reserver_instance(instance):
        fenetre.demander_ouverture(evenement)
        if time.monotonic() > fin:
            return False
        time.sleep(0.2)
    return True


class Lieux:
    """Ce qu'Onde a pu laisser sur ce PC. essai : un dossier d'essai, à la place du vrai PC."""
    def __init__(self, essai=None):
        t = Path(essai) if essai else None
        self.reglages = t / "Onde" if t else reglages.DOSSIER
        self.config = (lambda: t / "config") if t else apo.dossier_config
        self.menu = (t / "menu") if t else Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs" / identite.NOM
        racine = rf"Software\Onde-essai-{t.name}" if t else ""
        self.run = (racine + r"\Run", demarrage.NOM) if t else (demarrage.CLE, demarrage.NOM)
        self.approuve = (racine + r"\StartupApproved", demarrage.NOM) if t else (demarrage.APPROUVES, demarrage.NOM)  # noté par Windows
        self.reprise = (racine + r"\RunOnce", assistant.Systeme.REPRISE[1]) if t else assistant.Systeme.REPRISE
        self.headsetcontrol = self.reglages / "headsetcontrol" if t else headsetcontrol.FICHIER.parent
        self.noms = (f"Onde-essai-fermer-{t.name}", f"Onde-essai-{t.name}") if t else (fenetre.FERMER, "Onde-instance-unique")
        self.essai = bool(t)


def rendre_config(dossier):
    """Lignes d'Onde retirées de config.txt, réglages mis en pause ou en commentaire par Onde remis, fichiers d'Onde effacés."""
    for f in (apo.FICHIER_ONDE, apo.FICHIER_MICRO):
        apo.retirer_include(dossier, f)
    apo.remettre_en_service(dossier)
    if apo.usine_commentee(dossier):
        apo.remettre_usine(dossier)
    for f in (apo.FICHIER_ONDE, apo.FICHIER_MICRO):
        (dossier / f).unlink(missing_ok=True)
    ecoute.nettoyer(dossier)


def _oublier(cle, nom):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle, 0, winreg.KEY_SET_VALUE) as c:
            winreg.DeleteValue(c, nom)
    except FileNotFoundError:
        pass


def _boite(texte, genre):
    # Au premier plan : le désinstalleur est devant.
    return ctypes.windll.user32.MessageBoxW(None, identite.nommer(texte), f"Désinstaller {identite.NOM}", genre | 0x50000)


def demander(texte, oui):
    return _boite(texte, 0x24 | (0 if oui else 0x100)) == 6


def signaler(etape, erreur):
    return _boite(f"Cette étape a échoué : {etape}.\n\n{erreur}\n\nAbandonner : rien d'autre n'est retiré. Ignorer : continuer sans elle.", 0x32)


def desinstaller(lieux=None, silencieux=False, effacer=False, demander=demander, signaler=signaler, ouvrir=os.startfile, melangeur=Melangeur):
    """effacer : « Tout supprimer » choisi ; sinon les réglages restent. silencieux : aucune question, Equalizer APO gardé, arrêt au premier échec."""
    l = lieux or Lieux()
    oui = lambda texte, defaut: defaut if silencieux else demander(texte, defaut)

    def faire(nom, action):
        """Vrai : fait, ou ignoré par l'utilisateur."""
        while True:
            try:
                action()
                return True
            except Exception as e:
                reponse = ARRETER if silencieux else signaler(nom, e)
                if reponse != REESSAYER:
                    return reponse == CONTINUER

    def fermer_onde():
        if not fermer(evenement=l.noms[0], instance=l.noms[1]):
            raise OSError("Onde ne se ferme pas. Quitte-le par son icône près de l'horloge.")

    def son():
        if not l.essai:
            with contextlib.suppress(Exception):  # le reste du son passe avant
                coupure.rendre_apres_plantage(l.reglages / "coupure.json")
        try:
            dossier = l.config()
        except apo.ApoIntrouvable:
            return
        rendre_config(dossier)

    def volumes():
        if l.essai or silencieux or not (l.reglages / "volumes.json").is_file():
            return
        import comtypes
        comtypes.CoInitialize()
        m = melangeur(l.reglages / "volumes.json")
        m.tour()
        applis = [a["nom"] for a in m.apercu_rendre()["applis"] if a["ouverte"]]
        if applis and demander(f"Remettre le volume d'avant Onde à ces applis ouvertes ?\n\n{', '.join(applis)}\n\nLes applis fermées gardent leur volume : "
                               "il se change dans le mélangeur de Windows.", True):
            m.rendre()
            m.tour()

    def traces():
        _oublier(*l.run)
        _oublier(*l.approuve)
        _oublier(*l.reprise)
        for d in (l.headsetcontrol, l.reglages / "maj"):
            if d.is_dir():
                shutil.rmtree(d)
        if not l.essai:
            programme_apo.supprimer()

    if not (faire("fermer Onde", fermer_onde) and faire("remettre un son neutre", son) and faire("rendre les volumes", volumes)
            and faire("retirer le démarrage avec Windows et les programmes téléchargés", traces)):
        return 1
    installe = reglages.lire(l.reglages / "assistant.json") or {}
    par_onde = installe.get("par_onde") is True
    if installe.pop("version", None):  # réinstallé plus tard, même dans cette version : l'assistant revérifiera
        with contextlib.suppress(OSError):
            reglages.ecrire(l.reglages / "assistant.json", installe)
    if effacer:
        def effacer_tout():
            if l.reglages.is_dir():
                shutil.rmtree(l.reglages)
            for f in ("lnk", "cmd"):  # .cmd : avant la 0.29
                (l.menu / f"{secours.NOM}.{f}").unlink(missing_ok=True)
            if l.menu.is_dir() and not any(l.menu.iterdir()):
                l.menu.rmdir()  # sinon un dossier « Onde » vide reste dans le menu Démarrer
        if not faire("supprimer les réglages", effacer_tout):
            return 1
    if par_onde and oui("Onde avait installé Equalizer APO. Le retirer aussi ?\n\nSon propre désinstalleur s'ouvre. Il peut demander de redémarrer le PC.", False):
        def retirer():
            ouvrir(apo.selecteur().with_name("Uninstall.exe"))
        if not faire("ouvrir le désinstalleur d'Equalizer APO", retirer):
            return 1
    return 0
