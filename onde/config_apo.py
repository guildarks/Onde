"""Traduit les réglages d'Onde en fichier de configuration Equalizer APO.

Rien n'est écrit sur le disque ici. La syntaxe suit le code source d'Equalizer APO
(BiQuadFilterFactory.cpp, CopyFilterFactory.cpp).
"""
import math
import re
from typing import NamedTuple

CODES = {"peaking": "PK", "lowshelf": "LSC", "highshelf": "HSC"}
# Web Audio ignore Q sur les plateaux ; cette valeur donne la même courbe.
Q_PLATEAU = 0.707
# Equalizer APO calcule ses filtres à la fréquence de la sortie : on garde le pire cas.
FREQS_ECHANTILLONNAGE = (44100, 48000, 96000, 192000)
_GUID = re.compile(r"\{[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}")


class Bande(NamedTuple):
    type: str  # clé de CODES
    f: float  # Hz
    g: float  # dB
    q: float = 1  # ignoré pour les plateaux


# Filtres de l'effet « Voix », avec leur gain à pleine intensité.
VOIX = {
    "claire": (Bande("peaking", 3000, 8, 0.8),),
    "grave": (Bande("peaking", 160, 5, 0.8), Bande("highshelf", 5000, -3)),
    "sobre": (Bande("peaking", 3500, -4, 0.8), Bande("highshelf", 8000, -4)),
}

# Niveau d'une voix moyenne par tiers d'octave, en dB (Byrne et al., 1994), et ce que l'oreille en retient.
PAROLE = dict(zip(
    (63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000),
    (38.6, 43.5, 54.4, 57.7, 56.8, 60.2, 60.3, 59.0, 62.1, 62.1, 60.5, 56.8, 53.7, 53.0, 52.0, 48.7, 48.1, 46.8, 45.6, 44.5, 44.3, 43.7, 43.4, 41.3, 40.7)))
OREILLE = Bande("highshelf", 1682, 4)  # pondération K (ITU-R BS.1770), sans son coupe-bas
# Musique type, pour estimer le volume perçu : niveau par sixième d'octave, en baisse vers les aigus et sous 60 Hz.
MUSIQUE = {f: -1.5 * max(0, math.log2(f / 125)) - 4 * max(0, math.log2(60 / f)) for f in (20 * 2 ** (i / 6) for i in range(60))}
GRAVES, MAXIMUM = 250, 12  # Hz, dB : sous cette fréquence, « Basses renforcées » ne fait jamais dépasser ce gain
COTES = 0.15  # part des côtés (gauche moins droite) dans cette musique : l'élargissement ne monte qu'eux
# Volume de voix visé pour tous les profils du micro, par rapport au micro brut. Plus haut, les profils qui montent
# beaucoup une bande ne pourraient pas suivre sans risque de saturation : tout profil fourni doit y tenir (testé).
NIVEAU_VOIX = -6


class Effets(NamedTuple):
    """Intensités entre 0 (désactivé) et 1, et style de la voix (clé de VOIX)."""

    basses: float = 0
    voix: float = 0
    largeur: float = 0
    style: str = "claire"
    propres: tuple = ()  # ((appareil, filtres), …) : correction du casque ou de la voix, pour cet appareil seulement

    def de(self, bandes, appareil):
        """Bandes du réglage, plus les filtres propres à cet appareil."""
        return [*bandes, *(b for a, l in self.propres if a == appareil for b in l)]


def generer(bandes, effets=Effets(), actif=True, micro=None, fe=None, appels=None, pre=None):
    """Contenu de onde.txt. actif=False (« Comparer sans effet ») ne traite rien.

    micro : identifiant Windows d'un micro, pour le contenu de onde-micro.txt ; fe : sa fréquence.
    appels : (identifiant, fréquence) du micro des appels s'il est différent. Il reçoit le même réglage.
    pre : préampli imposé, pour comparer deux réglages au même niveau (essai du son).
    """
    micros = [(micro, fe), *([appels] if appels else [])] if micro else [(None, None)]
    for guid, _ in micros:
        if guid is not None and not _GUID.fullmatch(guid):
            raise ValueError(f"Identifiant de micro inattendu : {guid}")
    lignes = ["# Onde - Ne pas modifier, ce fichier est remplace automatiquement"]
    for guid, fe in micros if actif else ():
        siennes = effets.de(bandes, guid) if guid else bandes
        liste = filtres(siennes, effets, fe)
        # Sans ces lignes, le réglage du casque toucherait aussi le micro, et inversement.
        # Device vaut jusqu'au Device suivant, puis jusqu'à la fin du fichier, comme Stage (DeviceFilterFactory.cpp, StageFilterFactory.cpp).
        lignes += [f"Device: {guid}", "Stage: capture"] if guid else ['If: stage != "capture"']
        lignes.append(f"Preamp: {_nombre((preampli_voix if guid else preampli)(siennes, effets, fe) if pre is None else pre, 1)} dB")
        lignes += map(_ligne, liste)
        if effets.largeur:
            # Copy lit toujours le signal d'origine : R ne reçoit pas le L déjà modifié.
            direct = _nombre(1 + effets.largeur / 2, 4)
            croise = _nombre(-effets.largeur / 2, 4)
            lignes.append(f"Copy: L={direct}*L+{croise}*R R={croise}*L+{direct}*R")
        if not guid:
            lignes.append("EndIf:")
            # Correction du casque : pour sa sortie seulement, même si Windows change de sortie sans qu'Onde soit ouvert.
            # Les lignes Preamp s'ajoutent : la seconde complète la première, pour compter la courbe entière.
            for appareil, siens in effets.propres:
                if not _GUID.fullmatch(appareil):
                    raise ValueError(f"Identifiant de sortie inattendu : {appareil}")
                ecart = 0 if pre is not None else preampli([*bandes, *siens], effets) - preampli(bandes, effets)
                lignes += [f"Device: {appareil}", f"Preamp: {_nombre(ecart, 1)} dB", *map(_ligne, filtres(siens, Effets()))]
    return "\n".join(lignes) + "\n"


