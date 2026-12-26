"""VB-CABLE, facultatif : le câble audio virtuel de VB-Audio, qui montre aux jeux une sortie 7.1.

« Donationware » de Vincent Burel (www.vb-cable.com). Sa licence (vb-audio.com/Services/licensing.htm, relue le 26/12/2026) permet de joindre le
paquet tel quel à un installeur, si l'utilisateur voit bien d'où il vient et peut faire un don. Jamais A+B ni C+D. D'où son propre
installeur, visible, et le paquet entier gardé dans son zip d'origine, dont l'empreinte est contrôlée avant chaque lancement.

Un nouveau câble peut devenir la sortie ou le micro par défaut de Windows. L'état d'avant est noté dans cable.json ; `Cable.suivre` remet
tout seul ce qui est passé sur le câble, une fois après l'installation et une fois après le redémarrage qu'elle demande, jamais plus tard :
un câble choisi à la main reste. Un appareil débranché est attendu. Une sortie passée sur l'écran compte aussi : Windows y va quand le casque
disparaît un instant. Après le redémarrage, tout reste surveillé deux minutes : Windows range parfois ses appareils un peu plus tard. Le même suivi règle une fois CABLE Input en 7.1.

Désinstallé, VB-CABLE reste visible jusqu'au redémarrage, sous un autre nom (`moitie`) : rien ne doit être installé par-dessus.
"""
import contextlib
import ctypes
import json
import logging
import struct
import sys
import tempfile
import threading
import time
import winreg
import zipfile
from pathlib import Path

import comtypes
from comtypes import COMMETHOD, GUID, HRESULT
from pycaw.constants import CLSID_MMDeviceEnumerator
from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
from pycaw.pycaw import AudioUtilities

from . import demarrage, elevation, reglages, sorties, telechargement
from .sorties import CARTE_CABLE as CARTE
from .spectre import IAudioClient, format_mixage

NOM = "VBCABLE_Driver_Pack46.zip"
ADRESSE = f"https://download.vb-audio.com/Download_CABLE/{NOM}"
TAILLE = 1324680
EMPREINTE = "bc44e8974191a5a2427d6c979e2dab08dbb09925f3f435dfa2f0ba3e45b6eb90"
EMPREINTE_INSTALLEUR = "734c35dfa6d98f48782a451633ceb471166ec70d60482fd89a1123d0ee3c4f41"
SIGNATAIRE = "BUREL VINCENT Entrepreneur individuel"
SITE = "https://www.vb-cable.com"
INSTALLEUR = "VBCABLE_Setup_x64.exe"
PAQUET = Path(__file__).with_name(NOM) if getattr(sys, "frozen", False) else Path(__file__).parents[1] / "build" / "vbcable" / NOM
FICHE = "cable.json"
_CLE = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\VB:VBCABLE {87459874-1236-4469}"
CALME = 10  # secondes sans appareil branché ni retiré : avant, un changement peut encore venir de Windows, qui range le câble
VEILLE = 120  # secondes de surveillance après le redémarrage, une fois Onde ouvert
ROLES = {"sortie": (0, 1, "Sortie"), "appels": (0, 2, "Sortie des appels"), "micro": (1, 1, "Micro"), "micro_appels": (1, 2, "Micro des appels")}
_journal = logging.getLogger(__name__)


class _Cle(ctypes.Structure):
    _fields_ = [("groupe", GUID), ("rang", ctypes.c_uint)]


class _Valeur(ctypes.Structure):
    """PROPVARIANT, pour un entier seulement."""
    _fields_ = [("type", ctypes.c_ushort), ("_r", ctypes.c_ushort * 3), ("entier", ctypes.c_uint), ("_f", ctypes.c_uint * 3)]


HAUT_PARLEURS = _Cle(GUID("{1da5d803-d492-4edd-8c23-e0c0ffee7f0e}"), 3)  # PKEY_AudioEndpoint_PhysicalSpeakers
_id, _oct = (["in"], ctypes.c_wchar_p), (["in"], ctypes.c_void_p)


class _Politique(comtypes.IUnknown):
    """Appareil par défaut et format d'une sortie ; non documentée, comme celle de tous les outils qui le font."""
    _iid_ = GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
    _methods_ = [COMMETHOD([], HRESULT, f"_f{i}") for i in range(3)] + [
        COMMETHOD([], HRESULT, "SetDeviceFormat", _id, _oct, _oct)] + [COMMETHOD([], HRESULT, f"_g{i}") for i in range(4)] + [
        COMMETHOD([], HRESULT, "GetPropertyValue", _id, (["in"], ctypes.c_int), _oct, _oct), COMMETHOD([], HRESULT, "SetPropertyValue", _id, (["in"], ctypes.c_int), _oct, _oct),
        COMMETHOD([], HRESULT, "SetDefaultEndpoint", (["in"], ctypes.c_wchar_p, "id"), (["in"], ctypes.c_uint, "role"))]


