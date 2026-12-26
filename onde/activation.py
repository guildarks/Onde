"""Active Equalizer APO sur des appareils en pilotant sa propre fenêtre, DeviceSelector.

Ici, les décisions ; pilote.py touche à la fenêtre. Règle : tout est relu avant OK. Le moindre écart, un doute ou deux
appareils de même nom, et la fenêtre est annulée. Tourne dans un Onde séparé, lancé avec l'accord administrateur.
"""
import json
import re
from pathlib import Path
from typing import NamedTuple

from . import demarrage

MODES = ("LFX/GFX", "SFX/MFX", "SFX/EFX")
_GUID = re.compile(r"\{[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\}", re.I)


class Echec(Exception):
    """Le message est destiné à l'utilisateur. Rien n'a été validé, sauf si valide est vrai."""
    valide = False
    redemarrer = False


class Demande(NamedTuple):
    famille: str  # Render ou Capture
    nom: str
    carte: str
    actif: bool = True
    mode: str | None = None  # None : laisser Equalizer APO choisir. Sinon, ce mode, avec Auto décoché.


class Ligne(NamedTuple):
    famille: str
    nom: str
    carte: str
    cochee: bool

    @property
    def qui(self):
        return self[:3]


def regler(fenetre, demandes):
    """Coche et règle les appareils demandés, vérifie, puis valide. Rend vrai s'il faut redémarrer le PC."""
    try:
        avant = fenetre.lignes()
        noms = [l.qui for l in avant]
        for d in demandes:
            if noms.count(d[:3]) != 1:
                raise Echec(f"« {d.nom} » {'est introuvable' if d[:3] not in noms else 'apparaît plusieurs fois'} dans DeviceSelector.")
        voulu = {d[:3]: d.actif for d in demandes}
        change = False
        for l in avant:
            if voulu.get(l.qui, l.cochee) != l.cochee:
                fenetre.basculer(l.qui)
                change = True
        for d in demandes:
            if d.actif and d.mode:
                fenetre.choisir(d[:3])
                if fenetre.auto():
                    fenetre.basculer_auto()
                    change = True
                if fenetre.mode() != d.mode:
                    fenetre.regler_mode(d.mode)
                    change = True
                fenetre.choisir(d[:3])  # DeviceSelector réaffiche alors ce qu'il a vraiment retenu
                if fenetre.auto() or fenetre.mode() != d.mode or fenetre.choisie() != d[:3]:
                    raise Echec(f"Le mode {d.mode} n'a pas pu être choisi dans DeviceSelector.")
        attendu = [l._replace(cochee=voulu.get(l.qui, l.cochee)) for l in avant]
        if fenetre.lignes() != attendu:
            raise Echec("DeviceSelector n'affiche pas ce qui était prévu.")
        if change and not fenetre.peut_valider():
            raise Echec("DeviceSelector ne propose pas de valider.")
    except BaseException:
        fenetre.annuler()
        raise
    if change:
        fenetre.valider()
    else:
        fenetre.annuler()  # rien à changer ; lancé par l'installeur, DeviceSelector fait quand même son contrôle
    try:
        return fenetre.terminer()
    except Echec as e:
        e.valide = change
        raise


def changements(avant, apres):
    """Appareils cochés dont le mode n'est plus le même. avant, apres : sorties.modes()."""
    return [{"famille": a["famille"], "nom": a["nom"], "carte": a["carte"], "avant": a["mode"], "apres": apres[g]["mode"]}
            for g, a in avant.items() if g in apres and apres[g]["mode"] != a["mode"]]


def verifier(avant, apres, demandes):
    """(problèmes, changements de mode non demandés), d'après ce que Windows contient vraiment.

    Après OK, DeviceSelector contrôle tous les appareils cochés et change le mode de ceux qui échouent, demandés ou non.
    """
    qui = lambda a: (a["famille"], a["nom"], a["carte"])
    voulus, la, problemes = {d[:3]: d for d in demandes}, {qui(a): a["mode"] for a in apres.values()}, []
    for d in demandes:
        m = la.get(d[:3])
        if d.actif and m is None:
            problemes.append(f"Equalizer APO n'est pas actif sur « {d.nom} ».")
        elif not d.actif and m is not None:
            problemes.append(f"Equalizer APO est encore actif sur « {d.nom} ».")
        elif d.actif and d.mode and not set(m.split("/")) <= set(d.mode.split("/")):  # un micro n'a que le premier effet
            problemes.append(f"« {d.nom} » est en {m}, pas en {d.mode}.")
    problemes += [f"Equalizer APO n'est plus actif sur « {a['nom']} »." for g, a in avant.items() if g not in apres and qui(a) not in voulus]
    return problemes, [c for c in changements(avant, apres) if not (qui(c) in voulus and voulus[qui(c)].mode)]


def lire_demandes(d):
    """Contrôle ce que l'Onde sans droits a écrit : ce programme-ci en a."""
    demandes = []
    for x in d["appareils"]:
        if x["famille"] not in ("Render", "Capture") or x.get("mode") not in (None, *MODES):
            raise ValueError("Demande refusée")
        demandes.append(Demande(x["famille"], str(x["nom"]), str(x["carte"]), x["actif"] is True, x.get("mode")))
    return demandes


def executer(fichier, ouvrir=None, lire=None):
    """Onde.exe --activer fichier.json : fait ce que dit le fichier, relit tous les appareils et écrit le résultat à côté."""
    fichier = Path(fichier)
    r, avant = {"ok": False, "redemarrer": False, "valide": False, "changements": []}, None
    if lire is None:
        from .sorties import modes as lire
    try:
        d = json.loads(fichier.read_text("utf-8"))
        demandes = lire_demandes(d)
        if ouvrir is None:
            from .pilote import ouvrir
        avant = lire()
        with ouvrir(d.get("installeur") or None) as fenetre:
            r["redemarrer"] = regler(fenetre, demandes)
        r |= {"ok": True, "valide": True}
    except Echec as e:
        r |= {"erreur": str(e), "valide": e.valide}
    except Exception as e:
        r["erreur"] = f"DeviceSelector n'a pas répondu comme prévu ({e})."
    if avant is not None:
        try:
            problemes, r["changements"] = verifier(avant, lire(), demandes)
        except OSError as e:
            problemes = [f"L'état des appareils n'a pas pu être relu ({e})."]
        if problemes and r["ok"]:  # jamais « ok » sans l'avoir vérifié
            r |= {"ok": False, "erreur": " ".join(problemes)}
    if r["redemarrer"] and d.get("sid"):  # ce programme a les droits qu'il faut ; l'Onde ouvert ne les a pas
        demarrage.preparer_reprise(d["sid"])
    fichier.with_suffix(".resultat").write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    return 0 if r["ok"] else 1
