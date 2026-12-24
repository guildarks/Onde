"""Réglage partagé par un code court : ONDE-1-… pour le casque, ONDE-M-1-… pour le micro.

Le code contient les 10 bandes (type, fréquence, gain, largeur) et les effets, puis une somme de contrôle. Ni nom de profil, ni
appareil, ni correction du casque ou de la voix. Lettres et chiffres seulement : une messagerie transformerait « _ » ou « * ».
Changer ce que le code contient : nouvelle VERSION, et garder la lecture des anciennes.
"""
import re
import zlib

VERSION = 1
PAGES = {"casque": "", "micro": "M-"}
_TYPES = ("peaking", "lowshelf", "highshelf")
_VOIX = ("claire", "grave", "sobre")
# Bande jamais touchée en mode Avancé : un seul bit au lieu de sa fréquence, de son type et de sa largeur.
_USINE = [(t, f, 100) for t, f in zip((1, *[0] * 8, 2), (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000))]
_SIGNES = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_ABIME = "Ce code est abîmé ou incomplet. Demande à ton ami de le copier en entier."


def _borne(valeur, bas, haut):
    if type(valeur) not in (int, float) or not bas <= valeur <= haut:  # refuse NaN aussi
        raise ValueError("Ce réglage ne peut pas être partagé.")
    return valeur


def _controle(page, corps):
    return zlib.crc32(f"{page}:{VERSION}:{corps:x}".encode())


def coder(page, reglage):
    n = 1  # premier bit : garde les zéros du début

    def ajouter(valeur, bits):
        nonlocal n
        n = n << bits | valeur
    if len(reglage["b"]) != 10 or len(reglage["fx"]) != 3:
        raise ValueError("Ce réglage ne peut pas être partagé.")
    for b, usine in zip(reglage["b"], _USINE):
        lu = _TYPES.index(b["t"]), round(_borne(b["f"], 20, 20000)), round(_borne(b["q"], 0.3, 8) * 100)
        ajouter(lu != usine, 1)
        if lu != usine:
            for valeur, bits in zip(lu, (2, 15, 10)):
                ajouter(valeur, bits)
        ajouter(round(_borne(b["g"], -12, 12) * 100) + 1200, 12)
    for i, (actif, v) in enumerate(reglage["fx"]):
        sert = page == "casque" or i == 1  # au micro, seule la voix existe
        ajouter(bool(actif and sert), 1)
        ajouter(round(_borne(v, 0, 100)) if sert else 0, 7)
    ajouter(_VOIX.index(reglage["voix"]), 2)
    n = n << 32 | _controle(page, n)
    corps = ""
    while n:
        n, r = divmod(n, 62)
        corps = _SIGNES[r] + corps
    return f"ONDE-{PAGES[page]}{VERSION}-{corps}"


def lire(page, texte):
    """{"b", "fx", "voix"} pour cette page. ValueError, avec un message à afficher, au moindre doute."""
    texte = re.sub(r"\s", "", str(texte)[:1000]).strip("`*\"'«».,").replace("–", "-").replace("—", "-")
    if not texte:
        raise ValueError("Colle d'abord le code reçu.")
    m = re.fullmatch(r"ONDE-(M-)?(\d{1,3})-([0-9A-Za-z]{1,200})", texte)
    if not m:
        raise ValueError(_ABIME if texte.upper().startswith("ONDE") else "Ce n'est pas un code d'Onde. Il commence par « ONDE- ».")
    if int(m[2]) > VERSION:
        raise ValueError("Ce code vient d'une version plus récente d'Onde. Mets Onde à jour pour l'essayer.")
    if (m[1] or "") != PAGES[page]:
        raise ValueError("Ce code est un réglage de micro : essaie-le dans la page Micro." if m[1] else "Ce code est un réglage de casque : essaie-le dans la page Égaliseur.")
    n = 0
    for c in m[3]:
        n = n * 62 + _SIGNES.index(c)
    n, controle = n >> 32, n & 0xFFFFFFFF
    if n < 1 or int(m[2]) != VERSION or controle != _controle(page, n):
        raise ValueError(_ABIME)
    bits, place = bin(n)[3:], 0

    def prendre(combien, haut, bas=0):
        nonlocal place
        morceau, place = bits[place:place + combien], place + combien
        if len(morceau) != combien or not bas <= int(morceau, 2) <= haut:
            raise ValueError(_ABIME)
        return int(morceau, 2)
    bandes = []
    for usine in _USINE:
        t, f, q = (prendre(2, 2), prendre(15, 20000, 20), prendre(10, 800, 30)) if prendre(1, 1) else usine
        bandes.append({"f": f, "g": (prendre(12, 2400) - 1200) / 100, "q": q / 100, "t": _TYPES[t]})
    effets = [[bool(prendre(1, 1)), prendre(7, 100)] for _ in range(3)]
    voix = _VOIX[prendre(2, 2)]
    if place != len(bits):
        raise ValueError(_ABIME)
    return {"b": bandes, "fx": effets, "voix": voix}
