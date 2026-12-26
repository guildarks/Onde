"""Surround 7.1 virtuel (essai) : envoie les jeux choisis dans VB-CABLE et pilote la liaison qui ramène leur son au casque.

VB-CABLE sert à montrer au jeu une sortie 7.1. La liaison (surround/, en Rust) lit le jeu lui-même et joue dans le casque choisi,
où l'égaliseur agit comme pour n'importe quelle appli. Un seul fil fait tout ici ; éteint, il dort.

Un jeu ne doit jamais rester muet. Windows retient sa sortie dans le registre ET dans sa mémoire, jusqu'à son prochain démarrage :
- le registre est effacé dès que le jeu a du son : après un redémarrage ou une coupure de courant, tout est normal ;
- la mémoire ne se change que si le jeu est ouvert et a du son. D'où la veille (surround/src/garde.rs), qui survit à Onde.
surround-jeux.txt dit quels jeux visent encore le câble ; il est écrit AVANT de changer quoi que ce soit.
"""
import contextlib
import ctypes
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections import namedtuple
from pathlib import Path

import comtypes
import psutil
from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
from pycaw.constants import CLSID_MMDeviceEnumerator
from pycaw.pycaw import AudioUtilities

from . import aiguillage, identite, reglages
from . import vbcable
from .applis import programmes
from .demarrage import age
from .jeux71 import JEUX
from .sorties import CARTE_CABLE as CARTE, du_cable
from .spectre import IAudioClient, format_mixage

NOM = "onde-surround.exe"
PROGRAMME = next((p for p in (Path(__file__).with_name(NOM), Path(__file__).parents[1] / "build" / "surround" / "release" / NOM) if p.is_file()), None)
GUET, STEREO = 3, 300  # s entre deux regards sur les jeux 7.1 connus ; s de stéréo sans 7.1 avant de le retenir pour un jeu
CHUTES, FENETRE = 5, 60  # au-delà de 5 arrêts en une minute, le jeu est rendu au casque
ROUTES = "surround-jeux.txt"
INSTANCE = "Onde-instance-unique"  # verrou d'Onde, que la veille regarde
REPRISE = (r"Software\Microsoft\Windows\CurrentVersion\RunOnce", "Onde surround")
CASQUES, ECRAN = (3, 5), 9  # ce que Windows dit de la forme d'une sortie
RECU = ("aucun", "stereo", "7.1")
_journal = logging.getLogger(__name__)

_COUPURES = {"sans_sortie": ("Casque débranché", "Le surround reprendra à son retour"), "cable_absent": ("Surround arrêté", "VB-CABLE a disparu de Windows"),
             "cable_stereo": ("Surround arrêté", "CABLE Input n'est plus en 7.1")}

Sortie = namedtuple("Sortie", "id nom canaux genre", defaults=(None,))


class Routes:
    """surround-jeux.txt : {exe: {"nom", "avant", "rendu", "nt"}}. rendu : programme à qui Windows a rendu sa sortie, mais qui joue encore dans le câble."""

    def __init__(self, fichier, essai=""):
        self.fichier, self.jeux, self.cable, self.demarrage, self._ecrit = Path(fichier), {}, "", 0.0, None
        with contextlib.suppress(OSError, UnicodeDecodeError):
            for c in (l.split("\t") for l in self.fichier.read_text("utf-8").splitlines()):
                if c[0] == "jeu" and len(c) == 6:
                    self.jeux[c[1]] = {"nom": c[2], "avant": c[3], "rendu": int(c[4]) if c[4].isdigit() else 0, "nt": c[5]}
                elif c[0] == "cable" and len(c) == 2:
                    self.cable = c[1]
                elif c[0] == "demarrage" and len(c) == 2:
                    with contextlib.suppress(ValueError):
                        self.demarrage = float(c[1])

    def redemarre(self, age):
        """Windows a redémarré depuis : son âge a diminué. Dans le doute, non : une veille de trop vaut mieux qu'un jeu muet.
        Pas d'heure ici : une horloge corrigée après le démarrage ferait croire à un redémarrage."""
        return age < self.demarrage

    def ecrire(self, casque, age):
        if not self.jeux:
            self.fichier.unlink(missing_ok=True)
            self._ecrit = None
            return
        propre = lambda *v: "\t".join(re.sub(r"[\t\r\n]", " ", str(x)) for x in v)
        lignes = [propre("cable", self.cable), propre("casque", casque), propre("icone", Path(__file__).with_name("onde.ico")),
                  propre("onde", INSTANCE, identite.NOM, *_ouvrir()), propre("reprise", *REPRISE)]
        lignes += [propre("jeu", e, j["nom"], j["avant"], j["rendu"], j["nt"]) for e, j in self.jeux.items()]
        texte = "\n".join(lignes) + "\n"  # sans l'âge : il change tout le temps
        if texte != self._ecrit or not self.fichier.is_file():
            self.fichier.parent.mkdir(parents=True, exist_ok=True)
            neuf = self.fichier.with_suffix(".onde")
            neuf.write_text(propre("demarrage", age) + "\n" + texte, "utf-8", newline="\n")
            os.replace(neuf, self.fichier)
            self._ecrit, self.demarrage = texte, age


