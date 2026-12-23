"""Cherche ce qui ne doit pas être publié, dans les fichiers et dans tout l'historique git : python outils/chercher_prive.py [mot…]

Adresses e-mail, dossiers personnels de Windows, clés, jetons et mots de passe. Mots en plus : donnés à la main, jamais écrits ici.
Autre dossier, par exemple une version fabriquée : --dossier CHEMIN. Code 1 si quelque chose est trouvé.
"""
import argparse
import re
import subprocess
from pathlib import Path

R = Path(__file__).parents[1]
MOTIFS = {
    "e-mail": rb"(?<![\w.+-])[\w.+-]{1,64}@(?:[\w-]{1,63}\.){1,4}(?!dll\b)[a-z]{2,24}\b",
    "dossier personnel": rb"[a-z]:[\\/]+users[\\/]+(?!public\b|camille\b)[\w.-]+",
    "clef": rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|\"privee\"\s*:\s*\"|\bAKIA[0-9A-Z]{16}\b",
    "jeton": rb"\bgh[opusr]_\w{30,}|\bgithub_pat_\w{30,}|\bsk-[\w-]{30,}|\bpypi-[\w-]{50,}",
    "mot de passe": rb"(?:password|passwd|mot_de_passe|secret|token|api_key)\s*[=:]\s*[\"'][^\"'\s]{6,}[\"']",
    "identifiant de Windows": rb"\bS-1-5-21-\d+",
}
PERMIS = re.compile(rb"[\w.+-]+@users\.noreply\.github\.com|noreply@github\.com|noreply@anthropic\.com", re.I)


def chercher(nom, octets, motifs):
    for textes in (octets, octets.replace(b"\0", b"")) if b"\0" in octets else (octets,):  # aussi l'UTF-16 des exécutables
        for genre, m in motifs.items():
            for t in m.finditer(textes):
                if not PERMIS.fullmatch(t[0]):
                    yield nom, genre, t[0][:80].decode("utf-8", "replace")


def historique():
    git = lambda *a, **o: subprocess.run(["git", *a], cwd=R, capture_output=True, check=True, **o).stdout
    yield "commits", git("log", "--all", "--format=%an <%ae> %cn <%ce>%n%B")
    for ligne in git("rev-list", "--all", "--objects").splitlines():
        objet, _, chemin = ligne.partition(b" ")
        if chemin and git("cat-file", "-t", objet.decode()).strip() == b"blob":
            yield "historique : " + chemin.decode("utf-8", "replace"), git("cat-file", "blob", objet.decode())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mots", nargs="*")
    p.add_argument("--dossier", type=Path)
    a = p.parse_args()
    motifs = {k: re.compile(v, re.I) for k, v in MOTIFS.items()}
    motifs |= {f"mot « {m} »": re.compile(re.escape(m.encode()), re.I) for m in a.mots}
    if a.dossier:
        lus = [(f.relative_to(a.dossier).as_posix(), f.read_bytes()) for f in a.dossier.rglob("*") if f.is_file()]
    else:
        noms = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "-co", "--exclude-standard"], cwd=R, capture_output=True, check=True).stdout.decode().splitlines()
        lus = [(n, (R / n).read_bytes()) for n in noms] + list(historique())
    trouves = sorted({t for nom, octets in lus for t in chercher(nom, octets, motifs)})
    for t in trouves:
        print(" | ".join(t))
    print(len(lus), "éléments lus,", len(trouves), "trouvé(s)")
    raise SystemExit(bool(trouves))
