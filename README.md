# Onde

Égaliseur et mixage audio pour Windows, en français. « Onde » est un nom provisoire, et cette version est une bêta.

- Égaliseur à 10 bandes pour le casque et pour le micro, avec profils, effets et spectre en direct.
- Volume et muet par application.
- Profils qui changent seuls quand une application s'ouvre.
- « Corriger mon casque » : corrections mesurées pour 508 modèles.
- « Calibrer ma voix » : correction douce du micro, à partir d'une lecture de 15 secondes.

Le son est traité par [Equalizer APO](https://sourceforge.net/projects/equalizerapo/), un programme séparé. Onde propose de le télécharger chez son auteur et contrôle son empreinte.

## Vie privée

Aucun son n'est enregistré sur le disque ni envoyé. Le micro n'est ouvert que sur la page Micro. Onde ne va sur Internet que pour télécharger, après un clic, Equalizer APO ou HeadsetControl.

## Fabriquer

Il faut Windows 64 bits, Python 3.15.3 et Inno Setup 7.1.1, installé en mode portable dans `.outils\inno`.

```
python -m venv .venv
.venv\Scripts\python -m pip install setuptools==84.2.1
.venv\Scripts\python -m pip install --require-hashes --no-build-isolation -r requirements.txt
.venv\Scripts\python -m unittest discover -s tests -t .
.venv\Scripts\python outils/fabriquer.py
```

Le résultat est dans `dist` : le dossier d'Onde, son installeur, et un fichier texte avec l'empreinte SHA-256 de l'installeur. La même recette, pour GitHub Actions, est dans `.github/workflows/fabriquer.yml`.

L'installeur n'est pas signé par un certificat payant : Windows peut afficher « éditeur inconnu ».

## Licences

- Onde : GPL v3 ou plus récente (`LICENSE`).
- Corrections de casques : CC BY-SA 4.0, d'après oratory1990 et RTINGS, par OPRA (`onde/corrections/LICENCE.txt`).
- Polices Red Hat : OFL (`onde/web/polices/OFL.txt`).
