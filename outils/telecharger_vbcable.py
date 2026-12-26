"""Paquet officiel de VB-CABLE, pour l'installeur d'Onde : .venv\\Scripts\\python outils/telecharger_vbcable.py

Jamais dans le dépôt : pris chez VB-Audio à chaque fabrication, gardé dans build/vbcable. Tout s'arrête si la taille, l'empreinte ou la
signature de son auteur n'est pas celle attendue (onde/vbcable.py). Nouvelle version : relire la licence, puis changer nom, taille et empreinte.
"""
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from onde import telechargement, vbcable  # noqa: E402


def signature(fichier):
    """(état, nom du signataire) selon Windows."""
    code = "$s = Get-AuthenticodeSignature -LiteralPath $args[0]; \"$($s.Status)|$($s.SignerCertificate.GetNameInfo('SimpleName', $false))\""
    # Lancé depuis PowerShell 7 (GitHub), Windows PowerShell hériterait de ses modules et ne trouverait plus cette commande.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"& {{{code}}} '{fichier}'"], capture_output=True, text=True, check=True, env=env)
    return tuple(r.stdout.strip().split("|", 1))


def paquet(cible=vbcable.PAQUET):
    if not cible.is_file():
        cible.parent.mkdir(parents=True, exist_ok=True)
        telechargement.telecharger(vbcable.ADRESSE, cible, vbcable.TAILLE, vbcable.EMPREINTE)
    vbcable.controler(cible)
    with tempfile.TemporaryDirectory() as d:
        with zipfile.ZipFile(cible) as z:
            z.extract(vbcable.INSTALLEUR, d)
        lu = signature(Path(d) / vbcable.INSTALLEUR)
    if lu != ("Valid", vbcable.SIGNATAIRE):
        raise SystemExit(f"Signature de VB-CABLE inattendue : {lu}")
    return cible


if __name__ == "__main__":
    print(paquet())
