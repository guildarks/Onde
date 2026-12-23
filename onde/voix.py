"""« Calibrer ma voix » : compare une lecture de 15 secondes à une voix moyenne publiée, et en tire des filtres larges.

Référence : D. Byrne et al., « An international comparison of long-term average speech spectra », JASA 96(4), 1994, p. 2108,
valeurs du tableau 1 de Moore, Stone, Füllgrabe, Glasberg et Puria, 2008 : https://pmc.ncbi.nlm.nih.gov/articles/PMC2688776/
Ce sont des niveaux par hertz (« in a 1-Hz wide band »), pas par tiers d'octave : la voix est donc mesurée par hertz aussi.
Le résultat est lié à un micro, dans ma-voix.json. Le son, lui, n'est jamais écrit.
"""
import functools
import math
from pathlib import Path

import numpy as np

from . import reglages as fichiers
from .config_apo import OREILLE, Effets, filtres, gain_db
from .correction import FREQUENCES, LIMITE, bandes
from .spectre import ECHELLE_VOIX, Analyse

CENTRES = (100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000)
_GRAVE = (35.8, 38.1, 36.1, 36.5, 37.1, 36.4, 37.7, 37.0, 34.0, 28.0, 24.5, 24.1, 21.6, 17.0, 16.3, 13.3, 11.3, 8.8, 6.7, 4.7, 3.3, 0.1, -0.3)  # hommes
_AIGUE = (18.9, 20.5, 32.7, 40.5, 38.3, 34.5, 37.0, 36.1, 33.8, 30.3, 25.7, 22.7, 21.0, 17.1, 14.7, 13.1, 10.6, 9.0, 8.6, 7.2, 6.4, 3.2, 0.4)  # femmes
REFERENCES = {"grave": _GRAVE, "aigue": _AIGUE,
              "moyenne": tuple(10 * math.log10((10 ** (a / 10) + 10 ** (b / 10)) / 2) for a, b in zip(_GRAVE, _AIGUE))}
SURS = (200, 8000)  # Hz : dessous, la référence change trop d'une voix à l'autre ; dessus, d'un micro à l'autre
MARGE = 10  # dB au-dessus du bruit : sinon la bande n'est que du bruit, et n'est jamais montée
NATUREL = 1.5  # dB : un écart plus petit fait partie de la voix, il reste
TOTAL = 12  # dB, style et calibrage ensemble
FAIBLE, BRUIT, PAROLE = -45, 12, 6  # dB sous le maximum, dB entre voix et bruit, secondes de voix
_F = np.array([50 * 2 ** (k / 12) for k in range(96)])


def _courbe(liste, f=_F, fe=48000):
    return sum((np.array([gain_db(b, x, fe) for x in f]) for b in liste if b.g), np.zeros(len(f)))


_COURBE_OREILLE = _courbe([OREILLE])
_UNITE = np.array([_courbe(bandes([float(i == j) for j in range(len(FREQUENCES))])) for i in range(len(FREQUENCES))]).T


