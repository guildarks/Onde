"""Fonctions appelées par l'interface. Chacune rend un dictionnaire, avec "erreur" en cas d'échec."""
import contextlib
import functools
import logging
import math
import os
import threading
import time
from pathlib import Path

from . import __version__, applis, carte, diagnostic, ecoute, identite, partage, sorties
from . import demarrage as _demarrage
from . import installation_apo as apo
from . import reglages as fichiers
from .batterie import casques
from .correction import FREQUENCES, LIMITE, Corrections
from .voix import REFERENCES, MaVoix, reference
from .identite import nommer
from .scanner import Scanner
from .config_apo import Bande, Effets, causes, doser_basses, filtres, generer, preampli, preampli_voix, volume_percu
from .sorties import lire_micro as _lire_micro
from .sorties import lire_sortie as _lire_sortie

REGLAGES = fichiers.DOSSIER / "reglages.json"
LICENCES = Path(__file__).with_name("licences.txt")  # fabriqué avec Onde.exe (onde.spec)
FORTE = 10  # dB : au-delà de cette baisse, la page dit ce qui la cause
PAS = 0.08  # s entre deux pas vers le son neutre ; Equalizer APO fond chacun en 10 ms
_journal = logging.getLogger(__name__)


def _expose(f):
    """Une opération à la fois, et des erreurs lisibles au lieu d'un plantage."""
    @functools.wraps(f)
    def appel(self, *args):
        with self._verrou:
            try:
                return f(self, *args)
            except PermissionError as e:
                return {"erreur": f"Windows refuse l'accès à {e.filename}. Réessaie dans un instant."}
            except (apo.ApoIntrouvable, OSError, ValueError, KeyError, TypeError) as e:
                return {"erreur": nommer(str(e))}
    return appel


