"""Essaie l'installeur d'essai dans un dossier temporaire : .venv\\Scripts\\python outils/essayer_installeur.py DOSSIER CHAINE

DOSSIER contient les installeurs d'essai a/ (ancienne version), b/ (nouvelle) et casse/ (nouvelle, abîmée).
CHAINE : bascule, coupure, complet ou cable (case VB-CABLE, avec un faux installeur ; b/ suffit). Ni registre de Windows, ni vraie config, ni vrais réglages : contrôlé à la fin.
"""
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import winreg
from pathlib import Path

R = Path(__file__).parents[1]
sys.path.insert(0, str(R))
from onde import desinstallation, elevation, maj  # noqa: E402
from onde import installation_apo as apo  # noqa: E402

SILENCE = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
CONFIG = b"Preamp: -6 dB\r\nInclude: a-moi.txt\r\n"


def cle(racine, chemin):
    """Empreinte d'une clé et de ses sous-clés."""
    h = hashlib.sha256()

    def lire(c):
        try:
            with winreg.OpenKey(racine, c, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                n, v, _ = winreg.QueryInfoKey(k)
                h.update(repr((c, [winreg.EnumValue(k, i) for i in range(v)])).encode())
                sous = [winreg.EnumKey(k, i) for i in range(n)]
        except OSError:
            return
        for s in sous:
            lire(rf"{c}\{s}")
    lire(chemin)
    return h.hexdigest()


def config_reelle():
    try:
        return {f.name: f.read_bytes() for f in apo.dossier_config().glob("*.txt") if not f.name.startswith("onde")}
    except apo.ApoIntrouvable:
        return None


def vrai_pc():
    w = r"Software\Microsoft\Windows\CurrentVersion"
    return ([cle(r, c) for r, c in ((winreg.HKEY_LOCAL_MACHINE, rf"{w}\Uninstall"), (winreg.HKEY_CURRENT_USER, rf"{w}\Uninstall"), (winreg.HKEY_CURRENT_USER, rf"{w}\Run"),
                                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO"), (winreg.HKEY_LOCAL_MACHINE, rf"{w}\MMDevices\Audio"))],
            config_reelle())


def fermer_erreurs(pid):
    """Ferme les boîtes d'erreur des programmes lancés par ce processus, et d'eux seulement."""
    import ctypes

    import psutil
    with contextlib.suppress(psutil.Error):
        nos = {x.pid for x in psutil.Process(pid).children(recursive=True)}
        u, trouvees = ctypes.windll.user32, []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def voir(h, _):
            de, classe = ctypes.c_ulong(), ctypes.create_unicode_buffer(20)
            u.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(de))
            u.GetClassNameW(ctypes.c_void_p(h), classe, 20)
            if de.value in nos and classe.value == "#32770" and u.IsWindowVisible(ctypes.c_void_p(h)):
                trouvees.append(h)
            return True
        u.EnumWindows(voir, None)
        for h in trouvees:
            u.PostMessageW(ctypes.c_void_p(h), 0x10, None, None)  # WM_CLOSE


class Essai:
    def __init__(self, paquets, racine):
        self.p, self.app, self.log = {x: next((Path(paquets) / x).glob("Onde-Setup-*-essai.exe")) for x in ("a", "b", "casse") if list((Path(paquets) / x).glob("Onde-Setup-*-essai.exe"))}, racine / "Onde d'essai é", racine / "journal.txt"
        self.va, self.vb = (self.p[x].name.split("-")[2] if x in self.p else None for x in "ab")
        for d in ("config", "Onde"):
            (self.app / d).mkdir(parents=True)
        (self.app / "config" / "config.txt").write_bytes(CONFIG)
        (self.app / "Onde" / "reglages.json").write_text('{"a": 1}')

    def options(self):
        return [*SILENCE, f"/DIR={self.app}", f"/LOG={self.log}"]

    def installer(self, quoi, *plus):
        p = subprocess.Popen([self.p[quoi], *self.options(), *plus])
        fin = time.monotonic() + 120
        while p.poll() is None and time.monotonic() < fin:
            if quoi == "casse":  # l'exe abîmé montre une erreur, et l'installeur attend qu'on la ferme
                fermer_erreurs(p.pid)
            time.sleep(.1)
        return p.wait(1)

    def etat(self):
        ini = self.app / "installation.ini"
        return ini.read_text("utf-8-sig").split("Version=")[1].split()[0] if ini.exists() else None, sorted(d.name for d in self.app.glob("v*")), (self.app / "Onde-nouveau.exe").exists()

    def bureau(self):
        return [f.name for f in (self.app / "bureau").glob("*")]

    def marche(self, version):
        """Onde.exe se contrôle lui-même, et c'est bien cette version."""
        r = self.app / "rapport.json"
        code = subprocess.run([self.app / "Onde.exe", "--verifier", r], timeout=100).returncode
        d = json.loads(r.read_text("utf-8"))
        return code == 0 and d["ok"] and d["version"] == version

    def desinstaller(self, *plus):
        code = subprocess.run([next(self.app.glob("unins*.exe")), *SILENCE, *plus], timeout=120).returncode
        fin = time.monotonic() + 15  # le désinstalleur finit depuis une copie de lui-même
        while code == 0 and list(self.app.glob("unins*.exe")) and time.monotonic() < fin:
            time.sleep(.1)
        return code


def verifier(nom, vrai):
    print(("  ok    " if vrai else "  ÉCHEC ") + nom, flush=True)
    if not vrai:
        raise SystemExit(1)


def bascule(e):
    verifier("première installation", e.installer("a") == 0 and e.etat() == (e.va, [f"v{e.va}"], False))
    verifier("même version refusée", e.installer("a") != 0 and e.etat() == (e.va, [f"v{e.va}"], False))
    exe = (e.app / "Onde.exe").read_bytes()
    verifier("nouvelle version abîmée : refusée, l'ancienne intacte", e.installer("casse") != 0 and e.etat() == (e.va, [f"v{e.va}"], False) and (e.app / "Onde.exe").read_bytes() == exe)
    verifier("l'ancienne marche toujours", e.marche(e.va))
    with (e.app / "Onde.exe").open("rb"):  # tenu ouvert : Windows refuse de le remplacer
        code = e.installer("b")
    verifier("bascule impossible : l'ancienne intacte", code != 0 and e.etat() == (e.va, [f"v{e.va}"], False) and (e.app / "Onde.exe").read_bytes() == exe)
    verifier("pas de raccourci sur le Bureau sans l'avoir demandé", e.bureau() == [])
    verifier("mise à jour", e.installer("b", "/TASKS=bureau") == 0 and e.etat() == (e.vb, [f"v{e.vb}"], False) and (e.app / "Onde.exe").read_bytes() != exe)
    verifier("raccourci sur le Bureau, demandé", e.bureau() == ["Onde.lnk"])
    verifier("version plus ancienne refusée", e.installer("a") != 0 and e.etat() == (e.vb, [f"v{e.vb}"], False))
    verifier("la nouvelle marche", e.marche(e.vb))


def coupure(e):
    verifier("première installation", e.installer("a") == 0)
    import psutil
    p = subprocess.Popen([e.p["b"], *e.options()])
    fin = time.monotonic() + 60
    while not (e.app / f"v{e.vb}").exists() and time.monotonic() < fin:
        time.sleep(.005)
    time.sleep(.3)
    enfants = [*psutil.Process(p.pid).children(recursive=True), psutil.Process(p.pid)]
    for x in enfants:  # seulement l'installeur lancé juste au-dessus
        x.kill()
    psutil.wait_procs(enfants, 10)
    version, dossiers, _ = e.etat()
    verifier(f"coupé en pleine copie ({len(list((e.app / f'v{e.vb}').rglob('*')))} fichiers copiés)", version == e.va and f"v{e.va}" in dossiers and f"v{e.vb}" in dossiers)
    verifier("l'ancienne marche toujours", e.marche(e.va))
    verifier("nouvel essai réussi", e.installer("b") == 0 and e.etat() == (e.vb, [f"v{e.vb}"], False))
    verifier("la nouvelle marche", e.marche(e.vb))


def complet(e):
    """Onde ouvert, mise à jour signée par un faux GitHub, puis désinstallation."""
    import http.server

    from nacl import pwhash

    from outils import signer
    verifier("première installation", e.installer("a") == 0)
    config = e.app / "config"
    apo.mettre_en_pause(config)
    apo.ecrire_onde(config, "Preamp: -3 dB\n")
    apo.ajouter_include(config)
    noms = desinstallation.Lieux(e.app).noms
    code = ("import sys,time;from onde import fenetre as f;fini=[];f.reserver_instance(sys.argv[2]);f.attendre_ouverture(lambda:fini.append(1),sys.argv[1]);"
            "print('pret',flush=True)\nwhile not fini:time.sleep(.02)")
    ouvert = subprocess.Popen([sys.executable, "-c", code, *noms], cwd=R, stdout=subprocess.PIPE)
    ouvert.stdout.readline()

    pwhash.argon2id.OPSLIMIT_MODERATE, pwhash.argon2id.MEMLIMIT_MODERATE = 1, 8192  # clé jetable
    site = e.app.parent / "site"
    site.mkdir()
    setup = site / f"Onde-Setup-{e.vb}.exe"
    setup.write_bytes(e.p["b"].read_bytes())
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *a: Muet(*a, directory=str(site)))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    publique = signer.creer(e.app.parent / "cle.json", "mot de passe d'essai")
    maj_lire, maj.lire = maj.lire, lambda b, c, v="0.0", https=True: maj_lire(b, c, v, False)
    signer.signer(e.app.parent / "cle.json", "mot de passe d'essai", setup, f"http://127.0.0.1:{s.server_port}/{setup.name}", "Essai")
    maj.lire = maj_lire
    m = maj.MisesAJour(e.app / "Onde" / "maj.json", en_jeu=lambda: False, adresse=f"http://127.0.0.1:{s.server_port}/onde-maj.json", cle=publique, installe=True, https=False,
                       installer=lambda f: elevation.lancer(f, [*e.options(), "/TASKS=bureau"], 120, "open"))
    m._d["recu"] = None
    vraie = maj.__version__
    maj.lire.__defaults__ = (e.va, True)  # cet essai joue l'ancien Onde
    m.tour()
    verifier("nouvelle version annoncée", (m.etat()["trouvee"] or {}).get("version") == e.vb)
    m.installer()
    fin = time.monotonic() + 120
    while m.etat()["occupe"] and time.monotonic() < fin:
        time.sleep(.1)
    maj.lire.__defaults__ = (vraie, True)
    verifier("mise à jour signée installée", m.etat()["message"] is None and e.etat() == (e.vb, [f"v{e.vb}"], False))
    verifier("l'Onde ouvert a été fermé proprement", ouvert.wait(5) == 0)
    verifier("réglages gardés et copiés", (e.app / "Onde" / "reglages.json").read_text() == '{"a": 1}' == (e.app / "Onde" / "avant-maj" / "reglages.json").read_text())

    verifier("raccourci sur le Bureau", e.bureau() == ["Onde.lnk"])
    (config / "config.txt").chmod(0o444)
    verifier("config bloquée : la désinstallation s'arrête, rien n'est retiré", e.desinstaller() != 0 and (e.app / "Onde.exe").exists() and (e.app / "Onde" / "maj").exists())
    (config / "config.txt").chmod(0o666)
    verifier("désinstallation", e.desinstaller() == 0)
    verifier("config d'avant, à l'octet près", (config / "config.txt").read_bytes() == CONFIG and not (config / "onde.txt").exists())
    verifier("réglages gardés, programme retiré", (e.app / "Onde" / "reglages.json").exists() and not list(e.app.glob("v*")) and not list(e.app.glob("*.exe")) and not (e.app / "menu").exists() and not (e.app / "bureau").exists())
    verifier("réinstallée, réglages retrouvés", e.installer("b") == 0 and (e.app / "Onde" / "reglages.json").exists())
    verifier("« Tout supprimer » : plus de réglages", e.desinstaller("/REGLAGES=supprimer") == 0 and not (e.app / "Onde").exists() and not list(e.app.glob("*.exe")))


def cable(e):
    """La case de VB-CABLE. Le faux installeur note son passage, puis rend le code qu'Onde rendrait."""
    from concurrent.futures import ThreadPoolExecutor
    cas = {"case décochée": ([], 10, 0, 0), "case cochée, installé : redémarrage proposé": (["/TASKS=vbcable"], 10, 1, 77), "case cochée, déjà installé": (["/TASKS=vbcable", "/CABLE=1"], 10, 0, 0),
           "case cochée, ancien câble pas fini de retirer": (["/TASKS=vbcable", "/CABLE=moitie"], 10, 0, 0), "case cochée, redémarrage à faire avant": (["/TASKS=vbcable"], 4, 1, 0),
           "case cochée, accord refusé": (["/TASKS=vbcable"], 2, 1, 0), "case cochée, installeur en échec": (["/TASKS=vbcable"], 3, 1, 0), "case cochée, programme introuvable": (["/TASKS=vbcable"], None, 0, 0)}

    def jouer(i, options, code):
        racine = e.app.parent / f"cas{i}"
        racine.mkdir()
        x, faux = Essai(sys.argv[1], racine), racine / "faux.cmd"
        if code is not None:
            faux.write_text(f'@echo passe>>"%~dp0passages.txt"\r\n@exit {code}\r\n', "ascii")
        onde = racine / "onde.cmd"  # à la place d'Onde
        onde.write_text('@echo ouvert>"%~dp0ouvert.txt"\r\n@exit 0\r\n', "ascii")
        fin = x.installer("b", *options, f"/VBCABLE={faux}", "/RESTARTEXITCODE=77", f"/OUVRIR={onde}")
        debut = time.monotonic()
        while time.monotonic() - debut < 3 and not (racine / "ouvert.txt").exists():
            time.sleep(.1)
        verifier(f"{'Onde ne s ouvre pas avant le redémarrage' if fin == 77 else 'Onde s ouvre'} (cas {i})", (racine / "ouvert.txt").exists() == (fin != 77))
        passages = racine / "passages.txt"
        return fin, len(passages.read_text().splitlines()) if passages.exists() else 0, x.etat() == (x.vb, [f"v{x.vb}"], False)
    with ThreadPoolExecutor(3) as p:
        r = {n: p.submit(jouer, i, o, c) for i, (n, (o, c, _, _)) in enumerate(cas.items())}
        for n, (_, _, passages, fin) in cas.items():
            lu = r[n].result()
            verifier(f"{n} {lu}", lu == (fin, passages, True))


if __name__ == "__main__":
    import http.server

    class Muet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    debut = vrai_pc()
    racine = Path(tempfile.mkdtemp(prefix="essai-", dir=sys.argv[1]))
    {"bascule": bascule, "coupure": coupure, "complet": complet, "cable": cable}[sys.argv[2]](Essai(sys.argv[1], racine))
    verifier("registre de Windows et config réelle identiques", vrai_pc() == debut)
