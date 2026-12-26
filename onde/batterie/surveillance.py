"""Lit la batterie de temps en temps et décide des alertes. Marche aussi fenêtre cachée."""
import contextlib
import logging
import threading
import time
from dataclasses import replace
from pathlib import Path

import comtypes

from .. import reglages
from ..carte import DUREE, DUREES, POSITIONS
from ..spectre import Facteur
from . import casques, headsetcontrol, razer

VEILLE = 5  # s entre deux vérifications du casque branché (rien ne lui est envoyé)
PERIODE = 180  # s entre deux lectures
CONFIRMATION = 30  # s avant la lecture qui confirme
DEBUT, RAPPROCHE = 60, 5  # s : au lancement et au branchement, un casque muet est relu plus souvent, sa liaison peut encore se faire
ALLUMAGE = 10  # s d'attente après le branchement d'un casque
REMONTEE = 5  # points repris depuis le niveau le plus bas : rechargé sans qu'on l'ait vu
ECART = 3  # s au moins entre deux lectures demandées par un geste ou une annonce
SAUT = 2  # points : au-delà, un niveau annoncé attend une lecture avant d'être montré
ESSAIS = 3  # lectures sans réponse avant de dire « Batterie inconnue », au lancement ou après un branchement
REPRISE = 0.5  # s entre elles : la première réveille parfois la liaison du casque
ANCIEN = 12 * 3600  # s pendant lesquelles un dernier niveau connu vaut la peine d'être montré
ACTIVATION = 300  # s au moins entre deux activations, même après un nouveau lancement
PERTES = 3  # recherches du casque ratées de suite avant d'oublier le dernier niveau

SEUILS = [{"v": 20, "actif": True}, {"v": 10, "actif": True}, {"v": 5, "actif": True}]
_journal = logging.getLogger(__name__)


def verifier(r):
    """Réglage des alertes, contrôlé. Le troisième seuil est l'alerte renforcée."""
    seuils = [{"v": s["v"], "actif": bool(s["actif"])} for s in r["seuils"]]
    v = [s["v"] for s in seuils]
    if len(v) != 3 or any(type(x) is not int or not 1 <= x <= 95 for x in v):
        raise ValueError("Un seuil va de 1 à 95 %.")
    if not v[0] > v[1] > v[2]:
        raise ValueError("Les seuils vont du plus haut au plus bas.")
    # Absents d'un fichier d'avant la 0.11.
    position, ecran = r.get("position", "haut-droite"), r.get("ecran")
    if position not in POSITIONS or not (ecran is None or isinstance(ecran, str)):
        raise ValueError("Position d'alerte inconnue.")
    durees = {n: r.get(n, DUREE) for n in ("duree", "duree_grave")}  # s, alerte normale et renforcée ; absentes avant la 0.45
    if any(type(d) is not int or d not in DUREES for d in durees.values()):
        raise ValueError("Durée d'alerte inconnue.")
    return {"seuils": seuils, "son": bool(r["son"]), "position": position, "ecran": ecran, **durees}


class Alertes:
    """Une alerte par seuil, confirmée par deux lectures espacées, réarmée après une recharge."""

    def __init__(self, seuils, memoire=None):
        self.seuils = seuils
        m = memoire if isinstance(memoire, dict) else {}
        faits = m.get("faits")
        self.faits = {x for x in faits if type(x) is int} if isinstance(faits, list) else set()
        self.charge = bool(m.get("charge"))  # recharge vue depuis la dernière alerte
        self.bas = m["bas"] if type(m.get("bas")) is int else None  # niveau le plus bas depuis cette alerte
        self._avant, self._en_charge = None, False  # lecture précédente

    def memoire(self):
        return {"faits": sorted(self.faits), "charge": self.charge, "bas": self.bas}

    def oublier(self):
        self._avant = None

    def _dus(self, niveau):
        return [s["v"] for s in self.seuils if s["actif"] and niveau <= s["v"] and s["v"] not in self.faits]

    def examiner(self, mesure):
        """(seuil à annoncer ou None, vrai s'il faut vite relire pour confirmer)."""
        avant, en_charge, niveau = self._avant, self._en_charge, mesure.niveau
        self._avant, self._en_charge = niveau, bool(mesure.charge)
        if self.faits:
            sur = niveau if avant is None else min(avant, niveau)  # une lecture haute isolée ne compte pas
            if mesure.charge or avant is not None and self.bas is not None and sur >= self.bas + REMONTEE:
                self.charge = True
            if self.charge and avant is not None:
                self.faits -= {v for v in self.faits if sur > v}
            self.bas = niveau if self.bas is None else min(self.bas, niveau)
        if not self.faits:
            self.charge, self.bas = False, None
        if mesure.charge:
            return None, False
        # Charge inconnue (Bluetooth) : un niveau qui monte veut dire que le casque charge.
        if avant is None or en_charge or niveau > avant:
            return None, bool(self._dus(niveau))
        dus = self._dus(max(avant, niveau))
        if dus:
            self.faits |= set(dus)
            self.charge, self.bas = False, niveau
        return (min(dus) if dus else None), bool(self._dus(niveau))


