"""Clé et signature des mises à jour. À lancer par le propriétaire d'Onde seulement : la clé privée ne va ni dans git ni sur GitHub.

  python outils/signer.py creer D:\\cle-onde.json
  python outils/signer.py signer D:\\cle-onde.json dist\\Onde-Setup-1.0.exe https://…/Onde-Setup-1.0.exe nouveautes.txt

« creer » demande un mot de passe et affiche la clé publique, à mettre dans onde/identite.json.
« signer » écrit onde-maj.json à côté de l'installeur : les deux fichiers se publient ensemble.
"""
import base64
import getpass
import json
import re
import sys
from pathlib import Path

R = Path(__file__).parents[1]
sys.path.insert(0, str(R))
from nacl import pwhash, secret, utils  # noqa: E402
from nacl.exceptions import CryptoError  # noqa: E402
from nacl.signing import SigningKey  # noqa: E402

from onde import maj, telechargement  # noqa: E402

b64, brut = lambda b: base64.b64encode(b).decode(), base64.b64decode
MOINS = 12  # caractères du mot de passe


def _dans_un_depot(fichier):
    return any((d / ".git").exists() for d in Path(fichier).resolve().parents)


def _coffre(passe, sel):
    # Argon2id : chaque essai de mot de passe coûte environ une seconde et 256 Mo.
    return secret.SecretBox(pwhash.argon2id.kdf(secret.SecretBox.KEY_SIZE, passe.encode(), sel, pwhash.argon2id.OPSLIMIT_MODERATE, pwhash.argon2id.MEMLIMIT_MODERATE))


def creer(fichier, passe):
    """Rend la clé publique."""
    if _dans_un_depot(fichier):
        raise ValueError("Ce dossier est dans un dépôt git : la clé privée doit rester ailleurs, sur une clé USB par exemple.")
    if len(passe) < MOINS:
        raise ValueError(f"Mot de passe trop court : {MOINS} caractères au moins.")
    cle, sel = SigningKey.generate(), utils.random(pwhash.argon2id.SALTBYTES)
    publique = b64(bytes(cle.verify_key))
    with open(fichier, "x", encoding="utf-8") as f:  # « x » : jamais par-dessus une clé existante
        json.dump({"publique": publique, "sel": b64(sel), "privee": b64(_coffre(passe, sel).encrypt(bytes(cle)))}, f, indent=1)
    return publique


def signer(fichier_cle, passe, installeur, adresse, nouveautes=""):
    d, installeur = json.loads(Path(fichier_cle).read_text("utf-8")), Path(installeur)
    version = re.fullmatch(r"Onde-Setup-([\d.]+)\.exe", installeur.name)
    if not version:
        raise ValueError("L'installeur doit s'appeler Onde-Setup-VERSION.exe (jamais celui d'essai).")
    try:
        cle = SigningKey(_coffre(passe, brut(d["sel"])).decrypt(brut(d["privee"])))
    except CryptoError:
        raise ValueError("Mauvais mot de passe.") from None
    texte = json.dumps({"version": version[1], "adresse": adresse, "taille": installeur.stat().st_size,
                        "sha256": telechargement.empreinte(installeur), "nouveautes": nouveautes}, ensure_ascii=False)
    contenu = json.dumps({"manifeste": texte, "signature": b64(cle.sign(maj.ENTETE + texte.encode("utf-8")).signature)}, ensure_ascii=False)
    maj.lire(contenu, d["publique"], "0.0")  # relu comme le fera Onde, avant de publier quoi que ce soit
    sortie = installeur.with_name("onde-maj.json")
    sortie.write_text(contenu, "utf-8")
    return sortie


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["creer"] and len(sys.argv) == 3:
            p = getpass.getpass("Mot de passe de la clé : ")
            if p != getpass.getpass("Encore une fois : "):
                sys.exit("Les deux mots de passe sont différents.")
            print("Clé publique :", creer(sys.argv[2], p), "\nFais deux copies du fichier. Perdu, il faudra réinstaller Onde à la main partout.")
        elif sys.argv[1:2] == ["signer"] and len(sys.argv) in (5, 6):
            texte = Path(sys.argv[5]).read_text("utf-8") if len(sys.argv) == 6 else ""
            print(signer(sys.argv[2], getpass.getpass("Mot de passe de la clé : "), sys.argv[3], sys.argv[4], texte))
        else:
            sys.exit(__doc__)
    except (ValueError, OSError, maj.Refuse) as e:
        sys.exit(str(e))
