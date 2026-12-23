"""Ce qu'Equalizer APO applique vraiment à un appareil, d'après une config complète.

Suit FilterEngine.cpp et les fichiers Device, If, Include et Stage de la 1.4.2 (relus le 23/12/2026) : ordre des
fabriques, portée d'un fichier inclus, ligne ignorée. Seule la condition écrite par Onde est comprise.
"""
import re


def lignes_actives(dossier, appareil, etage):
    """[(commande, valeur)] appliquées. etage : « capture », « pre-mix » ou « post-mix »."""
    actives = []

    def lire(nom, stage):
        device, vrais, faux = True, 0, 0
        for ligne in (dossier / nom).read_text("utf-8").splitlines():
            cle, deux_points, valeur = ligne.partition(":")
            cle, valeur = cle.strip(), valeur.strip()
            if not deux_points or cle.startswith("#"):
                continue
            if cle == "Device":
                device = any(all(mot.lower() in appareil.lower() for mot in m.split()) for m in valeur.split(";") if m.strip())
            if not device:
                continue
            if cle == "If":
                m = re.fullmatch(r'stage (!=|==) "([\w-]+)"', valeur)
                if not m:
                    raise ValueError(f"Condition inconnue de ce test : {valeur}")
                if faux or (etage == m[2]) != (m[1] == "=="):
                    faux += 1
                else:
                    vrais += 1
            elif cle == "EndIf":
                faux, vrais = (faux - 1, vrais) if faux else (0, vrais - 1)
            if faux:
                continue
            if cle == "Include":
                lire(valeur, stage)
                device = True
            elif cle == "Stage":
                stage = etage in valeur.lower().split()
            elif stage and cle not in ("Device", "If", "EndIf"):
                actives.append((cle, valeur))
        if vrais or faux:
            raise ValueError(f"If non fermé dans {nom}")
    lire("config.txt", etage != "pre-mix")  # par défaut, pas de pré-mixage si le post-mixage est installé
    return actives