def _ligne(b):
    return f"Filter: ON {CODES[b.type]} Fc {_nombre(b.f, 1)} Hz Gain {_nombre(b.g, 2)} dB Q {_nombre(_q(b), 3)}"


def preampli(bandes, effets=Effets(), fe=None):
    """Gain en dB, nul ou négatif, qui évite la saturation, effets compris. fe : fréquence, si elle est basse."""
    liste = filtres(bandes, effets, fe)
    frequences = (fe,) if fe and fe < min(FREQS_ECHANTILLONNAGE) else FREQS_ECHANTILLONNAGE
    pic = 0.0
    if liste:
        points = [5 * (22000 / 5) ** (i / 199) for i in range(200)]
        points += [b.f for b in liste]  # sinon une cloche étroite passe entre deux points
        pic = max(0.0, max(
            sum(gain_db(b, f, fe_) for b in liste)
            for fe_ in frequences for f in points if f < fe_ / 2
        ))
    # Pire cas de l'élargissement : gauche et droite en opposition, niveau x (1 + v).
    pic += 20 * math.log10(1 + effets.largeur)
    return -math.ceil(round(pic * 10, 6)) / 10 or 0.0


def volume_percu(bandes, effets=Effets()):
    """Changement de volume à l'oreille (pondération K, musique type), préampli compris, en dB. Jamais positif.

    C'est la baisse à donner au son sans effet pour ne comparer que le timbre. Une estimation : elle dépend de la musique.
    """
    liste = filtres(bandes, effets)

    def energie(gain):
        # Coupe-bas de la pondération K : 38 Hz, Q 0,5.
        return sum(10 ** ((n + gain_db(OREILLE, f) + gain(f)) / 10) / (1 + (38.1 / f) ** 2) ** 2 for f, n in MUSIQUE.items())
    change = 10 * math.log10(energie(lambda f: sum(gain_db(b, f) for b in liste)) / energie(lambda f: 0))
    change += 10 * math.log10((1 + COTES * (1 + effets.largeur) ** 2) / (1 + COTES))
    return min(0.0, math.floor(round((preampli(bandes, effets) + change) * 10, 6)) / 10) or 0.0


def doser_basses(bandes, effets):
    """Les mêmes effets, « Basses renforcées » réduites pour que le total ne dépasse pas +12 dB dans les graves.

    Avec la correction de casque la plus forte, et sans elle : le réglage reste le même quand la sortie change.
    Des bandes déjà au-dessus à elles seules restent telles quelles : c'est un choix, et l'effet n'ajoute alors rien.
    """
    if not effets.basses:
        return effets
    points = [5 * (GRAVES / 5) ** (i / 59) for i in range(60)]
    listes = [filtres([*bandes, *siens], effets._replace(basses=0)) for siens in ((), *(l for _, l in effets.propres))]
    autres = [[sum(gain_db(b, f) for b in liste) for f in points] for liste in listes]
    pire = [max(g) for g in zip(*autres)]
    possible = next((g for g in range(int(round(90 * effets.basses, 6)), 0, -1)  # par dixième de dB
                     if all(p + gain_db(Bande("lowshelf", 90, g / 10), f) <= MAXIMUM for p, f in zip(pire, points))), 0)
    return effets if possible == int(round(90 * effets.basses, 6)) else effets._replace(basses=possible / 90)