def _ouvrir():
    if getattr(sys, "frozen", False):
        return sys.executable, "--devant"
    return str(Path(sys.executable).with_name("pythonw.exe")), str(Path(__file__).parents[1] / "lancer.pyw"), "--devant"


def inscrire(fichier, oui):
    """La veille relancée une seule fois, à la prochaine ouverture de session."""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REPRISE[0]) as c:
        if oui:
            winreg.SetValueEx(c, REPRISE[1], 0, winreg.REG_SZ, f'"{PROGRAMME}" --session "{fichier}"')
        else:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(c, REPRISE[1])


def arreter_veille(liaison=True, delai=6):
    """Demande la fin de la veille (et de la liaison), et l'attend."""
    k = ctypes.WinDLL("kernel32")
    k.OpenEventW.restype = k.OpenMutexW.restype = ctypes.c_void_p
    k.SetEvent.argtypes = k.CloseHandle.argtypes = [ctypes.c_void_p]
    suffixe, fini = os.environ.get("ONDE_SURROUND_ESSAI", ""), True
    for nom in ("Onde-garde", "Onde-surround")[:1 + liaison]:
        if e := k.OpenEventW(2, False, f"Local\\{nom}-fin{suffixe}"):
            k.SetEvent(e)
            k.CloseHandle(e)
        fin = time.monotonic() + delai
        while m := k.OpenMutexW(0x100000, False, f"Local\\{nom}{suffixe}"):
            k.CloseHandle(m)
            if time.monotonic() > fin:
                fini = False
                break
            time.sleep(.05)
    return fini


def oublier_tout(dossier):
    """Désinstallation : ni trace, ni veille, ni relance. Les noms des jeux qui peuvent rester muets jusqu'au redémarrage de Windows."""
    arreter_veille()
    r = Routes(Path(dossier) / ROUTES)  # la veille a pu en rendre entre-temps
    for j in r.jeux.values():
        aiguillage.effacer_trace(j["nt"], r.cable, j["avant"])
    inscrire(r.fichier, False)
    r.fichier.unlink(missing_ok=True)
    return [] if r.redemarre(age()) else [j["nom"] for j in r.jeux.values()]


class Liaison:
    """Le programme lancé. Son état arrive quatre fois par seconde."""

    def __init__(self, pid, sortie, effet):
        self._p = subprocess.Popen([str(PROGRAMME), str(pid), sortie], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
        self.lu = {}
        threading.Thread(target=self._lire, name="surround-etat", daemon=True).start()
        if not effet:
            self.effet(False)

    def _lire(self):
        with contextlib.suppress(OSError, ValueError):
            for ligne in self._p.stdout:
                with contextlib.suppress(ValueError):
                    self.lu = json.loads(ligne)

    def _dire(self, ordre):
        with contextlib.suppress(OSError, ValueError):
            self._p.stdin.write(ordre + "\n")
            self._p.stdin.flush()

    def effet(self, oui):
        self._dire(f"surround {int(oui)}")

    def code(self):
        """None tant qu'elle tourne."""
        return self._p.poll()

    def laisser(self):
        """Elle continue sans Onde, tant que le jeu joue."""
        with contextlib.suppress(OSError, ValueError):
            self._p.stdin.close()

    def finir(self):
        self._dire("fin")
        try:
            self._p.wait(2)
        except subprocess.TimeoutExpired:
            self._p.kill()
        with contextlib.suppress(OSError, ValueError):  # déjà morte : un ordre resté dans le tampon ne peut plus partir
            self._p.stdin.close()


def _enumerateur():
    return comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)


