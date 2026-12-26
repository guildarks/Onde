import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from onde import scanner
from onde.api import Api
from onde.scanner import Scanner, trier


class ScannerTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)

    def poser(self, *chemins):
        for c in chemins:
            (self.d / c).parent.mkdir(parents=True, exist_ok=True)
            (self.d / c).write_bytes(b"")

    def finir(self, s):
        for _ in range(500):
            if not s.etat()["en_cours"]:
                return s.etat()
            time.sleep(.01)
        self.fail("Le scan ne finit pas")

    def test_dossier_choisi(self):
        self.poser("A/Game/EldenRing.exe", "B/x/y/z/Fallout4.exe", "B/copie/fallout4.exe", "WoW/Wow.exe", "Inconnu/jeu.exe")
        s = Scanner(); s.lancer(str(self.d)); e = self.finir(s)
        self.assertEqual((e["fin"], sorted(j["nom"] for j in e["jeux"])), ("fini", ["Elden Ring", "Fallout 4"]))  # ni stéréo, ni inconnu, ni doublon
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), ["A", "B", "Inconnu", "WoW"])

    def test_dossier_qui_ne_s_ouvre_pas(self):
        s = Scanner(); s.lancer(str(self.d / "absent")); self.assertEqual(self.finir(s)["fin"], "illisible")

    def test_sous_dossier_refuse(self):
        self.poser("A/eldenring.exe", "secret/x.txt"); vrai = os.scandir
        def scandir(d):
            if str(d).endswith("secret"): raise PermissionError(5, "refusé", d)
            return vrai(d)
        with mock.patch.object(scanner.os, "scandir", scandir):
            s = Scanner(); s.lancer(str(self.d)); e = self.finir(s)
        self.assertEqual((e["fin"], e["refuses"], len(e["jeux"])), ("fini", 1, 1))

    def test_jonction_en_boucle(self):
        self.poser("A/eldenring.exe")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.d / "A/boucle"), str(self.d)], check=True, capture_output=True)
        self.addCleanup(os.rmdir, self.d / "A/boucle")
        s = Scanner(); s.lancer(str(self.d)); self.assertEqual(self.finir(s)["vus"], 2)

    def test_arreter_repond_meme_si_windows_bloque(self):
        bloque, entre = threading.Event(), threading.Event(); self.addCleanup(bloque.set)
        def scandir(d): entre.set(); bloque.wait(10); raise OSError
        with mock.patch.object(scanner.os, "scandir", scandir):
            s = Scanner(); s.lancer(str(self.d)); entre.wait(5); t = time.monotonic(); s.arreter()
            self.assertLess(time.monotonic() - t, 1); self.assertEqual((s.etat()["en_cours"], s.etat()["fin"]), (False, "arrete"))
            bloque.set(); time.sleep(.1); self.assertEqual((s.etat()["fin"], s.etat()["vus"]), ("arrete", 0))  # le scan abandonné n'écrit plus rien

    def test_lanceurs(self):
        self.poser("steam/A/eldenring.exe", "epic/B/witcher3.exe")
        s = Scanner(lambda: [str(self.d / "steam"), str(self.d / "disparu"), str(self.d / "epic")]); s.lancer(); e = self.finir(s)
        self.assertEqual((e["fin"], len(e["jeux"])), ("fini", 2)); self.assertEqual(e["refuses"], 0)
        def rate(): raise RuntimeError
        s = Scanner(rate); s.lancer(); self.assertEqual(self.finir(s)["fin"], "echec")

    def test_trier(self):
        self.assertEqual(trier(["D:/Jeux/A/", r"d:\jeux\a\b", '"E:\\X"', "", None, "C:\\", os.environ["ProgramFiles"] + "\\", r"\\serveur\jeux", "relatif", os.environ["SystemRoot"] + r"\System32", r"D:\Jeux\AB"]),
                         [r"D:\Jeux\A", r"D:\Jeux\AB", r"E:\X"])

    def test_api(self):
        self.poser("A/eldenring.exe")
        surround = mock.Mock(); surround.etat.return_value = {"jeux": []}
        api = Api(self.d / "reglages.json", surround=surround, demander_dossier=lambda: None)
        self.assertEqual(api.scanner("dossier")["fin"], "")  # annulé : rien ne démarre
        api._demander_dossier = lambda: str(self.d)
        api.scanner("dossier"); self.assertEqual(len(self.finir(api._scanner)["jeux"]), 1)
        api.scanner("ajouter", ["eldenring.exe", "autre.exe"]); surround.ajouter.assert_called_once_with("eldenring.exe", "Elden Ring")
        self.assertIn("erreur", api.scanner("inconnu"))
        self.assertEqual([p.name for p in self.d.iterdir()], ["A"])  # rien d'écrit