def causes(bandes, effets, ici):
    """[(nom, dB)] : ce que chaque réglage coûte en volume. ici : bandes et correction du casque.

    Pour un effet, ce que le couper rendrait ; pour les bandes, leur préampli à elles seules.
    """
    total = preampli(ici, doser_basses(bandes, effets))
    essais = [("bandes", -preampli(bandes))]
    for nom in ("basses", "voix", "largeur"):
        if getattr(effets, nom):
            sans = effets._replace(**{nom: 0})
            essais.append((nom, preampli(ici, doser_basses(bandes, sans)) - total))
    if len(ici) > len(bandes):
        sans = effets._replace(propres=())
        essais.append(("correction", preampli(bandes, doser_basses(bandes, sans)) - total))
    return sorted(((n, round(v, 1)) for n, v in essais if v >= 0.5), key=lambda c: -c[1])


def preampli_voix(bandes, effets=Effets(), fe=None):
    """Préampli du micro : même volume de voix d'un profil à l'autre, sans jamais dépasser celui qui évite la saturation."""
    liste = filtres(bandes, effets, fe)

    def energie(gain):
        return sum(10 ** ((n + gain_db(OREILLE, f) + gain(f)) / 10) for f, n in PAROLE.items() if f < (fe or 48000) / 2)
    change = 10 * math.log10(energie(lambda f: sum(gain_db(b, f, fe or 48000) for b in liste)) / energie(lambda f: 0))
    return min(preampli(bandes, effets, fe), math.floor(round((NIVEAU_VOIX - change) * 10, 6)) / 10)


def coefficients(bande, fe):
    """(numérateur, dénominateur) du filtre d'une bande, pour un son échantillonné à fe (mêmes formules que BiQuad.cpp)."""
    a = 10 ** (bande.g / 40)
    w0 = 2 * math.pi * bande.f / fe
    cos0 = math.cos(w0)
    alpha = math.sin(w0) / (2 * _q(bande))
    if bande.type == "peaking":
        num = (1 + alpha * a, -2 * cos0, 1 - alpha * a)
        den = (1 + alpha / a, -2 * cos0, 1 - alpha / a)
    else:
        # Le plateau aigu est le plateau grave avec le signe du cosinus inversé.
        s = 1 if bande.type == "lowshelf" else -1
        beta = 2 * math.sqrt(a) * alpha
        num = (
            a * (a + 1 - s * (a - 1) * cos0 + beta),
            2 * s * a * (a - 1 - s * (a + 1) * cos0),
            a * (a + 1 - s * (a - 1) * cos0 - beta),
        )
        den = (
            a + 1 + s * (a - 1) * cos0 + beta,
            -2 * s * (a - 1 + s * (a + 1) * cos0),
            a + 1 + s * (a - 1) * cos0 - beta,
        )
    return num, den


def gain_db(bande, f, fe=48000):
    """Gain en dB d'une bande à la fréquence f, pour une sortie échantillonnée à fe."""
    num, den = coefficients(bande, fe)
    w = 2 * math.pi * f / fe
    z = complex(math.cos(w), -math.sin(w))
    return 20 * math.log10(
        abs(num[0] + num[1] * z + num[2] * z * z) / abs(den[0] + den[1] * z + den[2] * z * z)
    )


def filtres(bandes, effets, fe=None):
    """Bandes utiles, effets compris, une fois les valeurs vérifiées.

    fe écarte celles qu'un appareil à basse fréquence ne peut pas rendre : le filtre y serait instable.
    """
    for b in bandes:
        if b.type not in CODES:
            raise ValueError(f"Type de bande inconnu : {b.type}")
        # Écrit ainsi, NaN est refusé aussi.
        if not (20 <= b.f <= 20000 and -12 <= b.g <= 12 and 0.1 <= b.q <= 30):
            raise ValueError(f"Bande hors limites : {b}")
    if effets.style not in VOIX:
        raise ValueError(f"Style de voix inconnu : {effets.style}")
    for v in (effets.basses, effets.voix, effets.largeur):
        if not 0 <= v <= 1:
            raise ValueError(f"Intensité d'effet hors limites : {effets}")
    tous = [
        *bandes,
        Bande("lowshelf", 90, 9 * effets.basses),
        *(b._replace(g=b.g * effets.voix) for b in VOIX[effets.style]),
    ]
    return [b for b in tous if b.g and (fe is None or b.f < 0.49 * fe)]


def _q(bande):
    return bande.q if bande.type == "peaking" else Q_PLATEAU


def _nombre(v, decimales):
    """Nombre avec un point et sans zéros inutiles.

    Jamais trois décimales pour une fréquence : Equalizer APO lirait « 32.125 »
    comme 32 125 Hz.
    """
    texte = f"{v:.{decimales}f}".rstrip("0").rstrip(".")
    return "0" if texte == "-0" else texte
