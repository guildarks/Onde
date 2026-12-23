"""Volumes par appli et par canal. Volume envoyé à Windows = canal x appli.

Un seul fil parle à Windows ; les autres ne touchent qu'à l'état, protégé par un verrou.
"""
import contextlib
import copy
import logging
import threading
import time

import comtypes

from . import reglages, sessions

CANAUX = ("jeu", "chat", "media")
HABITUELS = {
    "jeu": ("wow.exe", "wowclassic.exe", "wowt.exe", "wowb.exe"),
    "chat": ("discord.exe", "ts3client_win64.exe", "teamspeak.exe", "ms-teams.exe", "mumble.exe"),
    "media": ("chrome.exe", "firefox.exe", "msedge.exe", "brave.exe", "opera.exe", "spotify.exe", "vlc.exe"),
}
PERIODE = 1.0  # s entre deux lectures des applis
REPOS = 0.5  # s sans geste avant d'enregistrer, pour ne pas écrire à chaque cran d'un curseur
ECART = 0.001  # au-delà, le volume lu a été changé ailleurs que dans Onde
EGAL = 1e-6
ARRONDI = 0.0051  # les volumes sont gardés en pourcentages entiers
SANS_CANAL = {"vol": 100, "muet": False}

_journal = logging.getLogger(__name__)


class _Vue:
    """Ce qu'on sait d'une session : dernier état lu ou écrit, dernière cible demandée, canal d'alors."""

    def __init__(self, s, canal, cible=None):
        self.lu, self.canal, self.cible = (s.volume, s.muet), canal, cible
        self.ident, self.exe = s.ident, s.exe