class Surveillance:
    """envoyer(etat) prévient la page, afficher(texte) l'icône, alerter(nom, niveau, grave, réglage) l'utilisateur."""

    def __init__(self, fichier, envoyer=lambda e: None, afficher=lambda t: None, alerter=lambda *a: None,
                 trouver=casques.trouver, lire=casques.lire, lister=casques.tous, horloge=time.monotonic,
                 ecouter=casques.ecouter, maintenant=time.time, activer=casques.activer, branche=casques.branche,
                 synapse=razer.synapse_ouvert):
        self._fichier, self._facteur = Path(fichier), Facteur(envoyer)
        self._afficher, self._alerter = afficher, alerter
        self._trouver, self._lire, self._lister, self._horloge = trouver, lire, lister, horloge
        self._ecouter, self._maintenant = ecouter, maintenant
        self._activer, self._branche, self._synapse = activer, branche, synapse
        self._voulues = {}  # {clé du casque: True} : activation acceptée par l'utilisateur
        self._activee = 0  # date de la dernière activation, enregistrée avant l'envoi
        self._faites = {}  # {clé: casque} déjà activé depuis le lancement, le branchement de sa clé ou son rallumage
        self._pret = True  # faux quand un casque qui répondait se tait : il vient sans doute d'être éteint
        self._signe = False  # il a envoyé quelque chose de lui-même depuis la dernière réponse
        self._muet = self._synapse_la = False  # dernier essai : aucune des deux lectures n'a de réponse ; Synapse ouvert
        self._verrou = threading.Lock()
        self._reveil, self._fin, self._fil = threading.Event(), threading.Event(), None
        self._reglage, self._memoires = verifier({"seuils": SEUILS, "son": False}), {}
        self._accords = {}  # {clé du casque: accord pour une lecture jamais essayée}
        self._derniers = {}  # {clé du casque: {"niveau", "lu"}} : montré en attendant une lecture, jamais pour les alertes
        self._echecs = 0  # lectures sans réponse de suite
        self._telecharger, self._raison = False, ""  # demande de l'utilisateur ; pourquoi le programme séparé manque
        self._lu = False  # fichier lu : avant, ne rien écrire par-dessus
        self._pertes = 0
        self._rates = 0  # lectures de charge ratées de suite
        self._casque, self._mesure, self._etat, self._heure = None, None, "lecture", None
        self._alertes = Alertes(self._reglage["seuils"])
        self._stable = False  # faux tant qu'une première lecture n'a pas réussi depuis l'allumage
        self._essai_a = None  # dernière demande envoyée au casque
        self._charge_dite = None  # charge annoncée pendant une lecture : plus récente qu'elle
        self._annoncee = None  # dernière charge annoncée par ce casque
        self._relire = False  # une annonce, depuis le départ de la dernière lecture, en demande une autre
        self._change_a = 0  # casque trouvé, ou retrouvé
        self._pret_a = 0  # fin de l'attente après le branchement
        self._prochaine, self._lue_a, self._tour_a, self._premier = 0, None, None, True
        self._n, self._note = 0, None  # état noté dans le journal
        self._charger()

    def _charger(self):
        """Lit le fichier. S'il est verrouillé, le prochain tour réessaie : Onde doit s'ouvrir quand même."""
        if self._lu:
            return
        try:
            lu = reglages.lire(self._fichier)
        except OSError as e:
            _journal.warning("Réglages de batterie illisibles pour l'instant : %s", e)
            return
        self._lu = True
        lu = lu if isinstance(lu, dict) else {}
        with contextlib.suppress(KeyError, TypeError, ValueError):
            self._reglage = verifier(lu)
        self._memoires = lu["alertes"] if isinstance(lu.get("alertes"), dict) else {}
        self._accords = {c: a for c, a in lu["accords"].items() if type(a) is bool} if isinstance(lu.get("accords"), dict) else {}
        self._voulues = {c: True for c, a in lu["activations"].items() if a is True} if isinstance(lu.get("activations"), dict) else {}
        self._activee = lu["activee"] if type(lu.get("activee")) in (int, float) else 0
        self._derniers = {c: d for c, d in lu["derniers"].items() if isinstance(d, dict) and type(d.get("niveau")) is int
                          and 0 <= d["niveau"] <= 100 and type(d.get("lu")) in (int, float)} if isinstance(lu.get("derniers"), dict) else {}
        self._alertes = Alertes(self._reglage["seuils"], self._casque and self._memoires.get(self._casque.cle))
        self._n += 1

    # --- appelés par la page

    def etat(self):
        with self._verrou:
            return self._decrire()

    def regler(self, r):
        with self._verrou:
            nouveau = verifier(r)
            self._charger()
            if not self._lu:
                raise OSError("Réglages de batterie illisibles pour l'instant. Réessaie dans un instant.")
            self._reglage = nouveau
            self._alertes.seuils = self._reglage["seuils"]
            self._alertes.faits &= {s["v"] for s in self._reglage["seuils"]}
            self._ecrire()  # une erreur remonte jusqu'à la page
            self._n += 1
            return self._decrire()

    def autoriser(self, cle, oui):
        """Accord de l'utilisateur pour lire ce casque, jamais essayé avec Onde. Sans lui, rien n'est envoyé."""
        with self._verrou:
            c = self._casque
            if c is None or c.cle != cle or not c.a_autoriser:
                raise ValueError("Ce casque n'est plus utilisé.")
            self._charger()
            if not self._lu:
                raise OSError("Réglages de batterie illisibles pour l'instant. Réessaie dans un instant.")
            avant, self._accords = self._accords, {**self._accords, cle: oui is True}
            try:
                self._ecrire()
            except OSError:
                self._accords = avant
                raise
            # Seul un clic télécharge : un programme disparu depuis n'est jamais repris tout seul.
            self._telecharger = oui is True and c.programme is not None and not c.programme.installe()
            self._raison = ""
            self._changer(c, self._horloge())
            etat = self._decrire()
        self._reveil.set()
        return etat

    def choisir_activation(self, cle, oui):
        """Accord pour activer ce casque, ou retrait de l'accord. Rien n'est envoyé ici."""
        with self._verrou:
            c = self._casque
            if c is None or c.cle != cle or not casques.activable(c):
                raise ValueError("Ce casque n'est plus utilisé.")
            self._charger()
            if not self._lu:
                raise OSError("Réglages de batterie illisibles pour l'instant. Réessaie dans un instant.")
            avant = self._voulues
            self._voulues = {**avant, cle: True} if oui is True else {k: v for k, v in avant.items() if k != cle}
            try:
                self._ecrire()
            except OSError:
                self._voulues = avant
                raise
            if oui is True:
                self._pret = True
                self._avancer()
            self._publier()
            etat = self._decrire()
        self._reveil.set()
        return etat

    def _engager(self, casque):
        """Juste avant l'envoi : tout est revérifié, puis compté et enregistré. Faux : rien n'est envoyé."""
        ouvert = self._synapse()
        with self._verrou:
            self._synapse_la = ouvert
            if ouvert or not self._activation_possible(casque):
                return False
            avant, self._activee = self._activee, self._maintenant()
            try:
                self._ecrire()
            except OSError as e:  # sans trace, la limite ne tiendrait pas après un nouveau lancement
                self._activee = avant
                _journal.warning("Activation du casque remise à plus tard : %s", e)
                return False
            self._faites[casque.cle] = casque
            return True

    def _activation_possible(self, casque):
        ecart = self._maintenant() - self._activee
        if ecart < 0:  # horloge reculée : attendre quand même
            self._activee, ecart = self._maintenant(), 0
        return (casque == self._casque and casques.activable(casque) and self._voulues.get(casque.cle) is True and self._lu
                and self._pret and casque.cle not in self._faites and ecart >= ACTIVATION and not self._fin.is_set())

    def _oublier_debranches(self):
        """Clé USB retirée : son casque aura droit à une nouvelle activation."""
        for cle, c in list(self._faites.items()):
            if not self._branche(c):
                with self._verrou:
                    self._faites.pop(cle, None)

    def supprimer_programme(self):
        """Supprime HeadsetControl et oublie les accords, qui ne servent qu'à lui : il faudra accepter à nouveau."""
        with self._verrou:
            self._charger()
            if not self._lu:
                raise OSError("Réglages de batterie illisibles pour l'instant. Réessaie dans un instant.")
            self._telecharger, self._raison = False, ""
            avant, self._accords = self._accords, {c: a for c, a in self._accords.items() if not a}
            try:
                self._ecrire()
            except OSError:
                self._accords = avant
                raise
            try:
                headsetcontrol.supprimer()
            except PermissionError:
                raise OSError("HeadsetControl est en cours d'utilisation. Réessaie dans quelques secondes.") from None
            finally:
                if self._casque and self._casque.programme:
                    self._changer(self._casque, self._horloge())
                else:
                    self._publier()
            return self._decrire()

    def _accepte(self, casque):
        return casque is not None and casque.lisible and (not casque.a_autoriser or self._accords.get(casque.cle) is True)

    def _permis(self, casque):
        """Lecture possible : modèle connu, accord donné, et programme séparé présent s'il en faut un."""
        return self._accepte(casque) and (casque.programme is None or casque.programme.installe())

    def _depart(self, casque):
        """État d'un casque avant toute lecture."""
        if casque is None:
            return "aucun"
        if not casque.lisible:
            return "illisible" if casque.connu else "inconnu"
        if not self._accepte(casque):
            return "accord"
        return "lecture" if self._permis(casque) else "telechargement" if self._telecharger else "absent"

    def actualiser(self):
        """Demande une lecture : bouton, fenêtre ouverte, icône survolée."""
        with self._verrou:
            self._pret = True
            self._avancer()
        self._reveil.set()

    def _avancer(self):
        """Lecture dès que possible, sans harceler le casque."""
        if self._casque:
            t = self._horloge()
            self._prochaine = min(self._prochaine, t if self._essai_a is None else max(t, self._essai_a + ECART))

    def annoncer(self, casque, niveau=None, charge=None):
        """Le casque vient de dire son niveau, sa charge, ou autre chose. Affiché tout de suite ; les alertes, elles, ne
        comptent que les lectures espacées."""
        with self._verrou:
            if casque != self._casque:
                return
            self._signe = True
            m = self._mesure
            if m is not None and niveau is None and charge is None:
                return
            if charge is not None:
                self._charge_dite = self._annoncee = charge
            if self._etat != "ok" or m is None:  # casque rallumé, sans doute
                self._relire = True
            else:
                nouvelle = replace(m, niveau=niveau) if charge is None else replace(m, charge=charge, charge_ratee=False)
                saut = abs(nouvelle.niveau - m.niveau) > SAUT  # peut être faux pendant que le câble bouge
                if saut or charge is not None and nouvelle != m:
                    self._relire = True  # le niveau, lui aussi, est relu
                if nouvelle != m and not saut:
                    self._mesure = nouvelle
                    self._dater()
                    self._publier()
                    self._garder()
            self._devancer()
        self._reveil.set()

    def _devancer(self):
        """Avance la prochaine lecture si une annonce l'a demandé, sauf pendant l'allumage du casque."""
        if self._relire:
            self._avancer()
            self._prochaine = max(self._prochaine, self._pret_a)

    def essayer(self, grave):
        """Montre une alerte d'essai, avec le casque et les seuils réglés."""
        with self._verrou:
            nom = self._casque.nom if self._casque else "Ton casque"
            reglage = self._reglage
        self._alerter(nom, reglage["seuils"][2 if grave else 1]["v"], grave, reglage, True)

    def rapport(self):
        """Tous les casques branchés, même s'ils ne servent pas : un inconnu est parfois à côté d'un écran."""
        return casques.rapports(self._lister())

    # --- fil de surveillance

    def demarrer(self):
        self._fil = threading.Thread(target=self._boucle, name="batterie", daemon=True)
        self._fil.start()
        threading.Thread(target=self._suivre, name="annonces du casque", daemon=True).start()

    def _suivre(self):
        """Écoute le casque utilisé. Sans annonce, la lecture toutes les 3 minutes reste."""
        while not self._fin.is_set():
            casque = self._casque
            if casques.ecoutable(casque) and self._permis(casque):
                try:
                    self._ecouter(casque, lambda **a: self.annoncer(casque, **a),
                                  lambda: not self._fin.is_set() and self._casque == casque and self._permis(casque))
                except Exception as e:  # dongle débranché : on réessaie
                    _journal.debug("Écoute du casque : %s", e)
                    with contextlib.suppress(OSError):
                        self._oublier_debranches()  # une clé vite rebranchée passe entre deux tours
            self._fin.wait(0.1 if self._tour_a is None else 1)  # au lancement, écouter dès que le casque est trouvé

    def arreter(self):
        self._fin.set()
        self._reveil.set()

    def _boucle(self):
        comtypes.CoInitialize()
        while not self._fin.is_set():
            try:
                self.tour()
            except Exception as e:  # pilote audio en cours de changement : on réessaie au tour suivant
                _journal.debug("Batterie : %s", e)
            self._reveil.wait(self._pause())
            self._reveil.clear()

    def _pause(self):
        """Jusqu'à la prochaine vérification, ou la prochaine lecture si elle vient avant."""
        with self._verrou:
            reste = self._prochaine - self._horloge()
            return reste if self._permis(self._casque) and 0 < reste < VEILLE else VEILLE

    def tour(self):
        try:
            casque = self._trouver()
        except Exception:
            self._perdre()
            raise
        self._oublier_debranches()
        t = self._horloge()
        with self._verrou:
            self._charger()
            repris, self._pertes = self._pertes >= PERTES, 0
            reveil = self._tour_a is not None and t - self._tour_a > 60  # le PC sort de veille
            self._tour_a = t
            if casque != self._casque or reveil or repris or self._premier:
                attente = 0 if self._premier else ALLUMAGE
                self._premier = False
                self._changer(casque, t + attente)
            elif self._depart(casque) != ("lecture" if self._etat in ("ok", "echec") else self._etat):
                self._changer(casque, t)  # réglages enfin lus, ou programme séparé disparu
            a_telecharger = casque.programme if self._etat == "telechargement" else None
            a_lire = casque if self._permis(casque) and t >= self._prochaine else None
            if a_lire:
                self._essai_a, self._charge_dite, self._relire = t, None, False
                signe, self._signe = self._signe, False
        if a_telecharger:
            self._installer(casque, a_telecharger)
        if a_lire is None:
            return
        try:
            mesure = self._lire(a_lire)  # hors du verrou : la page ne doit pas attendre le casque
            muet = mesure is None and casques.activable(a_lire)
            if muet:
                mesure = self._reveiller(a_lire, signe)
        except Exception as e:
            _journal.debug("Lecture de batterie : %s", e)
            mesure, muet = None, False
            if isinstance(e, headsetcontrol.ProgrammeRefuse):
                self._raison = str(e)
        with self._verrou:
            self._muet = muet and mesure is None
            if mesure and self._charge_dite is not None:
                mesure = replace(mesure, charge=self._charge_dite, charge_ratee=False)
            elif mesure and mesure.charge_ratee:  # montrée seulement : aucune alerte sur une charge non relue
                mesure = replace(mesure, charge=self._annoncee)
            alerte = self._recevoir(mesure, self._horloge())
            self._devancer()
        if alerte:
            try:
                self._alerter(*alerte)
            except Exception as e:
                _journal.warning("Alerte de batterie non affichée : %s", e)

    def _reveiller(self, casque, signe):
        """Aucune des deux lectures n'a de réponse : active le casque si c'est permis. Rend la mesure, ou None."""
        ouvert = self._synapse()
        with self._verrou:
            self._synapse_la = ouvert
            if signe or self._signe:  # il parle : rallumé, sans doute
                self._faites.pop(casque.cle, None)
                self._pret = True
            elif self._etat == "ok":
                self._pret = False  # éteint, sans doute : attendre un signe de lui, ou un geste
            essaye = self._etat == "echec" or self._etat == "lecture" and self._echecs + 1 >= ESSAIS
            if ouvert or not essaye or not self._activation_possible(casque):
                return None
        return self._activer(casque, lambda: self._engager(casque))

    def _installer(self, casque, programme):
        """Hors du verrou, dans le fil de la batterie : la page, les volumes et l'égaliseur continuent."""
        raison = ""
        try:
            programme.telecharger()
        except headsetcontrol.ProgrammeRefuse as e:
            _journal.warning("HeadsetControl : %s", e.__cause__ or e)
            raison = str(e)
        except Exception as e:  # jamais une boucle de téléchargements
            _journal.warning("HeadsetControl : %s", e)
            raison = "Le téléchargement a échoué."
        with self._verrou:
            self._telecharger, self._raison = False, raison
            if self._casque == casque:
                self._changer(casque, self._horloge())
        self._reveil.set()

    def _perdre(self):
        """Service audio arrêté, par exemple : ne pas laisser un vieux niveau affiché."""
        with self._verrou:
            self._pertes += 1
            if self._pertes == PERTES and self._casque:
                self._etat, self._mesure, self._heure = "echec", None, None
                self._publier()

    def _changer(self, casque, prochaine):
        self._casque, self._mesure, self._heure = casque, None, None
        self._pret, self._signe, self._muet = True, False, False
        self._etat = self._depart(casque)
        self._stable, self._prochaine, self._lue_a, self._echecs = False, prochaine, None, 0
        self._pret_a, self._annoncee, self._relire, self._change_a = prochaine, None, False, prochaine
        self._alertes = Alertes(self._reglage["seuils"], casque and self._memoires.get(casque.cle))
        self._publier()

    def _recevoir(self, mesure, t):
        """Range une lecture et rend l'alerte à montrer, ou None."""
        espacee = self._lue_a is None or t - self._lue_a >= CONFIRMATION - VEILLE
        self._prochaine = t + PERIODE
        self._mesure = mesure
        if mesure is None:
            self._echecs += 1
            self._alertes.oublier()
            if self._etat == "lecture" and self._echecs < ESSAIS:
                self._prochaine = t + REPRISE
                return None
            # Jusqu'à la réponse. Le programme séparé, plus lourd, garde un seul essai rapproché.
            if self._casque.programme is None or self._etat != "echec":
                self._prochaine = t + (RAPPROCHE if self._casque.programme is None and t - self._change_a < DEBUT else CONFIRMATION)
            self._etat, self._heure, self._stable, self._lue_a = "echec", None, False, t
            self._publier()
            return None
        self._etat, self._echecs = "ok", 0
        self._dater()
        if not mesure.charge_ratee:
            self._rates = 0
        alerte = None
        if mesure.charge_ratee:  # peut-être en charge : montré, mais aucune alerte
            self._alertes.oublier()
            self._rates += 1
            self._lue_a, self._prochaine = t, t + (CONFIRMATION if self._rates <= 2 else PERIODE)
        elif not self._stable:  # premières secondes après l'allumage : montré, mais pas compté pour les alertes
            self._stable, self._lue_a, self._prochaine = True, t, t + CONFIRMATION
        elif not espacee:  # « Actualiser » : deux lectures trop proches ne se confirment pas
            self._prochaine = self._lue_a + CONFIRMATION
        else:
            self._lue_a = t
            seuil, relire = self._alertes.examiner(mesure)
            if relire:
                self._prochaine = t + CONFIRMATION
            if seuil is not None:
                grave = seuil == self._reglage["seuils"][2]["v"]
                alerte = self._casque.nom, mesure.niveau, grave, self._reglage
        self._publier()
        self._garder()
        return alerte

    def _dater(self):
        """Heure de la mesure, retenue pour le prochain lancement. La charge ne l'est pas : elle aura pu changer."""
        lu = self._maintenant()
        self._heure = heure(lu)
        self._derniers[self._casque.cle] = {"niveau": self._mesure.niveau, "lu": int(lu)}

    def _ancien(self):
        """Dernier niveau connu de ce casque, seulement en attendant une lecture."""
        d = self._derniers.get(self._casque.cle) if self._etat == "lecture" and self._casque else None
        return {"niveau": d["niveau"], "heure": heure(d["lu"])} if d and 0 <= self._maintenant() - d["lu"] <= ANCIEN else None

    def _garder(self):
        if not self._lu:
            return
        try:
            self._ecrire()
        except OSError as e:
            _journal.warning("Réglages de batterie non enregistrés : %s", e)

    def _ecrire(self):
        if self._permis(self._casque):
            self._memoires[self._casque.cle] = self._alertes.memoire()
        reglages.ecrire(self._fichier, {**self._reglage, "alertes": self._memoires, "accords": self._accords, "derniers": self._derniers,
                                        "activations": self._voulues, "activee": self._activee})

    def _decrire(self):
        m, c = self._mesure, self._casque
        return {"n": self._n, "etat": self._etat, "nom": c and c.nom, "cle": c and c.cle,
                "usb": f"{c.ids[0]:04X}:{c.ids[1]:04X}" if c and c.ids else None, "teste": bool(c and c.teste),
                "bluetooth": bool(c and c.conteneur), "refuse": bool(c and self._accords.get(c.cle) is False),
                "note": c.note if c else "", "raison": self._raison, "programme_installe": headsetcontrol.installe(),
                "programme": c.programme.infos(c.ids) if c and c.programme else None,
                "activation": self._decrire_activation(), "niveau": m and m.niveau,
                "charge": m and m.charge, "charge_ratee": bool(m and m.charge_ratee), "heure": self._heure, "ancien": self._ancien(), **self._reglage}

    def _decrire_activation(self):
        """Pour la page : accord donné, question à poser, Synapse ouvert, et heure d'un essai resté sans réponse."""
        c = self._casque
        if not casques.activable(c):
            return None
        voulue, muet = c.cle in self._voulues, self._etat == "echec" and self._muet
        return {"voulue": voulue, "proposer": muet and not voulue and not self._synapse_la, "synapse": muet and self._synapse_la,
                "sans_reponse": heure(self._activee) if muet and voulue and c.cle in self._faites else None}

    def _publier(self):
        self._n += 1
        if self._etat != self._note:
            self._note = self._etat
            _journal.info("Batterie : %s", self._etat)
        e = self._decrire()
        self._facteur.poster(e)
        self._afficher(phrase(e))


def heure(instant):
    return time.strftime("%H:%M", time.localtime(instant))


def phrase(e):
    """Texte de l'icône près de l'horloge."""
    if e["etat"] == "aucun":
        return "Onde"
    if e["etat"] == "ok":
        return f"Onde\n{e['nom']} : {e['niveau']} %{', en charge' if e['charge'] else ''}"
    if e["etat"] == "lecture" and e.get("ancien"):
        return f"Onde\n{e['nom']} : {e['ancien']['niveau']} %, lu à {e['ancien']['heure']}"
    texte = {"lecture": "lecture en cours…", "echec": "Batterie inconnue",
             "inconnu": "Batterie inconnue", "illisible": "Batterie inconnue",
             "absent": "Batterie inconnue", "telechargement": "téléchargement de HeadsetControl…",
             "accord": "lecture non autorisée" if e["refuse"] else "accord demandé pour lire la batterie"}[e["etat"]]
    return f"Onde\n{e['nom']} : {texte}"
