"""Fenêtre pywebview qui affiche l'interface."""
import contextlib
import ctypes
import json
import logging
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

import webview

from . import carte, demarrage, journal, reglages, sessions
from .api import Api
from .assistant import Assistant, Systeme
from .applis import Veilleur
from .batterie.surveillance import Surveillance
from .coupure import Coupure
from .fermeture import Fermeture
from .identite import NOM, nommer, page
from .macros import Macros
from .maj import MisesAJour, plein_ecran
from .melangeur import Melangeur
from .micro import Micro
from . import sorties, vbcable
from .spectre import Spectre
from .surround import Surround
from .taille import GRANDE, PETITE, Taille, au_lancement
from .zone import ICONE, Zone

_journal = logging.getLogger(__name__)
PAGE = Path(__file__).parent / "web" / "index.html"
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = _kernel32.CreateEventW.restype = _kernel32.OpenEventW.restype = wintypes.HANDLE
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.SetEvent.argtypes = _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def reserver_instance(nom="Onde-instance-unique"):
    """False si Onde est déjà ouvert : deux fenêtres écraseraient les réglages l'une de l'autre.

    Windows libère le verrou à la fin du programme, même après un plantage.
    """
    ctypes.set_last_error(0)
    verrou = _kernel32.CreateMutexW(None, False, nom)
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return True
    _kernel32.CloseHandle(verrou)  # sinon il survivrait à l'Onde qui se ferme
    return False


_OUVRIR = "Onde-ouvrir"  # événement nommé : un second lancement demande sa fenêtre au premier
FERMER = "Onde-fermer"  # même chose, pour demander à Onde de se fermer proprement


def attendre_ouverture(montrer, nom=_OUVRIR, fini=lambda: False):
    """Appelle montrer chaque fois qu'Onde est lancé une nouvelle fois, jusqu'à ce qu'il se ferme (fini)."""
    evenement = _kernel32.CreateEventW(None, False, False, nom)

    def fil():
        while not fini():
            if _kernel32.WaitForSingleObject(evenement, 200) == 0 and not fini():
                montrer()
        _kernel32.CloseHandle(evenement)  # un nouveau lancement attend alors la fin de celui-ci
    if evenement:
        threading.Thread(target=fil, name="ouverture", daemon=True).start()


def demander_ouverture(nom=_OUVRIR):
    """False si l'Onde déjà ouvert n'écoute pas."""
    evenement = _kernel32.OpenEventW(0x2, False, nom)  # EVENT_MODIFY_STATE
    if not evenement:
        return False
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # sinon Windows garde sa fenêtre à l'arrière-plan
    try:
        return bool(_kernel32.SetEvent(evenement))
    finally:
        _kernel32.CloseHandle(evenement)


def accueillir(assistant, dossier, cable):
    """Avant la fenêtre : sa taille dépend de la réponse. Le câble d'abord : l'assistant regarde ensuite la sortie et le micro de Windows.

    Après le redémarrage, la fenêtre n'attend pas : le service audio démarre à peine, et le fil du surround fait ce passage lui-même."""
    def fil():
        try:
            if not cable.reprise:
                cable.au_lancement()
        except Exception:
            logging.getLogger(__name__).exception("Suivi de VB-CABLE")
        assistant.accueillir(not (dossier / "reglages.json").exists())
    f = threading.Thread(target=fil, name="accueil")  # à part : COM
    f.start()
    f.join()