def spectre(x, frequence):
    """(voix, bruit, secondes de voix, écart voix-bruit en dB) : puissance par hertz dans chaque tiers d'octave (nan : hors du micro)."""
    n = 4096 * max(1, round(frequence / 48000))
    trames = np.lib.stride_tricks.sliding_window_view(np.asarray(x, np.float64), n)[::n // 2]
    p = np.abs(np.fft.rfft(trames * np.hanning(n))) ** 2
    f = np.fft.rfftfreq(n, 1 / frequence)
    niveau = p[:, (f >= 100) & (f <= 8000)].sum(axis=1) + 1e-12
    calmes = niveau <= np.quantile(niveau, 0.05)
    bruit = niveau[calmes].mean()
    parle = (niveau > np.quantile(niveau, 0.95) / 300) & (niveau > 4 * bruit)
    par_bande = lambda q: np.array([q[(f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))].mean()  # noqa: E731
                                    if c * 2 ** (1 / 6) < frequence / 2 else np.nan for c in CENTRES])
    if not parle.any():
        return par_bande(p.mean(axis=0)), par_bande(p.mean(axis=0)), 0.0, 0.0
    return (par_bande(p[parle].mean(axis=0)), par_bande(p[calmes].mean(axis=0)), parle.sum() * (n // 2) / frequence,
            10 * math.log10(niveau[parle].mean() / bruit))


def analyser(x, frequence, genre):
    """{"gains"} des filtres larges, ou {"probleme"} : ce qu'il faut changer avant de recommencer."""
    if len(x) < frequence * PAROLE or not np.any(x):
        return {"probleme": "court" if np.any(x) else "rien"}
    if np.count_nonzero(np.abs(x) >= 0.99) > 20:
        return {"probleme": "sature"}
    voix, bruit, duree, ecart = spectre(x, frequence)
    if ecart < BRUIT:
        return {"probleme": "bruit"}
    if duree < PAROLE:
        return {"probleme": "court"}
    if 10 * math.log10(np.mean(np.square(x, dtype=np.float64)) + 1e-12) < FAIBLE:
        return {"probleme": "faible"}
    return {"gains": corriger(voix, bruit, REFERENCES[genre]), "genre": genre}


def corriger(voix, bruit, reference):
    c, reference = np.array(CENTRES), np.array(reference)
    claire = np.nan_to_num(voix) > 10 ** (MARGE / 10) * np.nan_to_num(bruit)  # il y a de la voix dans cette bande
    utiles = claire & (c >= SURS[0]) & (c <= SURS[1])
    if utiles.sum() < 6:
        return [0.0] * len(FREQUENCES)
    ecart = np.zeros(len(c))
    ecart[utiles] = reference[utiles] - 10 * np.log10((voix - np.nan_to_num(bruit))[utiles])
    milieu = utiles & (c >= 300) & (c <= 3000)
    ecart[utiles] -= ecart[milieu if milieu.any() else utiles].mean()
    # Grandes tendances seulement : moyenne sur plus d'une octave, puis tout ce qui est « naturel » est laissé.
    o = np.log2(c)
    large = np.array([np.average(ecart[utiles], weights=np.exp(-0.5 * ((o[utiles] - x) / 0.4) ** 2)) for x in o])
    large = np.sign(large) * np.maximum(0, abs(large) - NATUREL)
    but = np.interp(np.log2(_F), o, np.where(utiles, np.clip(large, -LIMITE, LIMITE), 0))
    # Zones sans voix : la courbe n'y monte pas, quitte à corriger moins à côté.
    muettes = np.array([not claire[abs(o - math.log2(f)).argmin()] or f < SURS[0] * 0.85 for f in _F])
    poids = np.where(muettes, 3.0, 1.0)
    g = np.zeros(len(FREQUENCES))
    for _ in range(12):
        reste = np.concatenate([(but - _courbe(bandes(g))) * poids, np.zeros(len(g))])
        g = np.clip(g + 0.8 * np.linalg.lstsq(np.vstack([_UNITE * poids[:, None], 0.25 * np.eye(len(g))]), reste, rcond=None)[0], -LIMITE, LIMITE)
    g[:2] = np.minimum(g[:2], 0)
    for _ in range(200):
        y = _courbe(bandes(g))
        trop = muettes & (y > 0.3)
        if not trop.any():
            break
        # Le filtre montant qui pèse le plus sur la pire de ces fréquences baisse d'un peu.
        pire = np.where(trop, y, -99).argmax()
        g[(np.maximum(g, 0) * _UNITE[pire]).argmax()] -= 0.2
    y = abs(_courbe(bandes(g))).max()
    return (np.round(g * min(1, (LIMITE - 0.05) / max(y, 1e-9)), 1) + 0.0).tolist()


# Le dessin : la voix lue et la référence passent par la même analyse que les barres, pour se comparer à l'œil.
BARRES = 96


def _barres_moyennes(x, frequence, echelle, gain=1):
    """Hauteur moyenne de chaque barre pendant que la voix parle."""
    a, pas = Analyse(frequence, **echelle), frequence // 20
    l = []
    for i in range(0, len(x) - pas + 1, pas):
        a.ajouter(x[i:i + pas])
        l.append((float(np.square(x[i:i + pas], dtype=np.float64).mean()), a.barres(BARRES, 10, gain)))  # 10 s : sans lissage
    seuil = np.quantile([e for e, _ in l], 0.95) / 100
    return np.mean([b for e, b in l if e >= seuil], axis=0)


def portrait(x, frequence, gain=1):
    return np.round(_barres_moyennes(x, frequence, ECHELLE_VOIX, gain)).astype(int).tolist() if len(x) >= frequence else None


@functools.lru_cache(maxsize=8)
def reference(genre, frequence):
    """Barres de la voix de référence, à une hauteur quelconque : la page la pose à celle de la voix. None hors des mesures."""
    n = 5 * frequence
    f = np.fft.rfftfreq(n, 1 / frequence)
    db = np.interp(np.log2(np.maximum(f, 1)), np.log2(CENTRES), REFERENCES[genre])
    x = np.fft.irfft(np.fft.rfft(np.random.default_rng(1).standard_normal(n)) * 10 ** (db / 20), n)
    y = _barres_moyennes(x / x.std() * 0.05, frequence, {"bas": -225, "plage": 180})  # assez large pour ne rien couper
    y = (y / 255 * 180 - 225 - ECHELLE_VOIX["bas"]) / ECHELLE_VOIX["plage"] * 255
    milieux = 20 * 1000 ** ((np.arange(BARRES) + 0.5) / BARRES)
    return [round(float(v), 1) if CENTRES[0] <= m <= min(CENTRES[-1], frequence / 2.2) else None for v, m in zip(y, milieux)]


def doser(gains, bandes_style, effets, fe=None):
    """Filtres du calibrage, réduits si besoin : avec le style, la courbe ne dépasse pas ±12 dB (ou le style seul, s'il va plus loin)."""
    fe = fe or 48000
    f = _F[_F < fe / 2.1]
    style, plus = _courbe(filtres(bandes_style, effets, fe), f, fe), _courbe(bandes(gains), f, fe)
    for k in range(20, 0, -1):
        if np.all(abs(style + plus * k / 20) <= np.maximum(TOTAL, abs(style)) + 0.05):
            return bandes(gains, k / 20)
    return []


def au_meme_volume(x, frequence, gains, filtrer):
    """(avant, après) : le même enregistrement sans et avec le calibrage, au même volume perçu. Le plus fort est baissé."""
    avant, apres = filtrer(x, frequence, [], Effets()), filtrer(x, frequence, bandes(gains), Effets())
    # Par morceaux : bien plus rapide que d'un bloc, et la relecture n'attend pas quand un point bouge.
    n = min(4096, len(x))
    oreille = 10 ** (np.interp(np.fft.rfftfreq(n, 1 / frequence), _F, _COURBE_OREILLE) / 10)
    force = [float(np.sqrt((np.abs(np.fft.rfft(y[:len(y) // n * n].reshape(-1, n))) ** 2 * oreille).sum())) or 1.0 for y in (avant, apres)]
    return [y * np.float32(min(force) / k) for y, k in zip((avant, apres), force)]


class MaVoix:
    """Le calibrage gardé pour chaque micro."""

    def __init__(self, dossier=fichiers.DOSSIER):
        self._fichier = Path(dossier) / "ma-voix.json"
        lu, self._micros = fichiers.lire(self._fichier), {}
        for guid, c in (lu.get("micros", {}) if isinstance(lu, dict) and isinstance(lu.get("micros"), dict) else {}).items():
            try:
                gains = [float(g) for g in c["gains"]]
            except (TypeError, KeyError, ValueError):
                continue
            if len(gains) == len(FREQUENCES) and all(abs(g) <= LIMITE for g in gains):
                self._micros[guid] = {"gains": gains, "actif": c.get("actif") is True}

    def etat(self, guid):
        return self._micros.get(guid)

    def garder(self, guid, gains):
        self._micros[guid] = {"gains": gains, "actif": True}
        self._ecrire()

    def activer(self, guid, actif):
        self._micros[guid]["actif"] = bool(actif)
        self._ecrire()

    def supprimer(self, guid):
        self._micros.pop(guid, None)
        self._ecrire()

    def filtres(self, guid, bandes_style, effets, fe=None):
        c = self._micros.get(guid)
        return doser(c["gains"], bandes_style, effets, fe) if c and c["actif"] else []

    def _ecrire(self):
        fichiers.ecrire(self._fichier, {"micros": self._micros})