def _politique():
    return comtypes.CoCreateInstance(GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}"), _Politique, comtypes.CLSCTX_ALL)


def format_audio(canaux, masque, bits, flottant, frequence=48000):
    """WAVEFORMATEXTENSIBLE, tel que Windows le range."""
    bloc = canaux * bits // 8
    return struct.pack("<HHIIHHHHI", 0xFFFE, canaux, frequence, frequence * bloc, bloc, bits, 22, bits, masque) + bytes(GUID("{0000000%d-0000-0010-8000-00aa00389b71}" % (3 if flottant else 1)))


def est_cable(appareil):
    return bool(appareil) and (appareil.get("cable") is True or sorties.du_cable(appareil.get("nom")))


def deplace(appareil, avant):
    """Parti sur le câble, ou sur l'écran alors qu'il n'y était pas."""
    return est_cable(appareil) or bool(appareil) and appareil.get("ecran") is True and avant.get("ecran") is not True


class Systeme:
    """Ce que Windows fait ici ; remplacé dans les tests."""

    def installe(self):
        for vue in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _CLE, 0, winreg.KEY_READ | vue))
                return True
            except FileNotFoundError:
                pass
        return False

    def montre(self):
        return sorties.cable_present()

    def _enumerateur(self):
        comtypes.CoInitialize()
        return comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)

    def defauts(self):
        """{rôle: {"id", "nom"}} ; un rôle sans appareil manque."""
        e, r = self._enumerateur(), {}
        for cle, (flux, role, _) in ROLES.items():
            for x in ((0, 1) if role == 1 else (2,)):  # 0 et 1 : la même ligne dans Windows, mais un programme peut n'en changer qu'une
                try:
                    d = e.GetDefaultAudioEndpoint(flux, x)
                    lu = sorties.decrire_id(d.GetId(), AudioUtilities.CreateDevice(d).FriendlyName or "?")
                    if cle not in r or est_cable(lu):
                        r[cle] = lu
                except comtypes.COMError:
                    pass
        return r

    def cable(self):
        """Identifiant de CABLE Input et nombre de ses canaux, ou None s'il n'est pas (encore) là."""
        e = self._enumerateur()
        liste = e.EnumAudioEndpoints(0, 1)
        for i in range(liste.GetCount()):
            d = liste.Item(i)
            nom = AudioUtilities.CreateDevice(d).FriendlyName or ""
            if est_cable(sorties.decrire_id(d.GetId(), nom)) and not seize(nom):
                with contextlib.suppress(comtypes.COMError):  # à moitié désinstallé, il ne s'ouvre plus
                    with format_mixage(d.Activate(IAudioClient._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioClient)) as (_, f):
                        return d.GetId(), f.nChannels
        return None

    def regler_canaux(self, appareil, canaux):
        """8 : 7.1, 48 kHz, 24 bits, les huit haut-parleurs déclarés, comme dans « Configurer » de Windows. 2 : la stéréo d'usine de VB-CABLE."""
        masque, p = 0x63F if canaux == 8 else 3, _politique()
        v = _Valeur(type=19, entier=masque)  # VT_UI4
        p.SetPropertyValue(appareil, 0, ctypes.addressof(HAUT_PARLEURS), ctypes.addressof(v))
        p.SetDeviceFormat(appareil, *(ctypes.cast(ctypes.create_string_buffer(format_audio(canaux, masque, bits, fl), 40), ctypes.c_void_p) for bits, fl in ((24, False), (32, True))))

    def inscrire(self):
        demarrage.une_fois()
        if elevation.administrateur():  # depuis l'installeur ; sinon, `deleguer` s'en est chargé
            demarrage.preparer_reprise(demarrage.mon_sid())

    def deleguer(self):
        """Depuis la page : un second Onde, administrateur, ouvre VB-Audio et prépare la reprise rapide. Un seul accord pour les deux. Faux : à faire ici."""
        if not getattr(sys, "frozen", False) or elevation.administrateur():
            return False
        if elevation.lancer(sys.executable, ["--ouvrir-vbcable", demarrage.mon_sid()], 960):
            raise OSError("L'installation de VB-CABLE n'a pas abouti.")
        return True

    def branches(self):
        liste = self._enumerateur().EnumAudioEndpoints(2, 1)
        return {liste.Item(i).GetId() for i in range(liste.GetCount())}

    def choisir(self, cle, appareil):
        flux, role, _ = ROLES[cle]
        p = _politique()
        for r in ((0, 1) if role == 1 else (2,)):
            p.SetDefaultEndpoint(appareil, r)

    def lancer(self, programme):
        return elevation.lancer(programme, [], 900)

    def remettre(self):
        sorties.remettre()

    def allume(self):
        return demarrage.allume()