class Api:
    # pywebview n'expose à la page que les noms sans tiret bas.
    def __init__(self, reglages=REGLAGES, trouver_apo=apo.dossier_config, lire_sortie=_lire_sortie,
                 regler_spectre=lambda nombre: None, dire_courbe=lambda courbe: None, melangeur=None,
                 visible=lambda: True, lire_micro=_lire_micro, micro=None,
                 veilleur=None, lire_applis=applis.applis_visibles, demander_fichier=lambda: None, demander_dossier=lambda: None,
                 batterie=None, corrections=None, ma_voix=None, demarrage=_demarrage, prevenir=lambda titre, nom, fin: None,
                 fermeture=None, assistant=None, taille=lambda petite: None, maj=None, coupure=None, surround=None, macros=None, annoncer_macro=lambda texte: None, menu=lambda m: None,
                 lire_appareils=sorties.appareils_par_defaut, trouver_selecteur=apo.selecteur, trouver_casque=casques.trouver_seul, demarrer=os.startfile):
        self._reglages = Path(reglages)
        self._trouver_apo = trouver_apo
        self._lire_sortie = lire_sortie
        self._regler_spectre, self._dire_courbe = regler_spectre, dire_courbe
        self._courbe, self._branche, self._mode = None, False, None  # ce que onde.txt fait au son, pour la ligne « Sans l'égaliseur »
        self._melangeur = melangeur
        self._visible = visible
        self._lire_micro = lire_micro
        self._micro = micro
        self._veilleur = veilleur
        self._lire_applis = lire_applis
        self._demander_fichier = demander_fichier
        self._demander_dossier, self._scanner = demander_dossier, Scanner()
        self._batterie = batterie
        self._corrections = corrections or Corrections(self._reglages.parent)
        self._ma_voix, self._micro_lu = ma_voix or MaVoix(self._reglages.parent), None  # micro de la lecture en cours
        self._essai_correction = None  # « avec » ou « sans » pendant la comparaison
        self._demarrage = demarrage
        self._prevenir = prevenir
        self._fermeture = fermeture
        self._menu = menu
        self._assistant, self._taille = assistant, taille
        self._maj = maj
        self._coupure = coupure  # « Couper mon micro »
        self._surround = surround  # essai 7.1, ou None
        self._macros, self._annoncer_macro = macros, annoncer_macro
        self._lire_appareils = lire_appareils
        self._trouver_selecteur = trouver_selecteur
        self._demarrer = demarrer
        self._trouver_casque = trouver_casque
        self._verrou = threading.RLock()
        self._ecriture = threading.Lock()  # à part : quitter ne doit pas attendre un appel lent à Windows
        self._poses = {}  # {fichier: réglage qu'Equalizer APO applique}
        self._quitte = self._neutre = False
        self._pause, self._casque_texte = ecoute.Pause(), None  # égaliseur du casque coupé pendant la réécoute ; onde.txt à rendre
        self._plat = lambda: 0  # baisse à garder alors, pour que les autres sons ne montent pas

    @_expose
    def etat(self):
        reponse = {"reglages": fichiers.lire(self._reglages), "sortie": self._sortie(),
                   "micro": self._entree()}
        try:
            dossier = self._trouver_apo()
            reponse |= {
                "dossier": str(dossier),
                "branche": apo.include_present(dossier),
                "micro_branche": apo.include_present(dossier, apo.FICHIER_MICRO),
                "usine": apo.lignes_usine(dossier),
                "commentees": apo.usine_commentee(dossier),
                "en_pause": apo.en_pause(dossier),
            }
        except (apo.ApoIntrouvable, ValueError, OSError) as e:
            reponse["erreur"] = str(e)
        self._branche = reponse.get("branche", False)
        self._suivre_courbe(reponse["sortie"])
        reponse["correction"] = self._etat_correction(reponse["sortie"])
        reponse["ma_voix"] = reponse["micro"] and self._ma_voix.etat(reponse["micro"]["guid"])
        return reponse

    @_expose
    def appliquer(self, reglage):
        """Calcule le préampli et, si Onde est branché, écrit onde.txt."""
        bandes, effets, actif = _lire_reglage(reglage)
        effets = effets._replace(propres=self._corrections.poses())
        if self._surround and self._surround.marche:  # élargir par-dessus brouillerait les directions ; le réglage, lui, reste
            effets = effets._replace(largeur=0)
        voulus, effets = effets, doser_basses(bandes, effets)
        pose, guid = (bandes, effets, actif), effets.propres and (self._sortie() or {}).get("guid")
        ici = effets.de(bandes, guid)  # avec la correction du casque de cette sortie
        reponse = {"preampli": preampli(ici, effets) if actif else 0}
        self._plat = lambda: volume_percu(ici, effets)
        siens = filtres(ici[len(bandes):], effets)
        self._courbe = (tuple(filtres(ici, effets)), reponse["preampli"]) if actif else ((), 0)
        if actif and self._essai_correction and len(ici) > len(bandes):
            avec, sans = volume_percu(ici, effets), volume_percu(bandes, effets)
            liste, percu = (ici, avec) if self._essai_correction == "avec" else (bandes, sans)
            # Les deux au volume du plus faible : on ne fait que baisser, donc jamais de saturation.
            pre = math.floor(round((preampli(liste, effets) + min(avec, sans) - percu) * 10, 6)) / 10
            pose = bandes, effets if liste is ici else effets._replace(propres=()), True, None, None, None, pre
            self._courbe = tuple(filtres(liste, effets)), pre
            self._plat = lambda: min(avec, sans)
            siens = filtres(liste[len(bandes):], effets)
            reponse = {"preampli": pre}
        if not actif and not reglage.get("plein"):  # « Comparer sans effet », au même volume : baisser suffit, donc jamais de saturation
            reponse = {"preampli": volume_percu(ici, effets)}
            pose = [], Effets(), True, None, None, None, reponse["preampli"]
            self._courbe = (), reponse["preampli"]
        reponse["effets"] = _pour_la_page(siens) if actif else []
        reponse["basses"] = round(9 * effets.basses, 1) if effets.basses != voulus.basses else None  # dB, si l'effet a été limité
        reponse["causes"] = causes(bandes, voulus, ici) if actif and not self._essai_correction and reponse["preampli"] < -FORTE else []
        try:
            dossier = self._trouver_apo()
        except apo.ApoIntrouvable:
            return reponse  # déjà signalé par etat()
        self._branche = apo.include_present(dossier)
        if self._branche:
            self._poser(dossier, apo.FICHIER_ONDE, *pose)
        self._suivre_courbe()
        return reponse

    def _suivre_courbe(self, *sortie):
        """La ligne « Sans l'égaliseur » suppose la capture après Equalizer APO. Mesuré en SFX/MFX et en SFX/EFX.

        EFX est le dernier étage de Windows : prise après lui, la capture l'est aussi après tous les autres.
        """
        if sortie:
            self._mode = sortie[0] and sortie[0].get("apo") and sortie[0].get("mode")
        connu = self._mode and set(self._mode.split("/")) <= {"LFX", "GFX", "SFX", "MFX", "EFX"}
        essai = self._assistant and self._assistant.compare()  # onde.txt suit alors l'essai du son, pas ce réglage
        self._dire_courbe(self._courbe if self._branche and connu and not essai else None)

    def _etat_correction(self, sortie):
        return self._corrections.etat(sortie["guid"]) if sortie and sortie.get("guid") else None

    @_expose
    def chercher_casque(self, texte):
        """Casques mesurés ressemblant à ce texte, et celui qui est branché si son modèle est certain."""
        if str(texte).strip():
            return self._corrections.chercher(texte)
        c, sortie = self._casque_branche(), self._sortie()
        cle = self._corrections.reconnaitre(c and c.ids, c and c.nom) if sortie and not sortie.get("ecran") else None
        return {"trouves": [self._corrections.decrire(cle)] if cle else [], "proches": False, "exact": True, "reconnu": bool(cle)}

    @_expose
    def regler_correction(self, geste, valeur=None):
        """choisir (clé, ou None pour oublier), intensite, activer, comparer. Pour la sortie de Windows seulement."""
        sortie = self._sortie()
        if not sortie or not sortie.get("guid"):
            raise ValueError("Aucune sortie audio détectée.")
        if sortie.get("ecran") and valeur:
            raise ValueError("Cette sortie est un écran ou un téléviseur : aucune correction de casque ne lui convient.")
        if geste == "comparer":
            self._essai_correction = valeur if valeur in ("avec", "sans") else None
        elif geste == "choisir":
            self._essai_correction = None
            self._corrections.choisir(sortie["guid"], valeur)
        elif geste == "intensite":
            self._corrections.regler(sortie["guid"], k=valeur)
        elif geste == "activer":
            self._essai_correction = None
            self._corrections.regler(sortie["guid"], actif=valeur)
        else:
            raise ValueError("Geste inconnu.")
        return {"correction": self._etat_correction(sortie), "essai": self._essai_correction}

    @_expose
    def appliquer_micro(self, reglage):
        """Comme appliquer, pour le micro par défaut et dans onde-micro.txt."""
        bandes, effets, actif = _lire_reglage_micro(reglage)
        micro = self._entree()
        fe = micro and micro.get("frequence")
        bandes, effets = self._avec_ma_voix(reglage, bandes, effets, micro)
        ici = effets.de(bandes, micro and micro["guid"])
        reponse = {"preampli": preampli_voix(ici, effets, fe), "effets": _pour_la_page(filtres(ici[len(bandes):], effets, fe))}
        if self._micro:
            self._micro.reglage = ici, effets._replace(propres=())
        try:
            dossier = self._trouver_apo()
        except apo.ApoIntrouvable:
            return reponse
        if apo.include_present(dossier, apo.FICHIER_MICRO):
            if micro:  # sans micro, le dernier réglage reste prêt pour son retour
                self._poser(dossier, apo.FICHIER_MICRO, bandes, effets, actif, *_micros(micro))
        return reponse

    def _avec_ma_voix(self, reglage, bandes, effets, micro):
        """Le calibrage de ce micro s'ajoute au style. Pas avec « Comparer sans effet »."""
        siens = micro and not reglage["by"] and self._ma_voix.filtres(
            micro["guid"], bandes, effets, micro.get("frequence"))
        return bandes, effets._replace(propres=((micro["guid"], tuple(siens)),)) if siens else effets

    @_expose
    def calibrer_voix(self, genre, lancer=True):
        micro = self._entree()
        if not micro:
            raise ValueError("Aucun micro détecté.")
        if genre not in REFERENCES:
            raise ValueError("Type de voix inconnu.")
        if lancer:
            self._micro_lu = micro["guid"]
        self._micro.calibrer(genre, bool(lancer))
        return {}

    @_expose
    def dessin_voix(self, genre):
        """Barres de la voix de référence, et de la dernière lecture s'il y en a une."""
        if genre not in REFERENCES:
            raise ValueError("Type de voix inconnu.")
        return {"reference": reference(genre, (self._entree() or {}).get("frequence") or 48000), "voix": self._micro.portrait}

    @_expose
    def ajuster_voix(self, gains):
        """Points de la correction proposée, déplacés à la main. Rien n'est appliqué avant « Garder »."""
        gains = [float(g) for g in gains]
        if len(gains) != len(FREQUENCES) or not all(abs(g) <= LIMITE for g in gains):  # refuse NaN aussi
            raise ValueError("Correction hors limites.")
        if not self._micro.ajuster(gains):
            raise ValueError("La lecture est effacée : recommence-la.")
        return {}

    @_expose
    def regler_ma_voix(self, geste):
        """garder (le résultat de la lecture, pour ce micro), activer, couper ou supprimer."""
        micro = self._entree()
        if not micro:
            raise ValueError("Aucun micro détecté.")
        if geste == "garder":
            if not self._micro.calibrage or self._micro_lu != micro["guid"]:
                raise ValueError("Le micro a changé, ou la lecture est effacée : recommence la lecture.")
            self._ma_voix.garder(micro["guid"], self._micro.calibrage)
        elif geste == "supprimer":
            self._ma_voix.supprimer(micro["guid"])
        elif self._ma_voix.etat(micro["guid"]):
            self._ma_voix.activer(micro["guid"], geste == "activer")
        return {"ma_voix": self._ma_voix.etat(micro["guid"])}

    @_expose
    def brancher_micro(self, reglage):
        bandes, effets, actif = _lire_reglage_micro(reglage)
        micro = self._entree()
        if not micro:
            return {"erreur": "Aucun micro détecté par Windows."}
        dossier = self._trouver_apo()
        bandes, effets = self._avec_ma_voix(reglage, bandes, effets, micro)
        self._poser(dossier, apo.FICHIER_MICRO, bandes, effets, actif, *_micros(micro))
        apo.ajouter_include(dossier, apo.FICHIER_MICRO)
        return self.etat()

    @_expose
    def couper_micro(self, oui):
        """Coupe ou remet le micro dans Windows, pour toutes les applis."""
        return self._coupure.regler(oui)

    @_expose
    def coupure_micro(self):
        return self._coupure.etat() if self._coupure else {}

    def surround(self, ordre=None, *args):
        """Essai « Surround 7.1 virtuel » : exécute l'ordre s'il y en a un, puis rend l'état. Sans _expose : le verrou ne sert pas ici."""
        if not self._surround:
            return {"possible": False}
        ordres = {"activer": self._surround.activer, "comparer": self._surround.comparer, "ajouter": self._surround.ajouter, "retirer": self._surround.retirer,
                  "sortie": self._surround.choisir_sortie, "cable": self._surround.installer_cable, "defauts": self._surround.regler_defauts, "vu": self._surround.vu, "repondre": self._surround.repondre, "proposer": self._surround.regler_proposer, "son": self._surround.ouvrir_son}
        try:
            if ordre:
                ordres[ordre](*args)
            return self._surround.etat()
        except (OSError, ValueError, KeyError, TypeError) as e:
            return {"erreur": nommer(str(e))}

    def scanner(self, ordre=None, exes=()):
        """« Chercher mes jeux 7.1 » : lanceurs, dossier, arreter, ajouter, ou seulement l'état. Sans _expose, comme surround."""
        try:
            if ordre == "lanceurs":
                self._scanner.lancer()
            elif ordre == "dossier":
                if dossier := self._demander_dossier():
                    self._scanner.lancer(dossier)
            elif ordre == "arreter":
                self._scanner.arreter()
            elif ordre == "ajouter":
                for j in self._scanner.etat()["jeux"]:
                    if j["exe"] in exes:
                        self._surround.ajouter(j["exe"], j["nom"])
            elif ordre:
                raise ValueError("Ordre inconnu.")
            return self._scanner.etat()
        except (OSError, ValueError, TypeError) as e:
            return {"erreur": nommer(str(e))}

    @_expose
    def raccourci_micro(self, touches):
        if touches and self._macros and self._macros.sert(touches):
            raise ValueError("Cette touche sert déjà à une macro.")
        return self._coupure.choisir_raccourci(touches)

    @_expose
    def macros(self, actif, touches):
        """Prend ces touches dans Windows, ou les rend toutes. {"refus": {indice: raison}}."""
        return {"refus": self._macros.regler(actif is True, touches, self._coupure and self._coupure.raccourci)}

    @_expose
    def touche_macro(self, touche, autres):
        return self._macros.choisir(touche, autres, self._coupure and self._coupure.raccourci)

    @_expose
    def saisir_touche(self, oui):
        """La page attend une touche : celles d'Onde sont rendues pendant ce temps."""
        for x in (self._macros, self._coupure):
            if x:
                x.suspendre(oui)
        return {}

    @_expose
    def annoncer_macro(self, texte):
        """Court message par-dessus le jeu, sans prendre le clavier."""
        self._annoncer_macro(str(texte))
        return {}

    @_expose
    def debrancher_micro(self):
        apo.retirer_include(self._trouver_apo(), apo.FICHIER_MICRO)
        return self.etat()

    @_expose
    def page_micro(self, affichee):
        """Le micro n'est ouvert que si cette page est affichée."""
        self._micro.afficher(affichee)
        return {}

    @_expose
    def tester_micro(self, lancer):
        self._micro.tester(lancer)
        return {}

    @_expose
    def rejouer_micro(self, choix, reglage=None):
        """Réécoute l'enregistrement de la voix : « avant », « actuel », ou un profil avec son réglage. None : l'efface."""
        if choix is None:
            self._micro.effacer()
        else:
            lu = _lire_reglage_micro(reglage)[:2] if reglage else None
            if lu:
                bandes, effets = self._avec_ma_voix(reglage, *lu, micro := self._entree())
                lu = effets.de(bandes, micro and micro["guid"]), effets._replace(propres=())
                filtres(*lu)  # hors limites : refusé ici, pas dans le fil du micro
            self._micro.rejouer(choix, lu)
        return {}

    @_expose
    def ecouter_micro(self, actif, volume):
        self._micro.regler_direct(actif, volume)
        return {}

    @_expose
    def enregistrer(self, reglages):
        fichiers.ecrire(self._reglages, reglages)
        return {}

    @_expose
    def coder_reglage(self, page, reglage):
        """Code à envoyer à un ami : ce réglage du casque ou du micro, rien d'autre."""
        return {"code": partage.coder(page, reglage)}

    @_expose
    def lire_code(self, page, texte):
        return {"reglage": partage.lire(page, texte)}

    @_expose
    def spectre(self, nombre):
        """Nombre de barres voulu par la page, 0 pour masquer le spectre."""
        self._regler_spectre(nombre)
        return {}

    @_expose
    def spectre_micro(self, nombre):
        """Pareil pour la page Micro. N'ouvre jamais le micro : il n'y a de barres que s'il est déjà ouvert."""
        self._micro.regler_spectre(nombre)
        return {}

    @_expose
    def volumes(self):
        return {**self._melangeur.etat(), "visible": self._visible()}

    @_expose
    def sorties(self):
        if self._assistant:
            self._assistant.surveiller()  # un mode changé par DeviceSelector est signalé, puis « Tu entends ? »
        micro, sortie = self._entree(), self._sortie()
        self._suivre_courbe(sortie)
        return {"sortie": sortie, "correction": self._etat_correction(sortie), "ma_voix": micro and self._ma_voix.etat(micro["guid"]), "micro": micro,
                "applis": self._veilleur and self._veilleur.etat(),
                "batterie": self._batterie and self._batterie.etat()}

    @_expose
    def remettre_appareils(self):
        """Le vrai micro et le casque à la place du câble (ou de l'écran, pour les appels), sur un clic."""
        sorties.remettre()
        return {}

    @_expose
    def surveiller(self, exes):
        """Applis associées à un profil ; rend celles qui sont ouvertes."""
        return self._veilleur.surveiller(exes)

    @_expose
    def applis_ouvertes(self):
        return {"applis": self._lire_applis()}

    @_expose
    def lire_batterie(self):
        self._batterie.actualiser()
        return {}

    @_expose
    def autoriser_casque(self, cle, oui):
        return self._batterie.autoriser(cle, oui)

    @_expose
    def activer_casque(self, cle, oui):
        return self._batterie.choisir_activation(cle, oui)

    @_expose
    def supprimer_headsetcontrol(self):
        return self._batterie.supprimer_programme()

    @_expose
    def regler_batterie(self, reglage):
        return self._batterie.regler(reglage)

    @_expose
    def essayer_alerte(self, grave):
        self._batterie.essayer(bool(grave))
        return {}

    @_expose
    def prevenir(self, titre, nom, fin):
        """Carte au-dessus des fenêtres, si celle d'Onde n'est pas devant."""
        self._prevenir(str(titre), str(nom), str(fin))
        return {}

    @_expose
    def ecrans(self):
        return {"ecrans": carte.ecrans()}

    @_expose
    def demarrage(self):
        return {"actif": self._demarrage.actif()}

    @_expose
    def regler_demarrage(self, actif):
        self._demarrage.regler(bool(actif))
        return {"actif": self._demarrage.actif()}

    def ouvrir_selecteur(self):
        """Ouvre DeviceSelector, sans rien y changer. Sans _expose : Windows demande d'abord l'accord de l'utilisateur."""
        try:
            exe = self._trouver_selecteur()
            self._demarrer(exe, cwd=str(Path(exe).parent))  # ouvert d'ailleurs, il ne trouve pas ses fichiers : « no Qt platform plugin »
        except OSError as e:
            if e.winerror != 1223:  # demande de Windows refusée par l'utilisateur
                return {"erreur": f"DeviceSelector ne s'ouvre pas : {e.strerror or e}"}
        except apo.ApoIntrouvable as e:
            return {"erreur": str(e)}
        return {}

    @_expose
    def menu(self, m):
        """Ce que montre le menu de l'icône ; ses choix reviennent par recevoirMenu, dans la page."""
        self._menu({"profils": [str(n) for n in m["profils"]], "profil": m["profil"],
                    "coupe": bool(m["coupe"]), "auto": bool(m["auto"])})
        return {}

    def _poser(self, dossier, fichier, *reglage):
        texte = generer(*reglage)
        with self._ecriture:
            if self._quitte:  # la page ne doit pas remettre l'effet pendant qu'Onde se ferme
                raise ValueError("Onde se ferme.")
            if fichier == apo.FICHIER_ONDE:
                if self._pause.ouverte:
                    self._casque_texte = texte
                    texte = ecoute.envelopper(texte, self._plat())
                else:
                    ecoute.nettoyer(dossier)  # reste d'une écoute interrompue par une coupure de courant
            apo.ecrire_onde(dossier, texte, fichier)
            self._poses[fichier] = reglage

    def _ecouter_voix(self, actif, brute=True):
        """Réécoute de la voix, appelée par le fil du micro. brute : le flux contourne les effets de Windows, sauf l'étage EFX.

        Rend (sans l'égaliseur du casque ?, égaliseur coupé pour cela ?). Quand il est coupé, onde.txt est rendu à la fin, ou par
        Windows si Onde plante (ecoute.py).
        """
        if not actif:
            self._rendre_casque()
            return True, False
        try:
            sortie = self._lire_sortie()
            dossier = self._trouver_apo()
            if not sortie or not sortie.get("apo") or not apo.include_present(dossier):
                return True, False
            if brute and set((sortie.get("mode") or "?").split("/")) <= {"SFX", "MFX"}:
                return True, False
            if self._courbe is not None and not self._courbe[0]:
                return True, False  # déjà plat
            with self._ecriture:
                if self._quitte:
                    return False, False
                if not self._pause.ouverte:
                    f = dossier / apo.FICHIER_ONDE
                    texte = f.read_bytes().decode("utf-8").replace("\r\n", "\n")
                    self._pause.debuter(dossier)
                    try:
                        apo.ecrire_onde(dossier, ecoute.envelopper(texte, self._plat()))
                    except OSError:
                        self._pause.finir()
                        raise
                    self._casque_texte = texte
            return True, True
        except Exception as e:  # la voix se joue quand même, et la page dit que l'égaliseur s'y ajoute
            _journal.warning("Égaliseur du casque pas coupé pour la réécoute : %s", e)
            return False, False

    def _rendre_casque(self):
        """onde.txt comme avant l'écoute, à l'octet près, ou avec le réglage changé entre-temps."""
        with self._ecriture:
            if not self._pause.ouverte:
                return
            try:
                dossier = self._trouver_apo()
                if not self._quitte:  # sinon la fermeture écrit déjà le son neutre
                    apo.ecrire_onde(dossier, self._casque_texte)
            except (apo.ApoIntrouvable, OSError, ValueError) as e:
                _journal.warning("onde.txt pas rendu après la réécoute : %s", e)  # le lien effacé suffit à rendre l'égaliseur
            self._pause.finir()
            self._casque_texte = None
            with contextlib.suppress(apo.ApoIntrouvable, OSError):
                ecoute.nettoyer(self._trouver_apo())

    def _neutraliser(self, doucement=True):
        """Son neutre, casque et micro, en quittant. reglages.json n'est pas touché : tout revient au lancement suivant.

        doucement : les gains baissent par petits pas, sinon le son monterait d'un coup de la valeur du préampli.
        """
        with self._ecriture:
            self._quitte = True
        try:
            dossier = self._trouver_apo()
            branches = [f for f in (apo.FICHIER_ONDE, apo.FICHIER_MICRO) if apo.include_present(dossier, f)]
        except (apo.ApoIntrouvable, OSError, ValueError) as e:
            _journal.warning("Son neutre impossible : %s", e)
            return
        poses = {f: self._poses[f] for f in branches if f in self._poses and self._poses[f][2]}
        pas = min(24, max(10, *(math.ceil(-_preampli_pose(*r)) for r in poses.values()))) if poses else 1
        for i in range(pas - 1 if doucement else 0, 0, -1):
            if not self._ecrire_tous(dossier, {f: _attenuer(r, i / pas) for f, r in poses.items()}):
                return  # Windows s'arrête : le son est déjà neutre
            time.sleep(PAS)
        self._ecrire_tous(dossier, {f: ([], Effets(), False) for f in branches}, fini=True)
        self._rendre_casque()

    def _ecrire_tous(self, dossier, reglages, fini=False):
        with self._ecriture:
            if self._neutre:
                return False
            for fichier, r in reglages.items():
                try:
                    apo.ecrire_onde(dossier, generer(*r), fichier)
                except OSError as e:
                    _journal.warning("Son neutre, %s : %s", fichier, e)
            self._neutre = fini
        return True

    @_expose
    def fermeture(self):
        return self._fermeture.etat()

    @_expose
    def regler_fermeture(self, garder):
        self._fermeture.regler(garder)
        return self._fermeture.etat()

    @_expose
    def regler_egaliseur_garde(self, garder):
        self._fermeture.regler_egaliseur(garder)
        return self._fermeture.etat()

    @_expose
    def choisir_fermeture(self, garder):
        """Réponse à la question posée par la croix. Fil à part : la page attend cette réponse pour se fermer."""
        threading.Thread(target=self._fermeture.choisir, args=(garder,), daemon=True).start()
        return {}

    @_expose
    def casques(self):
        """Modèles pris en charge, et ce que « Mon casque n'est pas reconnu » copie."""
        try:
            rapport = self._batterie.rapport()
        except Exception:  # audio de Windows en panne : la liste des modèles reste utile
            rapport = "Windows ne donne pas la liste des appareils audio pour l'instant."
        return {"modeles": casques.pris_en_charge(), "rapport": rapport}

    def choisir_exe(self):
        """Sans _expose : le verrou bloquerait les volumes tant que la fenêtre de choix est ouverte."""
        try:
            chemin = self._demander_fichier()
            return {"appli": applis.appli_du_fichier(chemin) if chemin else None}
        except Exception as e:
            return {"erreur": str(e)}

    @_expose
    def proposee(self, exe):
        self._melangeur.proposee(exe)
        return {}

    @_expose
    def apercu_rendre(self):
        return self._melangeur.apercu_rendre()

    @_expose
    def rendre_volumes(self):
        self._melangeur.rendre()
        return {}

    @_expose
    def regler_canal(self, canal, champs):
        self._melangeur.regler_canal(canal, champs)
        return {}

    @_expose
    def regler_appli(self, exe, champs):
        self._melangeur.regler_appli(exe, champs)
        return {}

    @_expose
    def regler_general(self, champs):
        self._melangeur.regler_general(champs)
        return {}

    @_expose
    def brancher(self, reglage):
        bandes, effets, actif = _lire_reglage(reglage)
        lu = bandes, effets._replace(propres=self._corrections.poses()), actif
        dossier = self._trouver_apo()
        self._poser(dossier, apo.FICHIER_ONDE, *lu)
        apo.ajouter_include(dossier)
        return self.etat()

    @_expose
    def assistant_etat(self):
        return self._assistant.etat() if self._assistant else {"etape": "fin", "attente": False}

    def assistant_taille(self, petite):
        self._taille(bool(petite))

    @_expose
    def assistant_faire(self, action, valeur=None):
        return self._assistant.faire(action, valeur)

    @_expose
    def assistant_essai(self, geste, valeur=None):
        r = self._assistant.essai(geste, valeur)
        self._suivre_courbe()
        return r

    @_expose
    def maj(self, geste=None, valeur=None):
        """État des mises à jour, après ce geste s'il y en a un."""
        if not self._maj:
            return {"possible": False}
        gestes = {None: self._maj.etat, "regler": lambda: self._maj.regler(valeur), "chercher": self._maj.chercher,
                  "installer": self._maj.installer, "plus_tard": self._maj.plus_tard}
        return gestes[geste]()

    @_expose
    def aide(self):
        try:
            dossier = self._trouver_apo()
        except apo.ApoIntrouvable:
            dossier = None
        return {"diagnostic": diagnostic.rediger(dossier, self._lire_appareils(), self.assistant_etat()["etape"]),
                "sauvegarde": any((self._reglages.parent / "sauvegarde-du-son").glob("*/sauvegarde.json")),
                "identite": f"{identite.NOM} {__version__}, {identite.EDITEUR}. Licence {identite.LICENCE}.", "licences": LICENCES.is_file(),
                "issues": identite.CODE_SOURCE and identite.CODE_SOURCE + "/issues"}

    @_expose
    def ouvrir_dossier(self, quoi):
        """Ouvre le dossier des réglages, ou les licences : la page ne donne jamais de chemin."""
        self._demarrer({"reglages": self._reglages.parent, "licences": LICENCES}[quoi])

    @_expose
    def remettre_en_service(self):
        apo.remettre_en_service(self._trouver_apo())
        return self.etat()

    @_expose
    def debrancher(self):
        apo.retirer_include(self._trouver_apo())
        return self.etat()

    @_expose
    def commenter_usine(self):
        apo.commenter_usine(self._trouver_apo())
        return self.etat()

    @_expose
    def remettre_usine(self):
        apo.remettre_usine(self._trouver_apo())
        return self.etat()

    def _casque_branche(self):
        try:
            return self._trouver_casque()
        except Exception:  # pilote ou Bluetooth muet : la recherche à la main reste possible
            return None

    def _sortie(self):
        try:
            return self._lire_sortie()
        except Exception:  # pilote audio absent ou casque débranché : jamais bloquant
            return None


    def _entree(self):
        try:
            return self._lire_micro()
        except Exception:
            return None