class Melangeur:
    def __init__(self, fichier, lire=sessions.lire, periode=PERIODE):
        self._fichier, self._lire, self._periode = fichier, lire, periode
        self._verrou = threading.RLock()
        self._ecriture = threading.Lock()
        self._reveil = threading.Event()
        self._fini = False
        self._charge = False  # tant que le fichier n'est pas lu, ne rien changer ni écraser
        self._canaux, self._applis, self._origines = _propre(None)
        # _origines : identifiant de session -> volume lu juste avant la première écriture d'Onde.
        # "rendre" : à remettre dès que la session sera là.
        self._a_proposer = set()  # exe sans canal choisi, dont un son a été entendu
        self._a_enregistrer, self._dernier_geste = False, 0.0
        self._alertes = {}
        self._general, self._general_voulu = None, {}
        self._presentes = {}  # exe -> nom lisible
        self._vues = {}  # clé de session -> _Vue
        self._touches = {}  # exe -> champs réglés dans Onde depuis le dernier tour
        self._regles = set()  # exe réglés dans Onde depuis son lancement
        self._premier = True

    def demarrer(self):
        threading.Thread(target=self._boucle, name="volumes", daemon=True).start()

    def arreter(self):
        """Les volumes restent tels quels dans Windows."""
        self._fini = True
        self._reveil.set()
        self._enregistrer()

    def etat(self):
        with self._verrou:
            applis = [{"id": exe, "nom": nom, "proposer": exe in self._a_proposer,
                       **{k: self._applis[exe][k] for k in ("canal", "vol", "muet")}}
                      for exe, nom in self._presentes.items()]
            return {"pret": self._pret(),
                    "alerte": " ".join(self._alertes.values()),
                    "canaux": {k: dict(c) for k, c in self._canaux.items()},
                    "general": self._general and dict(self._general),
                    "applis": sorted(applis, key=lambda a: (a["nom"].lower(), a["id"]))}

    def _pret(self):
        # Avant la première lecture de Windows, un geste fausserait la reprise de ses volumes.
        return self._charge and not self._premier

    # Les gestes ne portent que les champs touchés : {"vol": 40}, {"muet": True}, {"canal": "jeu"}.

    def regler_canal(self, canal, champs):
        champs = _valider(champs, ("vol", "muet"))
        with self._geste():
            self._canaux[canal].update(champs)
            for a in self._applis.values():
                if a["canal"] == canal:
                    a.pop("libre", None)

    def regler_appli(self, exe, champs):
        champs = _valider(champs, ("vol", "muet", "canal"))
        with self._geste():
            self._applis[exe].update(champs)
            self._touches.setdefault(exe, set()).update(champs)
            self._regles.add(exe)
            self._applis[exe].pop("libre", None)
            if "canal" in champs:
                self._applis[exe].pop("nouvelle", None)
                self._a_proposer.discard(exe)
            for o in self._origines.values():
                if o["exe"] == exe:
                    o["rendre"] = False

    def regler_general(self, champs):
        champs = _valider(champs, ("vol", "muet"))
        with self._verrou:
            self._general_voulu.update(champs)
            if self._general:
                self._general.update(champs)
        self._reveil.set()

    def proposee(self, exe):
        """La question du canal a été affichée : elle ne reviendra pas au prochain lancement."""
        with self._geste():
            self._applis[exe].pop("nouvelle", None)

    def apercu_rendre(self):
        """Ce que ferait rendre() : canaux à remettre à 100 %, et applis dont le volume changerait."""
        with self._verrou:
            lignes = {}
            for ident, o in self._origines.items():
                if o["rendre"]:
                    continue  # déjà demandé, la sortie ou l'appli n'est pas revenue
                vers = (o["vol"], o["muet"])
                actuels = [v.lu for v in self._vues.values() if v.ident == ident]
                for de in actuels or [self._cible(o["exe"])]:
                    if abs(de[0] - vers[0]) <= ARRONDI and de[1] == vers[1]:
                        continue
                    ligne = lignes.setdefault((o["exe"], bool(actuels)), {"nom": o["nom"], "changes": []})
                    ligne["changes"].append((_audible(vers) - _audible(de), de, vers))
            applis = []
            for (_, ouverte), ligne in lignes.items():
                hausse, de, vers = max(ligne["changes"])  # plusieurs sorties : la plus forte hausse
                applis.append({"nom": ligne["nom"], "ouverte": ouverte, "plus_fort": hausse > EGAL,
                               "de": {"vol": _pourcent(de[0] * 100), "muet": de[1]},
                               "vers": {"vol": _pourcent(vers[0] * 100), "muet": vers[1]}})
            return {"canaux": any(c != SANS_CANAL for c in self._canaux.values()),
                    "applis": sorted(applis, key=lambda a: (a["nom"].lower(), not a["ouverte"]))}

    def rendre(self):
        """Rend à chaque appli son volume d'avant Onde ; celles qui sont fermées, à leur prochaine ouverture.

        Tout est décidé ici, sous le verrou : un geste fait juste après passe avant, et la demande
        est enregistrée même si Onde est fermé aussitôt.
        """
        with self._geste():
            vues = {}
            for v in self._vues.values():
                vues.setdefault(v.exe, []).append(v)
            for exe, a in self._applis.items():
                # Une session jamais modifiée par Onde garde son volume, même si son canal remonte.
                notes = [(self._origines.get(v.ident), v.lu) for v in vues.get(exe, ())]
                niveaux = [(o["vol"], o["muet"]) if o else lu for o, lu in notes]
                niveaux = niveaux or [(o["vol"], o["muet"]) for o in self._origines.values() if o["exe"] == exe]
                niveaux = niveaux or [self._cible(exe)]
                a.update(vol=_pourcent(min(v for v, _ in niveaux) * 100), muet=all(m for _, m in niveaux),
                         libre=True)
            for c in self._canaux.values():
                c.update(SANS_CANAL)
            for o in self._origines.values():
                o["rendre"] = True
            self._regles.clear()
            self._touches.clear()
            for v in self._vues.values():
                v.canal, v.cible = dict(SANS_CANAL), self._cible(v.exe)

    @contextlib.contextmanager
    def _geste(self):
        with self._verrou:
            if not self._pret():
                raise ValueError("Les volumes ne sont pas encore lus.")
            yield
            self._a_enregistrer, self._dernier_geste = True, time.monotonic()
        self._reveil.set()

    def _boucle(self):
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        while not self._fini:
            if self._essayer("fichier", "Volumes enregistrés illisibles pour l'instant.", self._charger):
                if not self._essayer("windows", "Windows ne donne plus accès aux volumes.", self.tour):
                    with self._verrou:
                        self._presentes, self._general = {}, None
                if time.monotonic() - self._dernier_geste > REPOS:
                    self._essayer("enregistrement", "Volumes non enregistrés.", self._enregistrer)
            self._reveil.wait(self._periode)
            self._reveil.clear()

    def _essayer(self, sujet, message, action):
        try:
            action()
        except Exception as e:  # service audio relancé, fichier verrouillé, disque plein : on réessaiera
            _journal.warning("%s %s", message, e)
            with self._verrou:
                self._alertes[sujet] = message
            return False
        with self._verrou:
            self._alertes.pop(sujet, None)
        return True

    def _charger(self):
        if not self._charge:
            lu = _propre(reglages.lire(self._fichier))
            with self._verrou:
                self._canaux, self._applis, self._origines = lu
                self._charge = True

    def _enregistrer(self):
        """L'écriture se fait hors du verrou : l'interface ne l'attend jamais."""
        with self._ecriture:
            with self._verrou:
                if not self._a_enregistrer:
                    return
                copie = copy.deepcopy({"canaux": self._canaux, "applis": self._applis,
                                       "origines": self._origines})
                self._a_enregistrer = False
            try:
                reglages.ecrire(self._fichier, copie)
            except BaseException:
                self._a_enregistrer = True
                raise

    def tour(self):
        """Lit Windows, reprend ce qui y a été changé, puis applique les volumes voulus."""
        self._charger()
        general, liste = self._lire()
        a_regler = []
        with self._verrou:
            voulu, self._general_voulu = self._general_voulu, {}
            self._general = general and {"vol": round(general.volume * 100), "muet": general.muet, **voulu}
            if general and voulu:
                a_regler.append((general, voulu["vol"] / 100 if "vol" in voulu else None, voulu.get("muet")))

            touches, self._touches = self._touches, {}
            groupes = {}
            for s in liste:
                groupes.setdefault(s.exe, []).append(s)
            for exe, groupe in groupes.items():
                self._reprendre(exe, groupe, touches.get(exe, ()))
                if self._applis[exe].get("nouvelle") and exe not in self._a_proposer and any(s.joue() for s in groupe):
                    self._a_proposer.add(exe)  # pas avant son premier son : sinon la question tombe au hasard
            rendus = {}
            for exe, groupe in groupes.items():
                canal, cible = self._canal(exe), self._cible(exe)
                for s in groupe:
                    vue = self._vues[s.cle]
                    origine = self._origines.get(s.ident)
                    rendre = bool(origine and origine["rendre"] and canal == SANS_CANAL)
                    voulue = (origine["vol"], origine["muet"]) if rendre else cible
                    if rendre:
                        rendus[s.ident] = origine
                    elif origine:
                        origine["rendre"] = False
                    if vue.cible != cible or rendre:
                        if abs(s.volume - voulue[0]) > EGAL or s.muet != voulue[1]:
                            if origine is None:
                                self._origines[s.ident] = {"exe": exe, "nom": s.nom, "vol": s.volume,
                                                           "muet": s.muet, "rendre": False}
                                self._a_enregistrer = True
                            a_regler.append((s, *voulue))
                        vue.lu = voulue
                    else:
                        vue.lu = (s.volume, s.muet)
                    vue.canal, vue.cible = dict(canal), cible
            self._presentes = {s.exe: s.nom for s in liste}
            cles = {s.cle for s in liste}
            self._vues = {k: v for k, v in self._vues.items() if k in cles}
            self._premier = False
        for objet, volume, muet in a_regler:
            try:
                objet.regler(volume, muet)
            except comtypes.COMError:  # appli fermée, ou refus passager : on réessaiera au tour suivant
                with self._verrou:
                    if objet is general:
                        self._general_voulu = {**voulu, **self._general_voulu}
                    else:
                        vue = self._vues[objet.cle]
                        vue.lu, vue.cible = (objet.volume, objet.muet), None
                        rendus.pop(objet.ident, None)
        with self._verrou:
            for ident, origine in rendus.items():
                if self._origines.get(ident) is origine:
                    del self._origines[ident]  # Onde n'y a plus touché : la prochaine écriture renotera
                    self._a_enregistrer = True

    def _canal(self, exe):
        return self._canaux.get(self._applis[exe]["canal"], SANS_CANAL)

    def _cible(self, exe):
        a, c = self._applis[exe], self._canal(exe)
        return c["vol"] * a["vol"] / 10000, c["muet"] or a["muet"]

    def _reprendre(self, exe, groupe, touches):
        """Adopte ce qui vient de Windows, sauf les champs que l'utilisateur vient de régler dans Onde."""
        neuves = [s for s in groupe if s.cle not in self._vues]
        connues = [s for s in groupe if s.cle in self._vues]
        inconnue = exe not in self._applis
        if inconnue:
            canal = next((k for k, exes in HABITUELS.items() if exe in exes), None)
            self._applis[exe] = {"canal": canal, "vol": 100, "muet": False}
            if canal is None and exe != sessions.SONS_SYSTEME:
                self._applis[exe]["nouvelle"] = True
            self._a_enregistrer = True
        canal = dict(self._canal(exe))

        # Au lancement d'Onde, pour une appli inconnue ou sans canal : Windows a raison, on ne touche
        # à rien. Une appli ouverte ensuite reçoit au contraire le réglage d'Onde.
        # De même si elle a été réglée dans Onde puis change de sortie : Windows a un volume par sortie.
        # "libre" : volumes d'origine rendus, et plus aucun geste depuis.
        a = self._applis[exe]
        libre = (a["canal"] is None or a.get("libre", False)) and exe not in self._regles
        rendre = any(self._origines.get(s.ident, {}).get("rendre") for s in neuves)
        accepter = not connues and not rendre and (inconnue or self._premier or libre)
        if neuves and accepter:
            self._adopter(exe, canal, touches, min(s.volume for s in neuves), all(s.muet for s in neuves))
        for s in connues:
            vue = self._vues[s.cle]
            volume = s.volume if abs(s.volume - vue.lu[0]) > ECART else None
            muet = s.muet if s.muet != vue.lu[1] else None
            if volume is not None or muet is not None:
                self._adopter(exe, vue.canal, touches, volume, muet)

        cible = self._cible(exe)
        for s in neuves:
            # Le canal reste un plafond, même pour une session acceptée telle quelle.
            permis = s.volume <= canal["vol"] / 100 + ARRONDI and (s.muet or not canal["muet"])
            self._vues[s.cle] = _Vue(s, canal, cible if accepter and permis and not touches else None)
        for s in connues:
            vue = self._vues[s.cle]
            change = abs(s.volume - vue.lu[0]) > ECART or s.muet != vue.lu[1]
            if change:
                proche = abs(s.volume - cible[0]) <= ARRONDI and s.muet == cible[1]
                vue.cible = cible if proche else None  # None : à réécrire

    def _adopter(self, exe, canal, touches, volume, muet):
        a = self._applis[exe]
        nouveau = dict(a)
        if volume is not None and canal["vol"] and "vol" not in touches:
            nouveau["vol"] = _pourcent(volume * 10000 / canal["vol"])
        if muet is not None and not canal["muet"] and "muet" not in touches:
            nouveau["muet"] = muet
        if nouveau != a:
            self._applis[exe] = nouveau
            self._a_enregistrer = True


