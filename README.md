# Onde

**[Télécharger Onde 0.46.3 (bêta)](https://github.com/guildarks/Onde/releases/tag/v0.46.3-beta)**

Égaliseur et mixage audio pour Windows, gratuit et en français, par GUILDARKS. C'est une **version bêta**, très peu essayée ailleurs que sur le PC de son auteur.

[English summary below](#english)

## Ce que fait Onde

- **Accueil** : dis ce que tu fais (Jeu, Musique, Film ou Appel), puis règle Graves, Voix et Aigus. Une balance met le jeu ou le chat en avant.
- **Égaliseur à 10 bandes** pour le casque, et un autre pour le micro, avec profils, effets et spectre en direct.
- **Macros** : une touche lance une ou deux actions d'Onde, même pendant un jeu. **Une touche prise par une macro ne marche plus dans le jeu**, ni dans les autres applications.
- **Partager** : un code court donne ton réglage à un ami. Il contient seulement les 10 bandes et les effets, rien sur toi.
- **Couper mon micro** : un bouton, ou un raccourci clavier au choix, le coupe dans Windows pour toutes les applications.
- **Volume et muet par application**, regroupés en trois canaux : Jeu, Chat et Média.
- **Profils automatiques** : un profil s'active quand une application s'ouvre, puis l'ancien revient.
- **Corriger mon casque** : corrections tirées de mesures, pour 508 modèles.
- **Calibrer ma voix** : correction douce du micro, à partir d'une lecture de 15 secondes.
- **Tester ma voix** : tu t'entends comme les autres t'entendent, sans l'égaliseur de ton casque.
- **Batterie** de certains casques sans fil, avec alerte.

![Page Accueil](captures/accueil.png)

![Page Égaliseur](captures/egaliseur.png)

![Page Micro](captures/micro.png)

![Page Macros](captures/macros.png)

## Le rôle d'Equalizer APO

Onde ne traite pas le son lui-même. C'est [Equalizer APO](https://sourceforge.net/projects/equalizerapo/), un programme libre et séparé de Jonas Thedering, qui le fait dans Windows. Onde écrit ses réglages et te guide pour l'installer.

- Equalizer APO n'est pas livré avec Onde. Onde propose de le télécharger chez son auteur et contrôle son empreinte.
- Onde écrit dans ses propres fichiers. Il ajoute une ligne à `config.txt`, après l'avoir sauvegardé.
- Quitter Onde remet un son neutre, sauf si tu choisis de garder l'égaliseur.
- « Rendre le son », dans le menu Démarrer, remet le son d'avant, même si Onde ne s'ouvre plus.

## Installer

Il faut Windows 11 ou 10 en 64 bits, et Internet.

1. Ferme tes jeux, branche et allume ton casque. Coupe l'égaliseur de Synapse, Sonar ou Voicemeeter si tu en as un.
2. Lance `Onde-Setup-X.exe` et suis les étapes. Un redémarrage peut être demandé.
3. Réponds « Non » si tu n'entends rien : Onde propose une autre solution.

L'installeur n'a pas de signature payante : Windows peut afficher « Éditeur inconnu ». Compare son empreinte avec celle du fichier `SHA256.txt` ou du Lis-moi : `Get-FileHash Onde-Setup-X.exe`.

Pour désinstaller : Paramètres de Windows, Applications, Onde.

## Macros

- Elles sont éteintes au départ : Onde ne prend aucune touche. F7 à F10 sont proposées en exemples.
- Allumées, elles marchent tant qu'Onde est ouvert, même réduit près de l'horloge. Choisis des touches que ton jeu n'utilise pas.
- Éteindre les macros, en retirer une ou quitter Onde rend les touches.
- Touches possibles : F1 à F11, F13 à F24, pavé numérique, touches comme Inser ou Pause, ou une touche avec Ctrl ou Alt.
- Onde n'est prévenu que des touches choisies. Il ne lit pas les autres et n'appuie sur aucune touche à ta place.

## Limites connues

- Windows 10 n'a jamais été essayé.
- L'interface existe seulement en français.
- L'égaliseur est le même pour toutes les applications : Windows les mélange avant Equalizer APO.
- Le son en ASIO ou en WASAPI exclusif contourne Equalizer APO, donc Onde.
- Discord peut prendre la voix avant Onde. Un guide, dans la page Micro, montre les réglages à changer.
- Un jeu en plein écran exclusif peut cacher le message d'une macro. La macro marche quand même.
- « Couper mon micro » agit dans Windows : Discord n'affiche pas son icône de micro coupé.
- Sur le Razer BlackShark V2 Pro 2023, le son peut saccader un moment la première fois que le micro est coupé ou remis avec le bouton du casque. Aucune coupure n'a été mesurée dans Windows : la cause semble être le casque ou sa liaison sans fil, sans certitude.
- Si le PC s'éteint d'un coup ou si Onde est arrêté de force, l'égaliseur reste actif jusqu'au prochain lancement.
- La batterie n'a été vérifiée que sur le Razer BlackShark V2 Pro 2023. En Bluetooth, et avec HeadsetControl, la lecture n'a jamais été essayée en vrai.
- Il n'y a pas encore de mise à jour automatique.

## Vie privée

Aucun son n'est envoyé ni enregistré sur le disque. Onde garde seulement tes réglages sur ton PC. Le micro n'est ouvert que sur la page Micro. Onde ne va sur Internet que pour télécharger, après un clic, Equalizer APO ou HeadsetControl.

## Un problème, une question

Ouvre une demande sur la page [Issues](../../issues), avec ce que tu faisais, le nom de ton casque et le texte de la page Aide, bouton « Copier le diagnostic ». Il ne contient ni nom, ni application, ni chemin. Cette page est visible par tous ceux qui ont accès au dépôt : n'y mets rien de personnel.

## Fabriquer

Il faut Windows 64 bits, Python 3.15.3 et Inno Setup 7.1.1, installé en mode portable dans `.outils\inno`.

```
python -m venv .venv
.venv\Scripts\python -m pip install setuptools==84.2.1
.venv\Scripts\python -m pip install --require-hashes --no-build-isolation -r requirements.txt
.venv\Scripts\python -m unittest discover -s tests -t .
.venv\Scripts\python outils/fabriquer.py
```

Le résultat est dans `dist`. La même recette, pour GitHub Actions, est dans `.github/workflows/fabriquer.yml`.

## Licences

- **Onde** : GPL v3 ou plus récente (`LICENSE`).
- **Corrections de casques** : CC BY-SA 4.0, d'après oratory1990 et RTINGS, par OPRA (`onde/corrections/LICENCE.txt`).
- **Polices Red Hat** : OFL (`onde/web/polices/OFL.txt`).
- **WebView2**, de Microsoft, et **proxy_tools** : BSD (dossier `licences`).
- **Autres composants livrés** : leurs textes sont réunis dans l'installeur et lisibles dans Onde, page Aide, « Voir les licences ».
- **Non livrés, téléchargés après ton accord** : Equalizer APO (GPL v2 ou plus récente) et HeadsetControl (GPL v3).

Les marques citées appartiennent à leurs propriétaires. Onde n'est lié à aucun d'eux.

## English

Onde is a free audio equalizer and mixer for Windows, by GUILDARKS. It is a **beta**, barely tested outside its author's PC, and its interface is **in French only**.

- **Features:** separate 10-band equalizers for headphones and microphone, per-app volume, a home page with one-click presets (game, music, movie, call), macros, setting sharing by code, a "mute my microphone" button with an optional keyboard shortcut (for all apps, in Windows), automatic profiles, measurement-based correction for 508 headphone models, voice calibration, and battery level for some wireless headsets.
- **Equalizer APO:** all sound processing is done by [Equalizer APO](https://sourceforge.net/projects/equalizerapo/), a separate free program by Jonas Thedering. It is not bundled: Onde offers to download it from its author and checks its hash.
- **Macros:** off by default. While they are on, a key used by a macro no longer works in your game or in other apps. Onde is only notified of the keys you choose, and never presses a key for you.
- **Install:** on 64-bit Windows 11 (Windows 10 is untested), run `Onde-Setup-X.exe` and follow the steps. A restart may be requested. The installer is not code-signed, so Windows may show "Unknown publisher".
- **Known limits:** one equalizer for all apps; ASIO and exclusive WASAPI audio bypass it; Discord may need a few settings changed, and does not show its own mute icon when Onde mutes the microphone; on the Razer BlackShark V2 Pro 2023, audio may stutter briefly the first time the headset's own mute button is used (no dropout was measured in Windows, so the headset or its wireless link is suspected, not proven); no automatic updates yet.
- **Privacy:** no audio is sent or saved to disk. Onde only keeps your settings on your PC. The microphone is opened only on the Micro page.
- **Help:** please use the [Issues](../../issues) page.
- **License:** GPL v3 or later. Headphone corrections are CC BY-SA 4.0 (oratory1990 and RTINGS, via OPRA). See the list above for the other components.
