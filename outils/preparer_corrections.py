"""Prépare onde/corrections/corrections.json à partir d'OPRA (https://github.com/opra-project/OPRA). À relancer quand la base change.

    .venv/Scripts/python outils/preparer_corrections.py [version d'OPRA, un commit ; la dernière par défaut]

Seules deux sources sont gardées, parce que leur licence est confirmée par leur auteur (voir onde/corrections/LICENCE.txt) :
oratory1990 et RTINGS. Les fiches « AutoEQ » d'OPRA viennent de mesures à l'origine douteuse : exclues.
"""
import collections
import json
import re
import sys
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from onde.config_apo import Bande, coefficients  # noqa: E402
from onde.correction import FREQUENCES, LIMITE, bandes  # noqa: E402

VERS = Path(__file__).resolve().parent.parent / "onde" / "corrections" / "corrections.json"
DEPOT = "opra-project/OPRA"
TYPES = {"peak_dip": "peaking", "low_shelf": "lowshelf", "high_shelf": "highshelf"}
FORMES = {"over_the_ear": "casque", "on_ear": "casque", "in_ear": "écouteurs", "earbuds": "écouteurs"}
F = np.array([20 * 2 ** (k / 12) for k in range(120)])
Z = np.exp(-2j * np.pi * F / 48000)
UTILE = (F >= 25) & (F <= 9000)
DEMANDE = 9  # dB : au-delà, la mesure ou le casque est trop particulier pour ±6 dB
PENTE = 9  # dB par octave
ERREUR = 1  # dB en moyenne, entre la correction voulue et celle des filtres larges
DESACCORD = 3  # dB en moyenne entre deux labos : « Mesures peu sûres »
SECONDAIRE = re.compile(r"graphic|octave|\d+ ?band|crinacle|usound", re.I)  # même mesure, autre réglage


def courbe(liste):
    # Q n'est jamais lu pour un plateau (0,707) : les fiches y mettent 0,7.
    y = np.zeros(len(F))
    for b in liste:
        if b.g:
            num, den = coefficients(b, 48000)  # fréquence de travail d'oratory1990
            y += 20 * np.log10(abs(np.polyval(num[::-1], Z) / np.polyval(den[::-1], Z)))
    return y


UNITE = np.array([courbe(bandes([float(i == j) for j in range(len(FREQUENCES))])) for i in range(len(FREQUENCES))]).T


def lisse(y, octaves):
    n = round(octaves * 6)
    return np.array([y[max(0, k - n):k + n + 1].mean() for k in range(len(y))])


def voulue(c):
    """Tendance à corriger : lissée à 2/3 d'octave, puis à 2 octaves dans les aigus, où chaque tête donne d'autres pics ; rien après 11 kHz."""
    centre = lambda y: y - y[(F >= 300) & (F <= 3000)].mean()  # noqa: E731
    c = centre(c)
    aigus = np.clip(np.log2(F / 3000), 0, 1)
    y = lisse(c, 2 / 3) * (1 - aigus) + lisse(c, 2) * aigus
    return centre(y * (1 - np.clip(np.log2(F / 8000) / 0.5, 0, 1)))


def ajuster(v):
    """Gains des filtres larges, ou la raison du rejet."""
    if abs(v[UTILE]).max() > DEMANDE:
        return "demande plus de 9 dB"
    but, g = np.clip(v, -LIMITE, LIMITE), np.zeros(len(FREQUENCES))
    for _ in range(12):  # les cloches ne s'ajoutent pas tout à fait : on corrige l'écart
        reste = np.concatenate([(but - courbe(bandes(g)))[UTILE], np.zeros(len(g))])
        g = np.clip(g + 0.8 * np.linalg.lstsq(np.vstack([UNITE[UTILE], 0.25 * np.eye(len(g))]), reste, rcond=None)[0], -LIMITE, LIMITE)
    g = np.round(g, 1) + 0.0  # sans « -0 »
    y = courbe(bandes(g))
    if abs(y).max() > LIMITE + 0.05:
        return "dépasse 6 dB"
    if abs(np.diff(y)).max() * 12 > PENTE:
        return "saut brutal"
    if abs(y - but)[UTILE].mean() > ERREUR:
        return "filtres larges insuffisants"
    return g.tolist()


def reponse(fiche):
    liste = []
    for b in fiche["parameters"]["bands"]:
        if b["type"] not in TYPES:
            return None
        liste.append(Bande(TYPES[b["type"]], b["frequency"], b["gain_db"], b.get("q", 0.7)))
    return courbe(liste)


