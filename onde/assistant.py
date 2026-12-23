"""Assistant d'installation : Equalizer APO, activation, réglages déjà présents, « Tu entends ? ».

L'étape est enregistrée à chaque réponse. Sans réponse, rien ne change et la question revient à la prochaine ouverture.
Assistant décide ; Systeme agit sur Windows, et se remplace par un faux pour les essais.
"""
import logging
import os
import subprocess
import threading
import winreg
from datetime import datetime
from pathlib import Path

from . import __version__, activation, demarrage, elevation, identite, programme_apo, reglages, secours, son, sorties
from . import installation_apo as apo
from .config_apo import generer

_journal = logging.getLogger(__name__)
# Étape -> numéro montré, sur 4, ou 5 avec le micro (Discord). Equalizer APO déjà installé : la première ne compte pas.
PAS = {"nettoyer": 1, "apo": 1, "activer": 2, "manuel": 2, "config": 2, "redemarrer": 2, "ecoute": 3, "verifier": 3, "mode": 3, "desactiver": 3,
       "difference": 4, "sans_effet": 4, "discord": 5, "guide": 5}
SFX = "SFX/MFX"
COMPARER = ("difference", "sans_effet")
ECOUTES = ("ecoute", "verifier", *COMPARER)  # étapes où la musique peut jouer