def _decrire(cle, brut):
    d = AudioUtilities.CreateDevice(brut)
    nom, genre = d.FriendlyName or "", d.properties.get("{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E} 0")
    if du_cable(nom, d.properties.get("{B3F8FA53-0004-438E-9003-51A46E139BFC} 6")) and CARTE not in nom:
        nom = f"{nom} ({CARTE})"  # à moitié désinstallé, il perd sa carte : jamais proposé comme casque
    if CARTE not in nom:
        return Sortie(cle, nom, 0, genre)  # seul le câble a besoin de ses canaux
    with format_mixage(brut.Activate(IAudioClient._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioClient)) as (_, f):
        return Sortie(cle, nom, f.nChannels)


class Systeme:
    """Ce que Windows fait pour Surround. Un seul fil, COM ouvert."""
    disponible = PROGRAMME is not None
    lancer = staticmethod(Liaison)

    def __init__(self):
        self._aiguillage, self._connus, self._lus = None, {}, -60
        self._familles, self._veille, self._lancee = {}, None, -60

    def appareils(self):
        """(câble ou None, autres sorties branchées, identifiant de celle de Windows ou None). Noms et canaux sont relus toutes les 10 s seulement : c'est ce qui coûte."""
        enum = _enumerateur()
        liste = enum.EnumAudioEndpoints(0, 1)
        ici = {}
        for i in range(liste.GetCount()):
            with contextlib.suppress(comtypes.COMError):
                brut = liste.Item(i)
                ici[brut.GetId()] = brut
        if time.monotonic() - self._lus > 10 or ici.keys() != self._connus.keys():
            self._lus, self._connus = time.monotonic(), {}
            for cle, brut in ici.items():
                with contextlib.suppress(comtypes.COMError):
                    self._connus[cle] = _decrire(cle, brut)
        sortie = None
        with contextlib.suppress(comtypes.COMError):
            sortie = enum.GetDefaultAudioEndpoint(0, 1).GetId()
        return (next((s for s in self._connus.values() if CARTE in s.nom and not vbcable.seize(s.nom)), None),
                [s for s in self._connus.values() if CARTE not in s.nom], sortie)

    def relire(self):
        """Le câble vient de changer de format."""
        self._lus = -60

    def ouverts(self, exes):
        """{exe: pid}. Un jeu en plusieurs programmes du même nom : le premier lancé, dont la liaison suit aussi les enfants."""
        noms = programmes()
        trouves = {}
        for exe in exes:
            pids = noms.get(exe, ())
            for pid in pids:
                with contextlib.suppress(psutil.Error):
                    if len(pids) == 1 or psutil.Process(pid).ppid() not in pids:
                        trouves[exe] = pid
        return trouves

    def sonnent(self, sortie):
        """{pid} des programmes qui ont une session audio sur cette sortie, ou sur toutes (None)."""
        pids, liste = set(), _enumerateur().EnumAudioEndpoints(0, 1)
        for i in range(liste.GetCount()):
            with contextlib.suppress(comtypes.COMError):
                d = liste.Item(i)
                if sortie and d.GetId() != sortie:
                    continue
                s = d.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
                for j in range(s.GetCount()):
                    c = s.GetSession(j).QueryInterface(IAudioSessionControl2)
                    if c.GetState() != 2:  # expirée
                        pids.add(c.GetProcessId())
        return pids

    def parmi(self, pid, pids):
        """Ce programme, ou un de ceux qu'il a lancés, est dans pids."""
        if pid in pids or not pids:
            return pid in pids
        vu, famille = self._familles.get(pid, (-60, ()))
        if time.monotonic() - vu > 5:  # Windows ne donne les enfants qu'en lisant tous les programmes
            with contextlib.suppress(psutil.Error):
                famille = {p.pid for p in psutil.Process(pid).children(recursive=True)}
            self._familles = {pid: (time.monotonic(), famille)}
        return not pids.isdisjoint(famille)

    def route(self, pid):
        self._aiguillage = self._aiguillage or aiguillage.Aiguillage()
        return self._aiguillage.lire(pid)

    def router(self, pid, sortie):
        self._aiguillage = self._aiguillage or aiguillage.Aiguillage()
        self._aiguillage.ecrire(pid, sortie)

    chemin, chemin_connu = staticmethod(aiguillage.chemin_nt), staticmethod(aiguillage.chemin_connu)
    poser_trace, effacer_trace = staticmethod(aiguillage.poser_trace), staticmethod(aiguillage.effacer_trace)
    age, inscrire, pause = staticmethod(age), staticmethod(inscrire), staticmethod(time.sleep)

    def veiller(self, fichier):
        """Lance la veille si elle ne tourne pas. Celle d'un Onde précédent est remplacée."""
        if (self._veille is None or self._veille.poll() is not None) and time.monotonic() - self._lancee > 10:
            self._lancee = time.monotonic()
            self._veille = subprocess.Popen([str(PROGRAMME), "--garde", str(fichier)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)


class Surround:
    """dire(état) à chaque changement ; prevenir(titre, texte) pour ce qui coupe ou change le son."""

    def __init__(self, fichier, dire=lambda etat: None, prevenir=lambda titre, texte: None, systeme=None, horloge=time.monotonic, cable=None):
        self._vb, self._vbe = cable or vbcable.Cable(Path(fichier).parent), {"installe": False, "occupe": False, "resultat": "", "a_redemarrer": False, "remis": "", "attendus": [], "changes": [], "moitie": False, "canaux": "", "reprise": False, "lu": False}
        self._vb.dire = prevenir
        self._vu = -60
        self._fichier, self._dire, self._prevenir = Path(fichier), dire, prevenir
        self._s, self._horloge = systeme or Systeme(), horloge
        lu = reglages.lire(self._fichier)
        lu = lu if isinstance(lu, dict) else {}
        self._effet, self._dit, self._vite, self._inscrit = True, True, False, False
        self._actif = lu.get("actif") is True
        self._jeux = [{"exe": j["exe"].lower(), "nom": str(j.get("nom") or j["exe"])} for j in lu.get("jeux", []) if isinstance(j, dict) and isinstance(j.get("exe"), str)] if isinstance(lu.get("jeux"), list) else []
        c = lu.get("casque")
        self._proposer = lu.get("proposer") is not False
        self._refus = {e for e in lu["refus"] if isinstance(e, str)} if isinstance(lu.get("refus"), list) else set()  # « Ne plus demander », ou retiré de la liste
        self._constats = {e: r for e, r in lu["constats"].items() if r in ("stereo", "7.1")} if isinstance(lu.get("constats"), dict) else {}  # entendu sur ce PC
        self._proposition, self._proposes, self._guet, self._stereo = None, {}, -60, None  # proposes : {exe: pid} ; stereo : (pid, depuis)
        self._casque = c if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("nom"), str) else None
        self._fiche = Routes(self._fichier.with_name(ROUTES))
        self._routes = self._fiche.jeux
        for exe, j in self._routes.items():
            self._s.effacer_trace(j["nt"], self._fiche.cable, j["avant"])
        if self._routes and self._fiche.redemarre(self._s.age()):  # Windows a redémarré : il a tout oublié
            self._routes.clear()
            self._inscrit = True  # à retirer
            self._enregistrer()
        if isinstance(lu.get("routes"), dict):  # premier essai du 26/12/2026
            for exe, avant in lu["routes"].items():
                if isinstance(avant, str):
                    self._routes.setdefault(exe, {"nom": self._nom(exe), "avant": avant, "rendu": 0, "nt": self._s.chemin_connu(exe)})
            self._garder()
        self._verrou, self._reveil, self._fin = threading.RLock(), threading.Event(), False
        self._l = self._sur = None  # liaison, et (pid, sortie) qu'elle relie
        self._chutes, self._reprise, self._abandon = [], 0, None
        self._poses, self._ouverts, self._cable, self._sortie, self._sorties = {}, {}, None, None, []
        self._traces, self._tard, self._calmes, self._defaut = {}, set(), {}, None  # traces : {pid: exe} pas encore entendu ; tard : envoyé après son premier son
        self._probleme, self._dernier = "", None
        self._fil = None

    # --- appelé par la page, de n'importe quel fil

    @property
    def marche(self):
        """La liaison tourne : l'élargissement stéréo doit être coupé."""
        return self._l is not None and self._actif

    def etat(self):
        with self._verrou:
            lu = self._l.lu if self._l else {}
            en_cours = next((j["nom"] for j in self._jeux if self._sur and self._ouverts.get(j["exe"]) == self._sur[0]), None)
            return {"possible": self._s.disponible, "actif": self._actif, "effet": self._effet, "marche": self.marche,
                    "cable": None if self._cable is None else self._cable.canaux == 8, "sortie": self._sortie.nom if self._sortie else self._casque and self._casque["nom"],
                    "sorties": [{"id": s.id, "nom": s.nom, "choisie": s == self._sortie} for s in self._sorties],
                    "vb": dict(self._vbe), "cable_principal": self._cable is not None and self._defaut == self._cable.id,
                    "jeux": [j | {"ouvert": j["exe"] in self._ouverts, "constat": self._constats.get(j["exe"], "")} for j in self._jeux], "proposer": self._proposer, "proposition": self._proposition, "jeu": en_cours,
                    "recu": RECU[lu["recu"]] if lu.get("recu") in (0, 1, 2) else None, "retard": round(lu["retard"] / 5) * 5 if lu.get("retard") else None,
                    "probleme": self._probleme, "a_rendre": [j["nom"] for e, j in self._routes.items() if not self._veut(e) and not j["rendu"]],
                    "reste": [j["nom"] for j in self._routes.values() if j["rendu"]],
                    "relancer": bool(self._sur and self._sur[0] in self._tard and RECU[lu.get("recu") or 0] == "stereo")}

    def activer(self, oui):
        with self._verrou:
            self._actif, self._effet = oui is True, True
            self._repartir()
            self._garder()
        self._reveil.set()

    def comparer(self, avec):
        """avec : surround. Sinon le même jeu mélangé en stéréo, au même volume."""
        with self._verrou:
            self._effet = avec is True
            if self._l and self._actif:
                self._l.effet(self._effet)
                self._dit = self._effet
        self._reveil.set()

    def ajouter(self, exe, nom):
        exe = str(exe).lower()
        if not exe.endswith(".exe") or exe in (NOM, "onde.exe"):
            raise ValueError("Choisis le programme d'un jeu.")
        with self._verrou:
            if all(j["exe"] != exe for j in self._jeux):
                self._jeux.append({"exe": exe, "nom": str(nom or exe)[:80]})
            self._refus.discard(exe)
            if self._proposition and self._proposition["exe"] == exe:
                self._proposition = None
            self._repartir()
            self._garder()
        self._reveil.set()

    def repondre(self, reponse):
        """À la proposition affichée. « oui » : ajoute le jeu et allume. « non » : redemandé à son prochain lancement. « jamais »."""
        with self._verrou:
            p, self._proposition = self._proposition, None
            if p and reponse == "oui":
                self.ajouter(p["exe"], p["nom"])
                if not self._actif:
                    self.activer(True)
            elif p and reponse == "jamais":
                self._refus.add(p["exe"])
                self._garder()

    def regler_proposer(self, oui):
        """Rallumé : les jeux refusés sont proposés de nouveau."""
        with self._verrou:
            self._proposer, self._proposition, self._guet = oui is True, None, -60
            if self._proposer:
                self._refus.clear()
            self._garder()
        self._reveil.set()

    def choisir_sortie(self, cle):
        with self._verrou:
            s = next((s for s in self._sorties if s.id == cle), None)
            if not s:
                raise ValueError("Cette sortie n'est plus branchée.")
            self._casque = {"id": s.id, "nom": s.nom}
            self._repartir()
            self._garder()
        self._reveil.set()

    def installer_cable(self):
        """Son propre installeur s'ouvre, avec l'accord de Windows. Le résultat arrive par l'état."""
        with self._verrou:
            if self._vbe["occupe"]:
                return
            self._vbe |= {"occupe": True, "resultat": ""}

        def fil():
            comtypes.CoInitialize()
            try:
                resultat = self._vb.installer()
                self._relire_cable(occupe=False, resultat=resultat)
            finally:
                self._vbe["occupe"] = False
                comtypes.CoUninitialize()
        threading.Thread(target=fil, name="vbcable", daemon=True).start()

    def regler_defauts(self, remettre):
        """Après l'installation du câble : remettre le casque et le micro d'avant, ou garder ceux de maintenant."""
        try:
            self._vb.remettre() if remettre is True else self._vb.laisser()
        finally:
            self._relire_cable()

    def ouvrir_son(self):
        subprocess.Popen(["control.exe", "mmsys.cpl,,0"])

    def vu(self, quoi):
        self._vb.vu(quoi)
        self._relire_cable()

    def _relire_cable(self, **plus):
        try:
            if self._vb.attend:
                self._vb.suivre()
                self._s.relire()
            lu = {"installe": self._vb.installe, **self._vb.etat(), "lu": True}
        except Exception:
            _journal.exception("État de VB-CABLE illisible")
            lu = {}
        with self._verrou:
            self._vbe |= lu | plus
        self._vu, etat = self._horloge(), self.etat()
        if etat != self._dernier:
            self._dernier = etat
            self._dire(etat)
        if plus:
            self._reveil.set()  # il dormait peut-être

    def retirer(self, exe):
        with self._verrou:
            self._jeux = [j for j in self._jeux if j["exe"] != exe]
            self._refus.add(exe)
            self._garder()
        self._reveil.set()

    def demarrer(self):
        self._fil = threading.Thread(target=self._boucle, name="surround", daemon=True)
        self._fil.start()

    def arreter(self, vite=False):
        """Rend au casque les jeux ouverts. Les noms de ceux qui visent encore le câble : la veille s'en occupe. vite : Windows s'arrête."""
        self._vite, self._fin = vite, True
        self._reveil.set()
        if self._fil:
            self._fil.join(5)
        return [j["nom"] for j in self._routes.values()]

    # --- le fil

    def _boucle(self):
        comtypes.CoInitialize()
        try:
            self._relire_cable()
            while not self._fin:
                self._reveil.clear()
                try:
                    if self._vb.attend and self._horloge() - self._vu >= 5:  # au lancement, Windows ne montre pas toujours déjà le casque
                        self._relire_cable()
                    self.tour()
                except Exception:
                    _journal.exception("Surround")
                # Éteint et rien à rendre : il dort. Éteint, mais un jeu attend sa sortie, ou un jeu 7.1 peut être proposé : il regarde de temps en temps.
                self._reveil.wait(.5 if self._actif or self._l or any(j["rendu"] for j in self._routes.values()) else 3 if self._routes or self._vb.attend or self._guette() else None)
            self._quitter()
        finally:
            self._s = None
            comtypes.CoUninitialize()

    def tour(self):
        with self._verrou:
            self._cable, self._sorties, self._defaut = self._s.appareils()
            if self._cable:
                self._fiche.cable = self._cable.id
            self._sortie = self._choisir()
            self._ouverts = self._s.ouverts({j["exe"] for j in self._jeux} | set(self._routes))
            self._poses = {p: e for p, e in self._poses.items() if p in self._ouverts.values()}
            if self._abandon and self._abandon not in self._ouverts.values():
                self._repartir()  # le jeu a été fermé : on réessaiera
            avis = []
            self._probleme = self._empechement()
            if self._probleme == "cable_stereo" and self._vb.regler_71():  # un essai par lancement ; sinon, l'aide à la main
                self._s.relire()
                self._cable, self._sorties, self._defaut = self._s.appareils()
                self._probleme = self._empechement()
            self._router()
            self._relier(avis)
            self._enregistrer()
            self._constater()
            self._guetter(avis)
            etat = self.etat()
        for a in avis:
            self._prevenir(*a)
        if etat != self._dernier:
            self._dernier = etat
            self._dire(etat)

    def _guette(self):
        """Rien à proposer sans le câble : l'installer est un choix à part."""
        return self._proposer and self._cable is not None

    def _guetter(self, avis):
        """Un jeu 7.1 connu vient d'être lancé ? Reconnu à son nom de programme, dans la liste de Windows : le jeu n'est ni ouvert ni lu."""
        if not self._guette() or self._horloge() - self._guet < GUET:
            return
        self._guet = self._horloge()
        connus = {j["exe"] for j in self._jeux} | self._refus | {e for e, r in self._constats.items() if r == "stereo"}
        ouverts = self._s.ouverts(set(JEUX) - connus)
        neufs = [e for e, pid in ouverts.items() if self._proposes.get(e) != pid]
        self._proposes = ouverts  # une fois par lancement
        if neufs:
            self._proposition = {"exe": neufs[0], "nom": JEUX[neufs[0]]}
            avis.append((f"{JEUX[neufs[0]]} peut envoyer du 7.1", "Clique pour choisir le surround dans Onde"))

    def _constater(self):
        """Retient ce qu'un jeu envoie vraiment. Un seul 7.1 suffit ; la stéréo doit durer, car un menu l'est souvent."""
        pid = self._sur[0] if self._l and self._sur else None
        exe = next((j["exe"] for j in self._jeux if pid and self._ouverts.get(j["exe"]) == pid), None)
        recu = RECU[self._l.lu.get("recu") or 0] if exe else ""
        if recu != "stereo" or pid in self._tard:  # lancé avant le surround : il n'a pas vu la sortie 7.1
            self._stereo = None
        elif not self._stereo or self._stereo[0] != pid:
            self._stereo = pid, self._horloge()
        constat = "7.1" if recu == "7.1" else "stereo" if self._stereo and self._horloge() - self._stereo[1] >= STEREO else ""
        if constat and self._constats.get(exe) not in (constat, "7.1"):
            self._constats[exe] = constat
            self._garder()

    def _empechement(self):
        if not self._actif:
            return ""
        if self._cable is None:
            return "cable_absent"
        if self._cable.canaux != 8:
            return "cable_stereo"
        if self._sortie is None:
            return "sans_sortie"
        return "abandon" if self._abandon else ""

    def _veut(self, exe):
        return self._actif and not self._abandon and any(j["exe"] == exe for j in self._jeux)

    def _choisir(self):
        """Le casque du surround, choisi une fois pour toutes : il ne suit pas la sortie de Windows, qui peut passer à l'écran."""
        c = self._casque
        if c:
            s = next((s for s in self._sorties if s.id == c["id"]), None) or next((s for s in self._sorties if _nu(s.nom) == _nu(c["nom"])), None)  # pilote réinstallé : autre identifiant
        elif not self._actif and not self._routes:
            return None
        else:
            defaut = next((s for s in self._sorties if s.id == self._defaut), None)
            s = defaut if defaut and defaut.genre != ECRAN else next((s for g in (lambda s: s.genre in CASQUES, lambda s: s.genre != ECRAN) for s in self._sorties if g(s)), defaut)
        if s and (not c or c["id"] != s.id):
            self._casque = {"id": s.id, "nom": s.nom}
            self._garder()
        return s

    def _router(self):
        """Envoie dans le câble les jeux de la liste, rend les autres."""
        for pid, exe in list(self._traces.items()):
            if self._ouverts.get(exe) != pid:  # fermé sans avoir eu de son
                self._effacer(exe)
                del self._traces[pid]
        for exe, j in list(self._routes.items()):
            if j["rendu"] and self._ouverts.get(exe) != j["rendu"]:  # rendu, puis fermé
                del self._routes[exe]
        sonnent = None
        for exe, pid in self._ouverts.items():
            if self._veut(exe) and not self._probleme:
                if self._poses.get(pid):
                    continue
                sonnent = self._s.sonnent(None) if sonnent is None else sonnent
                try:
                    if not self._s.parmi(pid, sonnent):  # Windows refuse tant que le jeu n'a pas ouvert de son, mais il lira cette trace
                        if pid not in self._traces:
                            self._noter(exe, pid)
                            avant = self._s.poser_trace(self._routes[exe]["nt"], self._cable.id)
                            self._routes[exe]["avant"] = self._routes[exe]["avant"] or avant
                            self._traces[pid] = exe
                        continue
                    avant = self._s.route(pid)
                    self._noter(exe, pid, "" if avant == self._cable.id else avant)
                    if avant != self._cable.id:
                        self._tard.add(pid)
                        self._s.router(pid, self._cable.id)
                    self._poses[pid] = exe  # une fois par lancement : un changement fait ensuite dans Windows est respecté
                    self._traces.pop(pid, None)
                    self._effacer(exe)
                except OSError as e:
                    _journal.warning("Sortie du jeu non changée : %s", e)
                    self._probleme = "manuel"
            elif exe in self._routes and not self._veut(exe) and not self._routes[exe]["rendu"]:
                if self._traces.pop(pid, None):  # éteint pendant que le jeu se lançait
                    self._effacer(exe)
                self._rendre(exe, pid)

    def _noter(self, exe, pid, avant=""):
        """AVANT de toucher à Windows : la veille et la prochaine ouverture de session sauront quoi réparer."""
        j = self._routes.setdefault(exe, {"nom": self._nom(exe), "avant": avant, "rendu": 0, "nt": ""})
        j["rendu"], j["nt"] = 0, self._s.chemin(pid) or j["nt"]
        self._enregistrer()

    def _effacer(self, exe):
        if j := self._routes.get(exe):
            self._s.effacer_trace(j["nt"], self._fiche.cable, j["avant"])

    def _rendre(self, exe, pid):
        j = self._routes[exe]
        try:
            # Choix changé entre-temps dans Windows : on n'y touche pas.
            if self._cable is None or self._s.route(pid) == self._cable.id:
                self._s.router(pid, j["avant"])
        except OSError:
            return False  # pas encore de son : au prochain tour
        j["rendu"] = pid  # certains jeux ne suivent pas : la liaison reste jusqu'à ce que le câble se taise
        self._poses.pop(pid, None)
        self._calmes[pid] = self._horloge()
        return True

    def _relier(self, avis):
        voulu, effet = None, False
        rendus = {j["rendu"] for j in self._routes.values()} - {0}
        if self._cable and self._sortie and (self._actif and (not self._probleme or self._probleme == "manuel") or rendus):
            dans = self._s.sonnent(self._cable.id)
            pids = [p for j in self._jeux if self._veut(j["exe"]) and (p := self._ouverts.get(j["exe"]))]
            pid = next((p for p in [*pids, *rendus] if self._s.parmi(p, dans)), None)
            voulu, effet = pid and (pid, self._sortie.id), pid in pids and self._effet
            if pid in pids:
                self._probleme = ""
            t = self._horloge()
            for exe, j in list(self._routes.items()):
                if j["rendu"]:
                    if self._s.parmi(j["rendu"], dans):
                        self._calmes[j["rendu"]] = t
                    elif t - self._calmes.setdefault(j["rendu"], t) >= 2:  # il a suivi
                        del self._routes[exe]
        if self._l:
            code, change = self._l.code(), voulu != self._sur
            if change:
                if voulu and voulu[0] == self._sur[0]:
                    avis.append(("Surround : la sortie a changé", f"Le son du jeu passe par {self._sortie.nom}"))
                elif not voulu and self._probleme in _COUPURES:
                    avis.append(_COUPURES[self._probleme])
            elif code is not None:
                self._chute(code, voulu[0], avis)
            if change or code is not None:
                self._l.finir()
                self._l = self._sur = None
        if voulu and not self._l and self._horloge() >= self._reprise:
            try:
                self._l, self._sur, self._dit = self._s.lancer(voulu[0], voulu[1], effet), voulu, effet
            except OSError:
                _journal.exception("Liaison non lancée")
                self._chute(None, voulu[0], avis)
        if self._l and effet != self._dit:
            self._l.effet(effet)
            self._dit = effet

    def _chute(self, code, pid, avis):
        t = self._horloge()
        self._chutes = [c for c in self._chutes if t - c < FENETRE] + [t]
        self._reprise = t + (0 if len(self._chutes) == 1 else 10 if self._abandon else 1)
        _journal.warning("Liaison du surround arrêtée (%s)", code)
        if len(self._chutes) >= CHUTES and not self._abandon:
            self._abandon, self._probleme = pid, "abandon"
            avis.append(("Surround arrêté", "La liaison ne tient pas : ton jeu revient sur le casque"))
        elif len(self._chutes) == 1 and not self._abandon:
            avis.append(("Surround interrompu", "Onde le relance"))

    def _repartir(self):
        self._chutes, self._reprise, self._abandon, self._poses = [], 0, None, {}

    def _quitter(self):
        with self._verrou:
            dedans = lambda pid: self._s.parmi(pid, self._s.sonnent(self._fiche.cable))
            try:
                if self._routes:
                    self._cable, *_ = self._s.appareils()
                    self._ouverts = self._s.ouverts(set(self._routes))
                    for exe, j in self._routes.items():
                        self._effacer(exe)
                        if exe in self._ouverts and not j["rendu"]:
                            self._rendre(exe, self._ouverts[exe])
                    for _ in range(1 if self._vite else 11):  # le temps que le jeu change de sortie
                        for exe, j in list(self._routes.items()):
                            if j["rendu"] and (self._ouverts.get(exe) != j["rendu"] or not dedans(j["rendu"])):
                                del self._routes[exe]
                        if self._vite or not any(j["rendu"] for j in self._routes.values()):
                            break
                        self._s.pause(.2)
                self._enregistrer()
                self._garder()
            except Exception:
                _journal.exception("Sortie des jeux non rendue")
            if self._l:
                if any(j["rendu"] == self._sur[0] for j in self._routes.values()):
                    self._l.laisser()  # ce jeu ne suit pas : sans elle, il serait muet
                else:
                    self._l.finir()
                self._l = self._sur = None

    def _enregistrer(self):
        """La fiche, la relance à l'ouverture de session et la veille existent tant qu'un jeu vise le câble, et pas plus."""
        avant = self._fiche._ecrit
        self._fiche.ecrire(self._casque["id"] if self._casque else "", self._s.age())
        if self._routes:
            if avant is None:
                self._s.inscrire(self._fiche.fichier, True)
            try:
                self._s.veiller(self._fiche.fichier)
            except OSError:
                _journal.exception("Veille du surround non lancée")
        elif avant is not None or self._inscrit:
            self._s.inscrire(self._fiche.fichier, False)
        self._inscrit = bool(self._routes)

    def _nom(self, exe):
        return next((j["nom"] for j in self._jeux if j["exe"] == exe), exe)

    def _garder(self):
        reglages.ecrire(self._fichier, {"actif": self._actif, "jeux": self._jeux, "casque": self._casque, "proposer": self._proposer, "refus": sorted(self._refus), "constats": self._constats})


def _nu(nom):
    """« Casque (2- Razer) » : le numéro change quand le pilote est réinstallé."""
    return re.sub(r"\(\d+- ", "(", nom)