def choisir(fiches):
    """{variante: (fiche, source)}. oratory1990 d'abord ; les variantes (coussinets, réduction de bruit) restent à part."""
    r = {}
    for e in fiches:
        if e["author"] != "oratory1990" or not e["details"].startswith("Harman Target"):
            continue
        v = e["details"].partition("•")[2].strip()
        if not SECONDAIRE.search(v):
            r.setdefault(v.lower(), (v, e))
    return {v: (e, "oratory1990") for v, e in r.values()}


def de_rtings(fiches, forme):
    # Cible faite pour le banc de RTINGS (B&K 5128) : SoundGuys pour les casques, Harman intra pour les écouteurs.
    cible = "Target_Harman_IEM" if forme == "écouteurs" else "Target_SoundGuys_Consumer"
    l = [e for e in fiches if e["author"] == "Rtings/AutoEQ" and e["details"].startswith(cible) and "Consolidated" in e["details"]]
    return max(l, key=lambda e: len(e["parameters"]["bands"])) if l else None


def construire(lignes):
    """(casques, bilan) d'après les lignes de la base OPRA."""
    produits, marques, fiches = {}, {}, collections.defaultdict(list)
    for d in lignes:
        if d["type"] == "product":
            produits[d["id"]] = d["data"]
        elif d["type"] == "vendor":
            marques[d["id"]] = d["data"]["name"]
        elif d["type"] == "eq" and d["data"]["author"] in ("oratory1990", "Rtings/AutoEQ"):
            fiches[d["data"]["product_id"]].append(d["data"])
    cle = lambda p: re.sub(r"[^a-z0-9]|edition", "", (marques.get(p.split("::")[0], "") + produits[p]["name"]).lower())  # noqa: E731
    groupes = collections.defaultdict(list)  # le même casque existe parfois sous deux identifiants
    for p in sorted(fiches):
        groupes[cle(p)].append(p)
    casques, bilan = [], collections.Counter()
    for ids in groupes.values():
        toutes = [e for p in ids for e in fiches[p]]
        p = next((p for p in ids if any(e["author"] == "oratory1990" for e in fiches[p])), ids[0])
        marque, modele = marques.get(p.split("::")[0], p.split("::")[0]), produits[p]["name"]
        forme = FORMES.get(produits[p].get("subtype"))
        gardees, autre = choisir(toutes), de_rtings(toutes, forme)
        if forme is None or not (gardees or autre):
            bilan["sans fiche utilisable"] += 1
            continue
        seconde = reponse(autre) if autre and gardees else None
        for variante, (e, source) in (gardees or {"": (autre, "RTINGS")}).items():
            c = reponse(e)
            if c is None:
                bilan["filtre non géré"] += 1
                continue
            v, sur = voulue(c), "preliminary" not in variante
            if seconde is not None and abs(v - voulue(seconde))[(F > 50) & (F < 6300)].mean() > DESACCORD:
                v, sur = v / 2, False
            g = ajuster(v)
            if isinstance(g, str):
                bilan[g] += 1
                continue
            bilan["gardées"] += 1
            casques.append([marque, modele, variante, forme, source, g, sur])
    casques.sort(key=lambda c: [str(x).lower() for x in c[:3]])
    bilan["modèles"] = len({(c[0], c[1]) for c in casques})
    bilan["peu sûres"] = sum(not c[6] for c in casques)
    return casques, bilan


def main():
    lire = lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "corrections"}), timeout=60).read()  # noqa: E731
    version = sys.argv[1] if len(sys.argv) > 1 else json.loads(lire(f"https://api.github.com/repos/{DEPOT}/commits/main"))["sha"]
    base = lire(f"https://raw.githubusercontent.com/{DEPOT}/{version}/dist/database_v1.jsonl").decode("utf-8")
    casques, bilan = construire(json.loads(l) for l in base.splitlines() if l.strip())
    entete = {"licence": "CC BY-SA 4.0, voir LICENCE.txt", "source": f"https://github.com/{DEPOT}", "version": version}
    lignes = ",\n".join(json.dumps(c, ensure_ascii=False, separators=(",", ":")) for c in casques)
    VERS.write_text(json.dumps(entete, ensure_ascii=False)[:-1] + ',\n"casques": [\n' + lignes + "\n]}\n", "utf-8", newline="\n")
    print(version, dict(bilan), f"{VERS.stat().st_size / 1000:.0f} Ko")


if __name__ == "__main__":
    main()