def creer(essai=None, lire_sessions=sessions.lire, options_micro=None, systeme=None,
          options_api=None, options_batterie=None, creer_zone=Zone, systeme_assistant=None, options_maj=None, options_coupure=None, options_macros=None, options_surround=None, **options):
    spectre = Spectre(lambda barres: fenetre.run_js(f"recevoirSpectre({barres})"))
    micro = Micro(lambda etat: fenetre.run_js(f"recevoirMicro({json.dumps(etat)})"),
                  spectre=lambda barres: fenetre.run_js(f"recevoirSpectreMicro({barres})"),
                  **{"voisins": sorties.applis_du_micro, **(options_micro or {})})
    veilleur = Veilleur(lambda etat: fenetre.run_js(f"recevoirApplis({json.dumps(etat)})"), systeme)
    melangeur = Melangeur((essai or reglages.DOSSIER) / "volumes.json", lire_sessions)
    zone = creer_zone(lambda: ouvrir_fenetre(), lambda: fermeture.quitter(), lambda: batterie.actualiser(),
                      lambda demande: fenetre.run_js(f"recevoirMenu({json.dumps(demande)})"), lambda: coupure.basculer())
    creee = threading.Event()

    def annoncer(titre, texte):
        r = batterie.etat()  # même place que les alertes de batterie ; elle s'efface seule, et vite
        carte.message(titre, texte, "", lambda: ouvrir_fenetre(), r["position"], r["ecran"], min(r["duree"] or 5, 5))
    coupure = Coupure((essai or reglages.DOSSIER) / "coupure.json", lambda etat: creee.wait() and fenetre.run_js(f"recevoirCoupure({json.dumps(etat)})"),
                      annoncer, zone.micro, **(options_coupure or {}))

    macros = Macros(lambda touche: creee.wait() and fenetre.run_js(f"recevoirMacro({json.dumps(touche)})"), **(options_macros or {}))

    def annoncer_macro(texte):
        r = batterie.etat()
        carte.message(texte, "", "", None, r["position"], r["ecran"], 2.5)

    cable = (options_surround or {}).pop("cable", None) or vbcable.Cable(essai or reglages.DOSSIER)
    surround = Surround((essai or reglages.DOSSIER) / "surround.json", lambda etat: creee.wait() and fenetre.run_js(f"recevoirSurround({json.dumps(etat)})"),
                        annoncer, cable=cable, **(options_surround or {}))

    fermeture = Fermeture((essai or reglages.DOSSIER) / "fenetre.json", lambda: zone.posee,
                          lambda: visible() and fenetre.evaluate_js("recevoirFermeture()"), lambda: cacher(), lambda: quitter())

    def alerter(nom, niveau, grave, reglage, essai=False):
        carte.montrer(nom, niveau, grave, grave and reglage["son"], reglage["position"], reglage["ecran"], essai, reglage["duree_grave" if grave else "duree"])
    batterie = Surveillance((essai or reglages.DOSSIER) / "batterie.json",
                            lambda etat: creee.wait() and fenetre.run_js(f"recevoirBatterie({json.dumps(etat)})"),
                            zone.texte, alerter, **(options_batterie or {}))
    batterie.demarrer()  # avant la fenêtre : le casque répond pendant qu'elle s'ouvre
    dossier = essai or reglages.DOSSIER
    assistant = Assistant(dossier / "assistant.json", systeme_assistant or Systeme(dossier, lambda: demander_fichier(), volume=lambda: melangeur.etat()["general"]),
                          lambda etat: fenetre.run_js(f"recevoirAssistant({json.dumps(etat)})"), cable)
    accueillir(assistant, dossier, cable)
    maj = MisesAJour(dossier / "maj.json", lambda etat: fenetre.run_js(f"recevoirMaj({json.dumps(etat)})"),
                     **{"en_jeu": lambda: plein_ecran() or any(a["canal"] == "jeu" for a in melangeur.etat()["applis"]), **(options_maj or {})})
    liens = {"assistant": assistant, "taille": lambda p: taille.regler(p), "maj": maj, "coupure": coupure, "surround": surround, "macros": macros, "annoncer_macro": annoncer_macro, "batterie": batterie, "regler_spectre": spectre.regler, "dire_courbe": spectre.egaliseur, "melangeur": melangeur, "micro": micro, "visible": lambda: visible(),
             "fermeture": fermeture, "menu": lambda m: setattr(zone, "menu", m),
             "prevenir": lambda *textes: prevenir(*textes), "demander_dossier": lambda: demander_dossier(),
             "veilleur": veilleur, "demander_fichier": lambda: demander_fichier(), **(options_api or {})}
    if essai:
        api = Api(essai / "reglages.json", trouver_apo=lambda: essai, **liens)
        titre = f"{NOM} (essai)"
    else:
        api, titre = Api(**liens), NOM
    micro.casque = api._ecouter_voix
    petite = assistant.ouvert_au_lancement()
    (largeur, hauteur), (x, y), mini = au_lancement(PETITE if petite else GRANDE)
    taille = Taille(lambda: fenetre.native.Handle.ToInt32(), petite)
    fenetre = webview.create_window(titre, str(page(PAGE)), js_api=api, width=largeur, height=hauteur, x=x, y=y,
                                    min_size=mini, background_color="#24121b", **options)
    creee.set()
    verrou, vue = threading.Lock(), [False]

    def demander_fichier():
        choix = fenetre.create_file_dialog(webview.FileDialog.OPEN, file_types=("Programmes (*.exe)",))
        return choix[0] if choix else None

    def demander_dossier():
        choix = fenetre.create_file_dialog(webview.FileDialog.FOLDER)
        return (choix if isinstance(choix, str) else choix[0]) if choix else None

    def visible():
        h = fenetre.native.Handle.ToInt32()
        return bool(ctypes.windll.user32.IsWindowVisible(h)) and not ctypes.windll.user32.IsIconic(h)

    def prevenir(titre, nom, fin=""):
        if ctypes.windll.user32.GetForegroundWindow() != fenetre.native.Handle.ToInt32():
            r = batterie.etat()  # même place que les alertes de batterie
            carte.message(titre, nom, fin, ouvrir_fenetre, r["position"], r["ecran"], r["duree"])

    def suivre():
        # pywebview lance un fil par événement, sans ordre garanti : on relit l'état réel.
        with verrou:
            v = visible()
            spectre.montrer(v)
            micro.montrer(v)
            if not v:
                assistant.silence()
            if v and not vue[0]:  # rouverte : la batterie affichée doit être fraîche
                batterie.actualiser()
            vue[0] = v

    def ouvrir_fenetre():
        fenetre.show()
        if ctypes.windll.user32.IsIconic(fenetre.native.Handle.ToInt32()):
            fenetre.restore()
        ctypes.windll.user32.SetForegroundWindow(fenetre.native.Handle.ToInt32())
        suivre()

    def cacher():
        fenetre.hide()
        suivre()  # micro et spectre s'arrêtent, comme fenêtre réduite

    def quitter():
        """Fenêtre et icône partent tout de suite ; le son redevient neutre en une seconde, puis Onde se termine."""
        try:
            zone.arreter()
            macros.arreter()  # les touches reviennent tout de suite aux autres applis
            with contextlib.suppress(OSError):
                coupure.rendre()
            cacher()  # arrête aussi la musique d'essai et rend onde.txt
            if not fermeture.egaliseur_garde:
                api._neutraliser()
            else:
                api._rendre_casque()
            if restent := surround.arreter():  # jeux que Windows envoie encore dans le câble : la veille s'en occupe
                r = batterie.etat()
                carte.message(f"Surround encore actif pour {', '.join(restent)}", "Pour que ce jeu garde son son. Son icône est près de l'horloge.", "", None, r["position"], r["ecran"], 4)
                time.sleep(4)  # la carte disparaît avec Onde
        except Exception:
            logging.getLogger(__name__).exception("Fermeture d'Onde")
        finally:
            fenetre.destroy()

    def arreter():
        coupure.arreter()  # d'abord : Windows peut couper court
        macros.arreter()
        assistant.silence(dire=False)
        if not fermeture.egaliseur_garde:  # déjà fait par quitter(), sauf si Windows ferme Onde : aussitôt, alors
            api._neutraliser(doucement=False)
        else:
            api._rendre_casque()
        surround.arreter(vite=True)
        for x in (spectre, melangeur, micro, veilleur, batterie, maj, zone):
            x.arreter()

    def suivre_croix():
        # L'événement « closing » de pywebview ne dit pas pourquoi : on prend celui de la fenêtre.
        def fermer(_, args):
            # 1 : Windows s'arrête. 4 : Gestionnaire des tâches. Ne jamais les retenir.
            if int(args.CloseReason) not in (1, 4) and not fermeture.demandee():
                args.Cancel = True
            else:
                arreter()
        fenetre.native.FormClosing += fermer
    fenetre.events.minimized += suivre
    fenetre.events.restored += suivre
    fenetre.events.maximized += suivre  # réduite puis rouverte en plein écran
    fenetre.events.shown += lambda: _journal.info("Fenêtre créée")
    fenetre.events.loaded += lambda: _journal.info("Page affichée")
    fenetre.events.shown += suivre_croix
    fenetre.events.shown += zone.demarrer
    fenetre.events.shown += suivre  # lancée cachée avec Windows : micro et spectre restent arrêtés
    fenetre.events.shown += maj.demarrer
    fenetre.montrer_onde, fenetre.quitter_onde = ouvrir_fenetre, fermeture.quitter
    fenetre.se_ferme = lambda: fermeture.vraiment
    melangeur.demarrer()
    coupure.demarrer()
    surround.demarrer()
    return fenetre