class Assistant:
    def __init__(self, fichier, systeme, publier=lambda etat: None):
        self._fichier, self._s, self._publier = Path(fichier), systeme, publier
        self._verrou = threading.RLock()
        self._occupe, self._avance, self._message, self._controle = None, None, None, False
        self._a_montrer = False
        lu = reglages.lire(self._fichier)
        systeme.essai.publier = lambda: self._publier(self.etat())  # la musique s'est arrêtée seule
        self._d = lu if isinstance(lu, dict) and lu.get("etape") in (*PAS, "accueil", "fin") else {"etape": "accueil"}
        if self._d["etape"] == "redemarrer" and abs(self._s.demarre_a() - self._d.get("demarre", 0)) > 60:
            self._aller("ecoute")  # le PC a bien redémarré depuis
        if self._d["etape"] == "nettoyer":
            if not self._s.a_effacer():
                self._apres_nettoyage()
            elif abs(self._s.demarre_a() - self._d.get("demarre", 0)) > 60:
                self._message = "Windows n'a pas encore tout effacé. Choisis bien « Redémarrer », pas « Arrêter »."
        if self._d["etape"] == "config":  # Onde fermé pendant la question, ou question posée par une version d'avant la 0.32
            try:
                self._vers_config()
            except (OSError, ValueError, apo.ApoIntrouvable):
                _journal.exception("Assistant")  # la question reste

    # --- lancement

    def accueillir(self, premiere):
        """À chaque lancement : faut-il ouvrir l'assistant ? Oui la première fois (premiere : aucun réglage encore), et après une
        installation ou une mise à jour s'il reste quelque chose à régler. Tant que rien n'est répondu, la question revient."""
        with self._verrou:
            d = self._d
            if d["etape"] in ("accueil", "fin") and not premiere and d.get("version") != __version__:
                if d.get("resultat") in (None, "ok", "plus_tard") and not self._tout_regle():
                    self._d = {k: v for k, v in d.items() if k in ("par_onde", "modes")} | {"etape": "accueil"}  # écrit à la première réponse
                    self._a_montrer = True
                else:
                    self._aller(d["etape"], version=__version__)
            self._a_montrer |= premiere and self._d["etape"] == "accueil"

    def ouvert_au_lancement(self):
        return self.en_attente() or self._a_montrer

    def _tout_regle(self):
        try:
            s = self._s.sortie()
            return self._s.apo_present() and self._s.branche() and bool(not s or s["apo"] or self._s.modes())
        except (OSError, ValueError):
            _journal.exception("Assistant")
            return True  # dans le doute, ne pas déranger

    # --- état

    def en_attente(self):
        """Commencé et pas fini : la page s'ouvre sur la question elle-même, et n'en sort pas sans réponse."""
        return self._d["etape"] in PAS

    def _pas(self):
        """[numéro, total] pendant l'installation. Rien pour un simple test du son."""
        etape = self._d["etape"]
        if etape not in PAS or self._d.get("test") or self._d.get("seul"):
            return None
        sans_apo = 0 if etape in ("nettoyer", "apo") or self._d.get("installer") else 1
        micro = PAS[etape] == 5 or any(x.get("famille") == "Capture" for x in self._d.get("demandes", []))
        return [PAS[etape] - sans_apo, 4 + micro - sans_apo]

    def etat(self):
        with self._verrou:
            e = {"etape": self._d["etape"], "occupe": self._occupe, "controle": self._controle, "avance": self._avance, "message": self._message,
                 "attente": self.en_attente(), "montrer": self._a_montrer and self._d["etape"] == "accueil", "resultat": self._d.get("resultat"),
                 "changements": self._d.get("changements", []), "pas": self._pas(),
                 "test": self._d.get("test", False), "seul": self._d.get("seul", False)}
        if e["occupe"]:
            return e
        try:
            e |= self._details(e["etape"])
        except (OSError, ValueError) as x:
            e["message"] = e["message"] or str(x)
        return e

    def _details(self, etape):
        if etape in ("accueil", "apo"):
            return {"apo": self._s.apo_present(), "infos": programme_apo.infos()}
        if etape in ("activer", "manuel"):
            return {"appareils": self._s.appareils(), "demandes": self._d.get("demandes", [])}
        if etape == "config":
            return {"lignes": self._s.lignes()}
        if etape in ("ecoute", "verifier", "mode", "desactiver", "difference", "sans_effet"):
            s = self._s.sortie()
            return {"sortie": s, "essaye": self._deja_sfx_mfx(s), "essai": self._s.essai.etat()}
        if etape == "fin":
            return {"appareils": self._s.appareils(), "branche": self._s.branche(), "branche_micro": self._s.branche(True),
                    "pause_auto": self._d.get("pause_auto", False)}
        return {}

    def _deja_sfx_mfx(self, sortie):
        """Par Onde, ou parce que DeviceSelector l'a choisi : le proposer encore ne servirait à rien."""
        return self._d.get("mode", False) or (sortie or {}).get("effets") == SFX

    def _aller(self, etape, **suite):
        if etape != self._d.get("etape"):
            self._s.essai.arreter()  # et onde.txt est rendu
        self._d |= {"etape": etape, **suite}
        reglages.ecrire(self._fichier, self._d)

    def _finir(self, resultat):
        for k in ("test", "seul", "changements"):
            self._d.pop(k, None)
        self._aller("fin", resultat=resultat, version=__version__)

    # --- surveillance

    def surveiller(self):
        """Appelé toutes les 3 s : un appareil coché a-t-il changé de mode, par DeviceSelector ouvert à la main ou autrement ?

        Le dernier mode vu est enregistré : un changement fait pendant qu'Onde était fermé est donc vu aussi.
        """
        with self._verrou:
            if self._occupe:
                return
            avant = self._d.get("modes") or {}
            try:
                lus = self._s.modes()
                if lus == avant or self._s.selecteur_ouvert():  # DeviceSelector essaie plusieurs modes : attendre sa fin
                    return
                changements = activation.changements(avant, lus)
                if not changements:
                    self._aller(self._d["etape"], modes=lus)
                    return
                if self._d["etape"] in ("accueil", "fin"):
                    self._aller("ecoute", modes=lus, changements=changements, seul=True)
                else:
                    self._aller(self._d["etape"], modes=lus, changements=changements)
            except OSError:
                return  # relu dans 3 s
        self._publier(self.etat())

    # --- réponses

    def faire(self, action, valeur=None):
        """Réponse de la page. Une réponse qui ne correspond pas à l'étape affichée est ignorée."""
        with self._verrou:
            f = getattr(self, f"_{self._d['etape']}_{action}", None) or getattr(self, f"_tout_{action}", None)
            if self._occupe or not isinstance(action, str) or f is None:
                return self.etat()
            self._message = None
            f(valeur)
        return self.etat()

    def essai(self, geste=None, valeur=None):
        """La musique de « Tu entends ? ». Elle ne joue que pendant ces étapes, et s'arrête en les quittant."""
        with self._verrou:
            e, etape = self._s.essai, self._d["etape"]
            if geste == "volume":
                e.regler(valeur)
            elif geste == "arreter":
                e.arreter()
            elif not self._occupe and etape in ECOUTES:
                if geste == "jouer":
                    e.jouer(etape in COMPARER)
                elif geste == "avec" and etape in COMPARER:
                    e.choisir(valeur is True)
            return e.etat()

    def compare(self):
        """Vrai tant que l'essai du son pilote onde.txt."""
        return self._s.essai.pose()

    def silence(self, dire=True):
        """Fenêtre cachée, ou Onde qui se ferme (dire=False). Sans le verrou : ne jamais attendre un travail en cours."""
        joue = self._s.essai.etat()["joue"]
        self._s.essai.arreter()
        if joue and dire:
            threading.Thread(target=lambda: self._publier(self.etat()), daemon=True).start()

    def _long(self, texte, travail, controle=False):
        """Travail lent dans un fil à part ; la page suit par etat(). controle : DeviceSelector va essayer des modes, la page en prévient."""
        self._s.essai.arreter()
        self._occupe, self._avance, self._controle = texte, None, controle

        def fil():
            suite = None
            try:
                suite = travail()
            except (programme_apo.Refuse, activation.Echec, apo.ApoIntrouvable, OSError, ValueError) as e:
                self._message = str(e)
            except Exception as e:
                _journal.exception("Assistant")
                self._message = f"Imprévu : {e}"
            with self._verrou:
                self._occupe = self._avance = None
                if suite:
                    try:
                        suite()
                    except (OSError, ValueError, apo.ApoIntrouvable) as e:
                        self._message = str(e)
            self._publier(self.etat())
        threading.Thread(target=fil, name="assistant", daemon=True).start()

    def _tout_recommencer(self, _):
        self._d = {k: v for k, v in self._d.items() if k in ("par_onde", "modes")}
        self._aller("accueil")

    def _tout_arreter(self, _):
        """Seulement un test demandé depuis Paramètres ou l'Aide, jamais l'installation."""
        if self._d.get("test"):
            self._finir(self._d.get("resultat") or "plus_tard")

    # accueil et Equalizer APO
    def _accueil_commencer(self, _=None):
        if not self._attendre_effacement():
            self._aller("activer" if self._s.apo_present() else "apo")

    # Anciens fichiers d'Equalizer APO encore à effacer : l'installer avant le redémarrage lui ferait perdre les nouveaux.
    def _attendre_effacement(self, retour=None):
        if not self._s.a_effacer():
            return False
        self._aller("nettoyer", retour=retour, demarre=self._s.demarre_a())
        return True

    def _apres_nettoyage(self):
        if self._d.pop("retour", None) and not self._s.apo_present():
            self._aller("activer")  # le fichier était déjà téléchargé
        else:
            self._accueil_commencer()

    def _accueil_plus_tard(self, _):
        self._finir("plus_tard")

    def _accueil_tester(self, _):
        """« Refaire le test du son » : rien d'autre n'est touché."""
        for k in ("mode", "changements", "seul"):
            self._d.pop(k, None)
        self._aller("ecoute", test=True)
    _fin_tester = _accueil_tester

    def _apo_telecharger(self, _):
        if self._attendre_effacement():
            return

        def travail():
            self._s.telecharger(lambda part: setattr(self, "_avance", part))
            return lambda: self._aller("activer", installer=True)
        self._long("Téléchargement d'Equalizer APO…", travail)

    def _apo_choisir(self, _):
        if self._attendre_effacement():
            return

        def travail():
            if self._s.choisir():
                return lambda: self._aller("activer", installer=True)
        self._long("Vérification du fichier…", travail)

    def _apo_sans(self, _):
        self._finir("sans_apo")

    # activation
    def _activer_retour(self, _):
        self._aller("accueil")

    def _activer_activer(self, micro):
        a, installer = self._s.appareils(), self._d.get("installer", False) and not self._s.apo_present()
        if not a["Render"]:
            self._message = "Aucune sortie audio détectée. Branche ton casque, puis réessaie."
            return
        if installer and self._attendre_effacement("activer"):
            return
        voulus = [x for x in (a["Render"], a["Capture"] if micro is True else None) if x]
        demandes = [{**x, "actif": True, "mode": None} for x in voulus if not x["apo"]]
        self._d["demandes"] = voulus
        if not demandes and not installer:
            self._vers_config()  # déjà actif : rien à changer, et surtout pas son mode
            return

        def travail():
            self._s.sauver([x for x in a.values() if x])
            try:
                redemarrer = self._activer(demandes, installer)
            finally:
                if installer and self._s.apo_present():
                    self._d["par_onde"] = True  # la désinstallation d'Onde pourra proposer de le retirer
            return lambda: self._apres_activation(redemarrer)
        self._long("Installation d'Equalizer APO…" if installer else "Activation d'Equalizer APO…", self._ou_a_la_main(travail), controle=True)

    def _ou_a_la_main(self, travail):
        def f():
            try:
                return travail()
            except activation.Echec as e:
                self._message, redemarrer = str(e), e.redemarrer
                return lambda: self._aller("manuel" if self._s.apo_present() else "apo", redemarrage=redemarrer)
        return f

    def _activer(self, demandes, installer):
        """Par DeviceSelector. Un mode qu'il a changé sans qu'on le demande est gardé pour être expliqué."""
        redemarrer, changements = self._s.activer(demandes, installer)
        self._d |= {"modes": self._s.modes(), "changements": changements}
        return redemarrer

    def _apres_activation(self, redemarrer):
        manquants = self._manquants()
        if manquants:
            self._message = f"Equalizer APO n'est pas actif sur {' ni sur '.join(manquants)}."
            self._aller("manuel", redemarrage=redemarrer)
        else:
            self._vers_config(redemarrage=redemarrer)

    def _manquants(self):
        a = self._s.appareils()
        return [f"« {x['nom']} »" for x in self._d.get("demandes", []) if not (a[x["famille"]] or {}).get("apo")]

    def _manuel_ouvrir(self, _):
        self._s.ouvrir_selecteur()

    def _manuel_verifier(self, _):
        self._apres_activation(self._d.get("redemarrage", False))

    def _manuel_passer(self, _):
        self._vers_config()

    # réglages déjà présents
    def _vers_config(self, **suite):
        """Fichier d'usine d'un Equalizer APO installé par Onde : mis en pause sans question. Une vraie config personnelle : question."""
        self._aller("config", **suite)  # d'abord : en cas d'échec, la question reste
        if self._d.get("par_onde") and self._s.config_d_usine():
            self._d["pause_auto"] = True
            self._brancher(True)

    def _config_garder(self, _):
        self._brancher(False)

    def _config_pause(self, _):
        self._brancher(True)

    def _config_rien(self, _):
        self._apres_config(False)

    def _brancher(self, pause):
        self._s.brancher(pause, any(x["famille"] == "Capture" for x in self._d.get("demandes", [])))
        self._apres_config(True)

    def _apres_config(self, branche):
        if self._d.pop("redemarrage", False):
            self._d["branche"] = branche
            self._vers_redemarrage()
        else:
            self._aller("ecoute", branche=branche)

    # redémarrage : jamais sans un clic
    def _vers_redemarrage(self):
        self._aller("redemarrer", demarre=self._s.demarre_a())

    def _redemarrer_redemarrer(self, _):
        self._s.reprendre_apres_redemarrage()
        self._s.redemarrer()
    _nettoyer_redemarrer = _redemarrer_redemarrer

    # « Tu entends ? »
    def _ecoute_oui(self, _):
        if self._d.get("seul"):  # la question ne venait que d'un changement de mode
            self._finir("ok")
        elif self._d.get("branche", True) and self._s.branche():
            self._d.pop("changements", None)
            self._aller("difference")
        else:
            self._finir("non_branche")
    _verifier_oui = _ecoute_oui

    def _ecoute_non(self, _):
        self._aller("verifier")

    def _verifier_non(self, _):
        s = self._s.sortie()
        if not s or not s["apo"]:  # Equalizer APO n'y est pour rien
            self._message = "Equalizer APO n'agit pas sur cette sortie : la panne vient d'ailleurs. Vérifie la sortie choisie dans Windows."
        else:
            self._aller("desactiver" if self._deja_sfx_mfx(s) else "mode")

    def _verifier_finir(self, _):
        s = self._s.sortie()
        if not s or not s["apo"]:  # sinon Onde peut encore quelque chose : retirer Equalizer APO
            self._finir("sans_son")

    def _changer(self, texte, demande, suite):
        a = self._s.appareils()["Render"]
        if not a:
            self._message = "Aucune sortie audio détectée."
            return

        def travail():
            self._s.sauver([a])
            redemarrer = self._activer([{**a, **demande}], False)
            return lambda: suite(redemarrer)
        self._long(texte, travail, controle=True)

    def _apres_mode(self, redemarrer):
        self._d["mode"] = True
        self._vers_redemarrage() if redemarrer else self._aller("ecoute")

    def _mode_accepter(self, _):
        self._changer("Passage en SFX/MFX…", {"actif": True, "mode": SFX}, self._apres_mode)
    _sans_effet_accepter = _mode_accepter

    def _mode_refuser(self, _):
        self._aller("desactiver")

    def _desactiver_accepter(self, _):
        self._changer("Désactivation d'Equalizer APO…", {"actif": False, "mode": None},
                      lambda redemarrer: self._finir("desactive_redemarrer" if redemarrer else "desactive"))

    def _desactiver_refuser(self, _):
        self._aller("ecoute")

    def _desactiver_finir(self, _):
        self._finir("sans_son")

    def _difference_oui(self, _):
        """Fin de l'installation. Avec le micro : Discord prend souvent la voix avant Onde, le guide est proposé."""
        if not self._d.get("test") and (self._s.appareils()["Capture"] or {}).get("apo") and self._s.branche(True):
            self._aller("discord")
        else:
            self._finir("ok")
    _sans_effet_oui = _difference_oui

    def _difference_non(self, _):
        self._aller("sans_effet")

    def _sans_effet_finir(self, _):
        self._finir("sans_effet")

    # Discord : la page montre le guide, Onde ne change rien dans Discord
    def _discord_oui(self, _):
        self._aller("guide")

    def _discord_plus_tard(self, _):
        self._finir("ok")
    _guide_finir = _discord_plus_tard