def _audible(etat):
    volume, muet = etat
    return 0 if muet else volume


def _valider(champs, permis):
    propres = {}
    for k, v in champs.items():
        if k not in permis or (k == "canal" and v is not None and v not in CANAUX):
            raise ValueError(f"Réglage inconnu : {k} = {v}")
        propres[k] = _pourcent(v) if k == "vol" else bool(v) if k == "muet" else v
    return propres


def _pourcent(v):
    v = float(v)
    if v != v:
        raise ValueError("Volume illisible")
    return round(min(100, max(0, v)))


def _propre(lu):
    """Réglages du fichier, sans ce qui est abîmé ou d'une autre version."""
    canaux = {k: {"vol": 100, "muet": False} for k in CANAUX}
    applis, origines = {}, {}
    lu = lu if isinstance(lu, dict) else {}

    def entrees(nom):
        d = lu.get(nom)
        for k, v in d.items() if isinstance(d, dict) else ():
            with contextlib.suppress(KeyError, TypeError, ValueError):
                yield k, v, {"vol": _pourcent(v["vol"]), "muet": bool(v["muet"])}
    for k, _, propre in entrees("canaux"):
        if k in CANAUX:
            canaux[k] = propre
    for exe, v, propre in entrees("applis"):
        canal = v.get("canal")
        applis[exe] = {"canal": canal if canal in CANAUX else None, **propre}
        applis[exe] |= {k: True for k in ("nouvelle", "libre") if v.get(k) is True}
    for ident, v, propre in entrees("origines"):
        with contextlib.suppress(TypeError, ValueError):
            volume = float(v["vol"])  # volume exact de Windows, pas un pourcentage
            if v.get("exe") in applis and 0 <= volume <= 1:
                origines[ident] = {"exe": v["exe"], "nom": str(v.get("nom") or v["exe"]), "vol": volume,
                                   "muet": propre["muet"], "rendre": v.get("rendre") is True}
    return canaux, applis, origines