def demarrer():
    webview.start(icon=str(ICONE))


def preparer_secours(systeme=None):
    """« Rendre le son » avant le premier changement. Une ou deux secondes à la première ouverture, rien ensuite. Un échec n'empêche pas Onde de s'ouvrir."""
    def fil():  # à part : COM y est ouvert puis fermé, la fenêtre a besoin du sien
        try:
            (systeme or Systeme()).premiere_sauvegarde()
        except Exception:
            logging.getLogger(__name__).exception("« Rendre le son » non préparé")
    f = threading.Thread(target=fil, name="secours")
    f.start()
    f.join()


def mettre_devant(h):
    """Au premier plan. Passer un instant au-dessus de tout suffit pour être vu, même si Windows refuse le clavier."""
    for ordre in (-1, -2):  # HWND_TOPMOST, puis HWND_NOTOPMOST
        _user32.SetWindowPos(h, ordre, 0, 0, 0, 0, 0x3)  # ni taille ni place
    _user32.SetForegroundWindow(h)


def ouvrir(essai=None, cachee=False, devant=False):
    # Même en essai : deux mélangeurs se disputeraient les volumes de Windows.
    fin = time.monotonic() + 10
    while not reserver_instance():
        if demander_ouverture():
            return
        if time.monotonic() > fin:
            ctypes.windll.user32.MessageBoxW(None, nommer("Onde est déjà ouvert."), NOM, 0x40)
            return
        time.sleep(0.1)  # l'autre Onde se ferme
    if not essai:
        journal.ouvrir()
        preparer_secours()
    fenetre = creer(essai, hidden=cachee)
    if devant:
        fenetre.events.shown += lambda: mettre_devant(fenetre.native.Handle.ToInt32())
    attendre_ouverture(fenetre.montrer_onde, fini=fenetre.se_ferme)
    attendre_ouverture(fenetre.quitter_onde, FERMER, fenetre.se_ferme)  # « Rendre le son », mise à jour, désinstallation
    if getattr(sys, "frozen", False) and not essai:
        try:
            demarrage.reprendre()
        except OSError as e:
            logging.getLogger(__name__).warning("Lancement avec Windows non mis à jour : %s", e)
    demarrer()