def _micros(m):
    """(guid, fréquence, micro des appels) pour generer."""
    a = m.get("appels")
    return m["guid"], m.get("frequence"), a and (a["guid"], a.get("frequence"))


def _preampli_pose(bandes, effets, actif, micro=None, fe=None, appels=None, pre=None):
    if pre is not None:
        return pre
    if micro:
        return preampli_voix(effets.de(bandes, micro), effets, fe)
    return min(preampli([*bandes, *l], effets) for l in ((), *(l for _, l in effets.propres)))


def _attenuer(reglage, k):
    bandes, effets, *reste = reglage
    if len(reste) > 1:  # micro, ou comparaison au même volume : ce préampli ne revient pas à 0 avec les bandes
        reste[4:] = [k * _preampli_pose(*reglage)]
    return ([b._replace(g=b.g * k) for b in bandes],
            effets._replace(basses=effets.basses * k, voix=effets.voix * k, largeur=effets.largeur * k,
                            propres=tuple((a, tuple(b._replace(g=b.g * k) for b in l)) for a, l in effets.propres)), *reste)


def _pour_la_page(filtres_):
    return [{"t": b.type, "f": b.f, "g": b.g, "q": b.q} for b in filtres_]


def _lire_reglage_micro(r):
    bandes, effets, actif = _lire_reglage(r)
    if not actif:  # « Comparer sans effet » : au même volume, pour ne comparer que le timbre
        return [], Effets(), True
    return bandes, Effets(voix=effets.voix, style=effets.style), True  # ni basses ni largeur sur un micro


def _lire_reglage(r):
    bandes = [Bande(b["t"], b["f"], b["g"], b["q"]) for b in r["b"]]
    effets = Effets(*(v / 100 if active else 0 for active, v in r["fx"]),
                    style=r.get("voix", "claire"))
    return bandes, effets, not r["by"]
