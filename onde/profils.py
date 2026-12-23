"""Profils fournis : ceux du casque, repris de la maquette, et ceux du micro."""
from .config_apo import Bande

FREQUENCES = (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)

FOURNIS = {
    "Plat": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "FPS, pas et tirs": (-4, -3, -2, -1, 0, 1.5, 4, 5.5, 3, 1),
    "MMO et raid": (2, 2.5, 1, -1, -0.5, 1, 2.5, 3, 1.5, 1),
    "Musique": (4, 3, 1.5, 0, -1, -0.5, 1, 2, 3, 3.5),
    "Basses": (7, 6, 3, -1.5, -1, 0, 1, 2, 2.5, 2),
    "Voix claire": (-7, -5, -2, -1, 0.5, 2, 4, 3.5, 1, 0),
    "Cinéma": (5, 4, 1.5, 0, -1, 1, 2, 1.5, 2, 2.5),
    "Nuit": (-6, -4, -2, 0, 1, 2, 2, 1, -1, -3),
}
MICRO = {
    "Plat": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "Naturelle": (-6, -4, -1, -1, 0, 0, 1, 1.5, 1, 0),
    "Radio": (-12, -4, 5, 1, -4, -2, 2, 5, 4, 3),
    "Discord claire": (-12, -8, -3, -2, 0, 1, 3, 4, 2, 0),
    "Grave": (-8, 1, 5, 0, -2, -1, 0, 1, -1, -2),
    "Douce": (-6, -3, 2, 2, 0, -1, -2, -4, -5, -3),
    "Moins nasillarde": (-6, -3, 1, 2, -3, -8, -3, 1, 2, 0),
    "Moins de sifflement": (-4, -2, 0, 1, 0, 0, 0, -4, -10, -7),
    "Micro étouffé": (-12, -9, -6, -5, -2, 1, 2.5, 1.5, 2.5, 1),
}


def bandes_du_profil(nom):
    types = ["lowshelf"] + ["peaking"] * 8 + ["highshelf"]
    return [Bande(t, f, g) for t, f, g in zip(types, FREQUENCES, FOURNIS[nom])]