def seize(nom):
    """« CABLE In 16ch » : la seconde sortie du câble, à 16 canaux."""
    return "16ch" in nom.lower().replace(" ", "")


def controler(paquet=None):
    """Le zip officiel, à l'octet près, sinon rien."""
    paquet = Path(paquet or PAQUET)
    if not paquet.is_file():
        raise OSError("Le paquet de VB-CABLE manque dans cette version d'Onde.")
    if telechargement.empreinte(paquet) != EMPREINTE:
        raise OSError("Le paquet de VB-CABLE a été modifié. Il n'est pas lancé.")
    return paquet


class Cable:
    """Installation, puis suivi jusqu'à ce que tout soit remis. dire(titre, texte) : la petite carte."""

    def __init__(self, dossier=reglages.DOSSIER, systeme=None, paquet=None, dire=lambda titre, texte: None, horloge=time.monotonic):
        self._fiche, self._s, self._paquet, self.dire = Path(dossier) / FICHE, systeme or Systeme(), paquet, dire
        self._horloge, self._depuis = horloge, 0
        self._vus, self._branches, self._echecs, self._essaye, self._installe = {}, None, 0, False, False
        self._debut, self._fois = None, {}  # début de la surveillance d'après le redémarrage ; remises par rôle
        self._verrou = threading.RLock()  # la page et le fil du surround

    @property
    def installe(self):
        return self._s.installe()

    @property
    def moitie(self):
        """Désinstallé, mais encore là : Windows attend un redémarrage pour finir."""
        return not self._s.installe() and self._s.montre()

    def _lire(self):
        f = reglages.lire(self._fiche)
        if not isinstance(f, dict) or not isinstance(f.get("avant"), dict) or not isinstance(f.get("demarrage"), (int, float)):
            return None
        f["avant"] = {r: a for r, a in f["avant"].items() if r in ROLES and isinstance(a, dict) and isinstance(a.get("id"), str) and isinstance(a.get("nom"), str)}
        for k in ("faits", "remis", "remis_ici", "vus_bons"):  # absents d'une fiche de la 0.48
            f[k] = [r for r in f[k] if r in ROLES] if isinstance(f.get(k), list) else []
        return f

    def _redemarre(self, f):
        return demarrage.redemarre(f["demarrage"], self._s.allume)

    @property
    def attend_redemarrage(self):
        """Installé, mais Windows n'a pas encore redémarré : rien d'autre à faire avant."""
        f = self._lire()
        return bool(f) and f.get("reprise") is True and not self._redemarre(f) and self._s.installe()

    @property
    def attend(self):
        """Installé par Onde, et quelque chose reste à remettre ou à vérifier."""
        f = self._lire()
        return bool(f) and not f.get("fini")

    @property
    def reprise(self):
        """La page d'après le redémarrage reste à montrer."""
        f = self._lire()
        return bool(f) and f.get("reprise") is True and self._redemarre(f) and self._s.installe()

    def installer(self):
        self._installe = True  # pendant ce temps, `suivre` croirait le câble retiré et jetterait la fiche
        try:
            return self._installer()
        finally:
            self._installe = False

    def _installer(self):
        """« deja », « fait » (redémarrage à faire), « redemarrer » (l'ancien n'est pas fini de retirer), « refuse » ou « echec ». Ne lève jamais : l'installation d'Onde continue."""
        try:
            if self._s.installe():
                return "deja"
            if self._s.montre():
                return "redemarrer"
            controler(self._paquet)
            reglages.ecrire(self._fiche, {"avant": self._s.defauts(), "demarrage": self._s.allume(), "reprise": True})  # avant tout changement
            if not self._s.deleguer():
                self.ouvrir()
            if self._s.installe() or self._s.montre():
                self._inscrire()
                return "fait"
            resultat = "refuse"  # sa fenêtre a été fermée sans installer
        except elevation.Refus:
            resultat = "refuse"
        except Exception:
            _journal.exception("VB-CABLE non installé")
            resultat = "echec"
        self._fiche.unlink(missing_ok=True)
        return resultat

    def ouvrir(self):
        """Le programme de VB-Audio, qui installe et désinstalle, jusqu'à ce que sa fenêtre soit fermée."""
        paquet = controler(self._paquet)
        with tempfile.TemporaryDirectory(prefix="vbcable-", ignore_cleanup_errors=True) as d:
            with zipfile.ZipFile(paquet) as z:
                z.extractall(d)
            with telechargement.verrouille(Path(d) / INSTALLEUR, EMPREINTE_INSTALLEUR):  # il reçoit les droits administrateur
                self._s.lancer(Path(d) / INSTALLEUR)

    def retirer(self):
        """« retire » (redémarrage à faire avant de le réinstaller), « absent » ou « refuse ». La sortie et le micro qu'il emporte sont remis."""
        if not self._s.installe():
            return "retire" if self._s.montre() else "absent"
        avant = self._s.defauts()
        try:
            self.ouvrir()
        except elevation.Refus:
            return "refuse"
        if self._s.installe():
            return "refuse"  # sa fenêtre a été fermée sans rien retirer
        self._fiche.unlink(missing_ok=True)
        ici, branches = self._s.defauts(), self._s.branches()
        for r, a in avant.items():
            if deplace(ici.get(r), a) and not est_cable(a) and a["id"] in branches:
                try:
                    self._s.choisir(r, a["id"])
                except (OSError, comtypes.COMError):
                    _journal.exception("Appareil par défaut non remis")
        try:
            self._s.remettre()  # ce qui était déjà sur le câble
        except (OSError, comtypes.COMError):
            _journal.exception("Appareil par défaut non remis")
        return "retire"

    def _inscrire(self):
        """Onde s'ouvrira une fois après le redémarrage, même demandé plus tard à la main. Sans lui, tout marche en ouvrant Onde soi-même."""
        try:
            self._s.inscrire()
        except OSError:
            _journal.exception("Reprise après le redémarrage non inscrite")

    def au_lancement(self):
        """Onde ouvert avant le redémarrage : Windows a pu oublier la reprise (session fermée puis rouverte)."""
        f = self._lire()
        if f and f.get("reprise") and not self._redemarre(f) and self._s.installe():
            self._inscrire()
        self.suivre()

    def garder_le_son(self, passages=4):
        """Depuis l'installeur : Onde ne s'ouvrira qu'après le redémarrage, et sans lui le son resterait sur le câble jusque-là."""
        for _ in range(passages):
            self.suivre()
            time.sleep(1)
        with self._verrou:
            if f := self._lire():
                self._garder(f | {"remis_ici": [], "vus_bons": []})  # si Windows change encore ensuite, ce ne sera pas pris pour un choix de l'utilisateur

    def suivre(self):
        """Un passage : remet ce qui est passé sur le câble, règle le 7.1. Rappelé tant que `attend`."""
        with self._verrou:
            f = self._lire()
            if not f or f.get("fini") or self._installe:
                return
            if not self._s.installe() and not self._s.montre():  # VB-CABLE retiré depuis
                self._fiche.unlink(missing_ok=True)
                return
            avant, apres = json.dumps(f), self._redemarre(f)
            if apres and not f.get("apres"):
                f["apres"], f["remis_ici"], f["vus_bons"] = True, [], []  # Windows a pu tout changer encore en redémarrant : une dernière fois
                f["canaux"] = ""  # le format aussi se revérifie
            if apres and self._debut is None:
                self._debut = self._horloge()
            neufs = self._remettre(f, apres)
            page = f.get("reprise")  # elle le dira, après le redémarrage ; avant, le son est gardé sans rien annoncer
            self._regler_71(f)
            f["fini"] = apres and set(f["faits"]) == set(f["avant"]) and bool(f.get("canaux"))
            if json.dumps(f) != avant:
                self._garder(f)
        if neufs and not page:
            self.dire(phrase(neufs), "VB-CABLE avait pris leur place dans Windows")

    def _remettre(self, f, apres):
        ici, branches, neufs = self._s.defauts(), self._s.branches(), []
        if branches != self._branches:
            self._depuis = self._horloge()
        calme = self._horloge() - self._depuis >= CALME
        for r, vieux in f["avant"].items():
            if r in f["faits"]:
                continue
            maintenant, vu = ici.get(r), self._vus.get(r)
            if not deplace(maintenant, vieux):
                if calme and maintenant and vieux["id"] in branches:  # déjà bon, ou choisi par l'utilisateur
                    if not apres:
                        f["avant"][r] = maintenant  # son nouveau choix sera remis, pas l'ancien
                    elif self._horloge() - self._debut >= VEILLE:
                        f["faits"].append(r)
                    if r not in f["vus_bons"]:
                        f["vus_bons"].append(r)
            # Personne n'a rien branché, et il vient de changer ; ou il était bon quand Onde a été fermé : c'est l'utilisateur.
            elif est_cable(vieux) or (calme and not deplace(vu, vieux) if vu else r in f["remis_ici"] or r in f["vus_bons"]) or self._fois.get(r, 0) >= 5:
                if est_cable(maintenant):
                    f["faits"].append(r)
                else:
                    f["avant"][r] = maintenant  # l'écran, choisi
            elif vieux["id"] in branches and self._echecs < 3:
                try:
                    self._s.choisir(r, vieux["id"])
                    self._fois[r] = self._fois.get(r, 0) + 1
                    if deplace(self._s.defauts().get(r), vieux):
                        raise OSError("Windows n'a pas gardé ce choix")
                    f["remis_ici"].append(r)
                    f["remis"] = [*dict.fromkeys([*f["remis"], r])]
                    f["vu"] = False
                    neufs.append(r)
                except (OSError, comtypes.COMError):
                    _journal.exception("Appareil par défaut non remis")
                    self._echecs += 1
        self._vus, self._branches = (self._s.defauts() if neufs else ici), branches
        return neufs

    def _regler_71(self, f):
        """Une seule fois par installation : une stéréo remise ensuite à la main reste."""
        if not f.get("canaux") and self._s.cable():
            f["canaux"] = "ok" if self.regler_71() else "echec"

    def regler_71(self):
        """Vrai si CABLE Input est en 7.1, relu dans Windows. Au plus un essai par lancement d'Onde."""
        try:
            c = self._s.cable()
            if c and c[1] != 8 and not self._essaye:
                self._essaye = True
                self._s.regler_canaux(c[0], 8)
                for _ in range(10):  # Windows reconstruit la sortie
                    c = self._s.cable()
                    if c and c[1] == 8:
                        break
                    time.sleep(.1)
            return bool(c) and c[1] == 8
        except (OSError, comtypes.COMError):
            _journal.exception("CABLE Input non réglé en 7.1")
            return False

    def _garder(self, f):
        reglages.ecrire(self._fiche, f)

    def etat(self):
        """a_redemarrer : installé, Windows pas encore redémarré. remis : phrase à montrer. attendus : appareils débranchés à remettre.
        moitie : désinstallé, redémarrage à faire. changes : ce qu'Onde n'a pas réussi à remettre. canaux : « ok », « echec » ou vide. reprise : page à montrer après le redémarrage."""
        f = self._lire()
        if not f:
            return {"a_redemarrer": False, "remis": "", "attendus": [], "changes": [], "canaux": "", "reprise": False, "moitie": self.moitie}
        apres, ici, branches = self._redemarre(f), {}, set()
        if not f.get("fini"):
            ici, branches = self._s.defauts(), self._s.branches()
        reste = {r: a for r, a in f["avant"].items() if r not in f["faits"] and not f.get("fini") and deplace(ici.get(r), a) and not est_cable(a)}
        return {"a_redemarrer": not apres and self._s.installe(), "remis": "" if f.get("vu") or f.get("reprise") and not apres else phrase([r for r in f["remis"] if r not in reste]), "canaux": f.get("canaux") or "", "moitie": self.moitie,
                "attendus": [*dict.fromkeys(a["nom"] for a in reste.values() if a["id"] not in branches)], "reprise": apres and f.get("reprise") is True,
                "changes": [{"role": r, "titre": ROLES[r][2], "avant": a["nom"], "maintenant": ici[r]["nom"]} for r, a in reste.items() if a["id"] in branches]
                if self._echecs >= 3 else []}

    def remettre(self):
        """Le bouton, quand Onde n'y est pas arrivé tout seul."""
        self._echecs = 2  # encore un essai
        self.suivre()
        if self.etat()["changes"]:
            raise OSError("Windows n'a pas gardé ce choix. Change-le dans Paramètres, Système, Son.")

    def laisser(self):
        with self._verrou:
            if f := self._lire():
                self._garder(f | {"faits": [*f["avant"]]})

    def vu(self, quoi):
        """« remis » : la phrase a été lue. « reprise » : la page d'après le redémarrage aussi."""
        with self._verrou:
            if f := self._lire():
                self._garder(f | ({"reprise": False, "vu": True} if quoi == "reprise" else {"vu": True}))


def phrase(roles):
    sortie, micro = any(r in ("sortie", "appels") for r in roles), any(r in ("micro", "micro_appels") for r in roles)
    return "Ta sortie et ton micro ont été remis" if sortie and micro else "Ta sortie a été remise" if sortie else "Ton micro a été remis" if micro else ""