def _elever(arguments):
    try:
        elevation.relancer(arguments)
    except elevation.Refus as e:
        raise activation.Echec(str(e)) from None


class Systeme:
    """Le vrai Windows. dossier : réglages d'Onde. demander_fichier : boîte de choix d'un .exe."""
    REPRISE = ("Software\\Microsoft\\Windows\\CurrentVersion\\RunOnce", "Onde-reprise")

    def __init__(self, dossier=reglages.DOSSIER, demander_fichier=lambda: None, elever=_elever, volume=lambda: None, menu=None):
        self._dossier, self._demander, self._elever, self._volume = Path(dossier), demander_fichier, elever, volume
        self._sauvegardes = self._dossier / "sauvegarde-du-son"
        self.essai = son.Essai()
        self._menu = menu or Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs" / identite.NOM

    def apo_present(self):
        try:
            return apo.selecteur().is_file()
        except apo.ApoIntrouvable:
            return False

    def a_effacer(self):
        """Windows a-t-il des fichiers d'Equalizer APO à effacer au prochain démarrage ? Installé et entier, il n'est pas concerné."""
        try:
            noms = programme_apo.effacements()
        except OSError:
            return False  # illisible ; relu juste avant l'installation, en administrateur
        return bool(noms) and (not self.apo_present() or bool(noms & {"deviceselector.exe", "equalizerapo.dll", "equalizerapo"}))

    def telecharger(self, avancer):
        programme_apo.telecharger(avancer=avancer)

    def choisir(self):
        chemin = self._demander()
        return chemin and programme_apo.choisir(chemin)

    def appareils(self):
        return sorties.appareils_par_defaut()

    def modes(self):
        return sorties.modes()

    def selecteur_ouvert(self):
        import psutil
        return any(p.info["name"] == "DeviceSelector.exe" for p in psutil.process_iter(["name"]))

    def sortie(self):
        s = self.appareils()["Render"]
        return s and {**s, **(self._volume() or {})}

    def lignes(self):
        try:
            return apo.lignes_actives(apo.dossier_config())
        except apo.ApoIntrouvable:
            return []

    def config_d_usine(self):
        try:
            return apo.config_d_usine(apo.dossier_config())
        except apo.ApoIntrouvable:
            return False

    def branche(self, micro=False):
        try:
            return apo.include_present(apo.dossier_config(), apo.FICHIER_MICRO if micro else apo.FICHIER_ONDE)
        except apo.ApoIntrouvable:
            return False

    def ouvrir_selecteur(self):
        os.startfile(apo.selecteur())

    def sauver(self, appareils):
        """Avant tout changement. La première sauvegarde est la bonne : elle date d'avant Onde. Une autre si un appareil n'y est pas."""
        voulus = {x["guid"].lower() for x in appareils}
        for f in self._sauvegardes.glob("*/sauvegarde.json"):
            if voulus <= {a["guid"].lower() for a in (reglages.lire(f) or {}).get("appareils", [])}:
                return
        dossier = self._sauvegardes / datetime.now().strftime("%Y%m%d-%H%M%S")
        guid = {x["famille"]: x["guid"] for x in appareils}
        secours.sauver(dossier, guid.get("Render"), guid.get("Capture"), None)
        secours.ecrire_lien(self._menu, dossier, "-SansReglages")

    def nouvelle_sauvegarde(self):
        """L'état du son maintenant, dans un dossier de plus : les anciennes sauvegardes et le menu Démarrer ne changent pas."""
        guid = {x["famille"]: x["guid"] for x in self.appareils().values() if x}
        secours.sauver(self._sauvegardes / datetime.now().strftime("%Y%m%d-%H%M%S"), guid.get("Render"), guid.get("Capture"), None)

    def premiere_sauvegarde(self):
        """À l'ouverture d'Onde, avant qu'il change quoi que ce soit : Equalizer APO déjà là, mais pas encore de « Rendre le son ».

        Sans Equalizer APO, l'assistant sauvegarde avant de l'installer. Sans sortie détectée, prochaine ouverture.
        """
        if not self.apo_present():
            return
        faites = sorted(self._sauvegardes.glob("*/sauvegarde.json"))
        if faites:
            if not (self._menu / f"{secours.NOM}.lnk").exists():
                secours.ecrire_lien(self._menu, faites[-1].parent, "-SansReglages")
            return
        a = self.appareils()
        if a["Render"]:
            self.sauver([x for x in a.values() if x])

    def activer(self, demandes, installer):
        """(faut-il redémarrer, changements de mode non demandés), après relecture de tous les appareils cochés."""
        f = self._dossier / "activation.json"
        r = f.with_suffix(".resultat")
        r.unlink(missing_ok=True)
        reglages.ecrire(f, {"appareils": demandes, "installeur": str(programme_apo.FICHIER) if installer else None})
        try:
            self._elever(["--activer", str(f)])
            lu = reglages.lire(r)
        finally:
            f.unlink(missing_ok=True)
            r.unlink(missing_ok=True)
        if not lu or not lu["ok"]:
            e = activation.Echec((lu or {}).get("erreur") or "L'activation n'a pas donné de réponse.")
            e.redemarrer = bool((lu or {}).get("redemarrer"))
            raise e
        if installer:
            programme_apo.supprimer()
        return lu["redemarrer"], lu["changements"]

    def brancher(self, pause, micro):
        dossier = apo.dossier_config()
        if pause:
            apo.mettre_en_pause(dossier)
        if not apo.include_present(dossier):
            apo.ecrire_onde(dossier, generer([], actif=False))  # neutre : la page posera le vrai réglage
            apo.ajouter_include(dossier)
        m = self.appareils()["Capture"] if micro else None  # choisi dans « Où agir ? » : l'accord est donné
        if m and m["apo"] and not apo.include_present(dossier, apo.FICHIER_MICRO):
            apo.ecrire_onde(dossier, generer([], actif=False, micro=m["guid"]), apo.FICHIER_MICRO)
            apo.ajouter_include(dossier, apo.FICHIER_MICRO)

    def demarre_a(self):
        import psutil
        return psutil.boot_time()

    def reprendre_apres_redemarrage(self):
        """RunOnce : Onde s'ouvre une seule fois, même si « Lancer avec Windows » est coupé."""
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.REPRISE[0]) as c:
            winreg.SetValueEx(c, self.REPRISE[1], 0, winreg.REG_SZ, demarrage.commande().removesuffix(" --cache"))

    def redemarrer(self):
        # Sans /f : une appli qui a un document non enregistré peut encore l'empêcher.
        subprocess.run(["shutdown", "/r", "/t", "0"], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
