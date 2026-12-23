"""« Rendre le son », sur un faux registre (HKCU\\Software\\Onde-essais-…) et de faux dossiers. Jamais les vraies clés."""
import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
import winreg
from pathlib import Path

from onde import secours
from onde.fenetre import attendre_ouverture

SORTIE, MICRO = "{11111111-1111-1111-1111-111111111111}", "{22222222-2222-2222-2222-222222222222}"
AUDIO = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio"
E = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}"
PRE, POST = "{EACD2258-FCAC-4FF4-B36D-419E924A6D79}", "{EC1CC9CE-FAED-4822-828A-82A81A6F018F}"
ORIGINE = "{C9453E73-8C5C-4463-9984-AF8BAB2F5447}"
SZ, MULTI, BIN, DWORD = winreg.REG_SZ, winreg.REG_MULTI_SZ, winreg.REG_BINARY, winreg.REG_DWORD


class FauxRegistre(unittest.TestCase):
    """Un casque et un micro : SFX/EFX avec un effet d'origine, micro sans effet d'origine."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name) / "Dossier d'essai é%"
        self.config, self.reglages, self.apo = self.t / "config", self.t / "Onde", self.t / "apo"
        for d in (self.config, self.reglages, self.apo):
            d.mkdir(parents=True)
        self.racine = rf"Software\Onde-essais-{uuid.uuid4()}"
        self.addCleanup(self.effacer, self.racine)
        (self.apo / "EqualizerAPO.dll").touch()
        self.poser(r"SOFTWARE\EqualizerAPO", {"InstallPath": (SZ, str(self.apo)), "ConfigPath": (SZ, str(self.config))})
        for g in (PRE, POST):
            self.poser(rf"SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\{g}", {"FriendlyName": (SZ, "EqualizerAPO")})
            self.poser(rf"SOFTWARE\Classes\CLSID\{g}\InprocServer32", {"": (SZ, str(self.apo / "EqualizerAPO.dll"))})
        self.fx_sortie, self.fx_micro = rf"{AUDIO}\Render\{SORTIE}\FxProperties", rf"{AUDIO}\Capture\{MICRO}\FxProperties"
        for fx, nom in ((self.fx_sortie, "Casque"), (self.fx_micro, "Micro")):
            self.poser(fx.replace("FxProperties", "Properties"), {"{a45c254e-df1c-4efd-8020-67d146a850e0},2": (SZ, nom)})
        self.poser(self.fx_sortie, {f"{E},5": (SZ, PRE), f"{E},6": (SZ, "{13AB}"), f"{E},7": (SZ, POST), "m,5": (MULTI, ["{C18E}"]),
                                    "b,7": (BIN, b"\x0b\0\xff"), "d": (DWORD, 0xFFFFFFFE), "vide": (SZ, "")})
        self.poser(self.fx_micro, {f"{E},5": (SZ, PRE)})
        # Réglages des effets de Windows, rangés dessous.
        self.sous, self.sous_user, self.volatile = (rf"{self.fx_sortie}\{{B134}}{s}" for s in ("", r"\User", r"\Volatile"))
        self.poser(self.sous, {f"{E},0": (SZ, "{DFF2}")})
        self.poser(self.sous_user, {"u,4": (BIN, b"\3\0"), "u,1": (DWORD, 0xFFFFFFFF)})
        self.poser(self.volatile, {})
        self.apo_sortie, self.apo_micro = (rf"SOFTWARE\EqualizerAPO\Child APOs\{g}" for g in (SORTIE, MICRO))
        self.poser(self.apo_sortie, {f"{E},1": (SZ, "!VALUE"), f"{E},2": (SZ, "!VALUE"), f"{E},5": (SZ, ORIGINE),
                                     f"{E},6": (SZ, "{13AB}"), f"{E},7": (SZ, "!VALUE"), "PostMixChild": (SZ, "")})
        self.poser(self.apo_micro, {f"{E},{n}": (SZ, "!KEY") for n in (1, 2, 5, 6, 7)})
        (self.config / "config.txt").write_bytes(b"Include: onde.txt\r\n# \xe9 en ANSI\r\n")
        (self.config / "onde.txt").write_bytes(b"Preamp: -6 dB\r\n")
        (self.reglages / "reglages.json").write_text('{"a": 1}')
        self.sauvegarde = self.t / "Sauvegarde du son"

    def effacer(self, cle):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle) as c:
                sous = [winreg.EnumKey(c, i) for i in range(winreg.QueryInfoKey(c)[0])]
            for s in sous:
                self.effacer(rf"{cle}\{s}")
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, cle)
        except FileNotFoundError:
            pass

    def poser(self, cle, valeurs):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{self.racine}\{cle}") as c:
            for n, (type_, v) in valeurs.items():
                winreg.SetValueEx(c, n, 0, type_, v)

    def retirer(self, cle, nom):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{self.racine}\{cle}", 0, winreg.KEY_SET_VALUE) as c:
            winreg.DeleteValue(c, nom)

    def lire(self, cle):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{self.racine}\{cle}") as c:
                return {n: (t, v) for n, v, t in (winreg.EnumValue(c, i) for i in range(winreg.QueryInfoKey(c)[1]))}
        except FileNotFoundError:
            return None

    def tout(self):
        return ({c: self.lire(c) for c in (self.fx_sortie, self.sous, self.sous_user, self.fx_micro, self.apo_sortie, self.apo_micro)},
                {f.relative_to(self.t).as_posix(): f.read_bytes() for d in (self.config, self.reglages) for f in d.iterdir()})

    def vide_ou_absent(self):
        cles, fichiers = self.tout()
        return {c: v or None for c, v in cles.items()}, fichiers

    def sauver(self):
        return secours.sauver(self.sauvegarde, SORTIE, MICRO, self.reglages, self.racine)

    def rendre(self, *options):
        return secours.lancer(self.sauvegarde / "rendre-le-son.ps1", self.sauvegarde, "-Oui", "-RacineEssai", self.racine,
                              "-Fermer", f"Onde-{uuid.uuid4()}", "-Verrou", f"Onde-{uuid.uuid4()}", "-Attente", "1", *options)

    def tout_changer(self):
        self.poser(self.fx_sortie, {f"{E},5": (SZ, "{AUTRE}"), f"{E},6": (SZ, POST), "ajout": (DWORD, 1), "b,7": (BIN, b"\1"), "m,5": (MULTI, ["a", "b"])})
        self.retirer(self.fx_sortie, f"{E},7")
        self.poser(self.sous_user, {"u,4": (BIN, b"\4"), "ajout": (SZ, "x")})
        self.retirer(self.sous_user, "u,1")
        self.poser(self.fx_micro, {f"{E},1": (SZ, PRE)})
        self.effacer(rf"{self.racine}\{self.apo_micro}")
        self.poser(self.apo_sortie, {"DisableAutomaticAdjustment": (SZ, "true")})
        (self.config / "config.txt").write_bytes(b"autre")
        (self.config / "onde-micro.txt").write_bytes(b"ajoute")
        (self.config / "onde.txt").unlink()
        (self.reglages / "reglages.json").write_text("{}")
        (self.reglages / "volumes.json").write_text("{}")




class RendreLeSon(FauxRegistre):
    def test_sauver_ne_change_rien(self):
        avant = self.tout()
        s = self.sauver()
        self.assertEqual(self.tout(), avant)
        self.assertEqual([a["nom"] for a in s["appareils"]], ["Casque", "Micro"])

    def test_remet_exactement_l_etat_d_avant(self):
        avant = self.tout()
        self.sauver()
        self.tout_changer()
        change = self.tout()
        self.assertNotEqual(change, avant)
        code, texte = self.rendre()
        self.assertEqual((code, self.tout()), (0, avant), texte)
        self.assertIn("tout est revenu comme avant", texte)
        # Ce qui a été remplacé est gardé.
        (copie,) = self.sauvegarde.glob("avant-*")
        self.assertEqual((copie / "config" / "config.txt").read_bytes(), b"autre")
        self.assertEqual((copie / "reglages" / "volumes.json").read_text(), "{}")

    def test_sans_changement(self):
        avant = self.tout()
        self.sauver()
        self.assertEqual((self.rendre()[0], self.tout()), (0, avant))

    def test_cle_absente_avant(self):
        self.effacer(rf"{self.racine}\{self.fx_micro}")
        self.effacer(rf"{self.racine}\{self.apo_micro}")
        avant = self.vide_ou_absent()
        self.sauver()
        self.poser(self.fx_micro, {f"{E},5": (SZ, PRE)})
        self.poser(self.apo_micro, {f"{E},5": (SZ, "!KEY")})
        self.assertEqual((self.rendre()[0], self.vide_ou_absent()), (0, avant))

    def test_aucune_cle_supprimee(self):
        """Demande de l'utilisateur : jamais une clé entière. Une sous-clé apparue depuis est vidée, « Volatile » reste tel quel."""
        self.sauver()
        self.poser(rf"{self.fx_sortie}\{{NEUVE}}\User", {"x": (SZ, "1")})
        self.poser(self.volatile, {"v": (SZ, "2")})
        (self.apo / "EqualizerAPO.dll").unlink()
        self.assertEqual(self.rendre()[0], 0)
        self.assertEqual([self.lire(c) for c in (self.fx_micro, self.apo_sortie, self.apo_micro, rf"{self.fx_sortie}\{{NEUVE}}\User", self.volatile)],
                         [{}, {}, {}, {}, {"v": (SZ, "2")}])
        self.assertNotIn("DeleteSubKey", secours.SCRIPT.read_text("utf-8-sig"))

    def test_sauve_avant_l_installation_d_equalizer_apo(self):
        """PC neuf : la sauvegarde a lieu sans Equalizer APO, le retour après son installation."""
        self.effacer(rf"{self.racine}\SOFTWARE\EqualizerAPO")
        self.poser(self.fx_sortie, {f"{E},5": (SZ, ORIGINE), f"{E},7": (SZ, "{ORIGINE7}")})
        self.effacer(rf"{self.racine}\{self.fx_micro}")
        avant = self.vide_ou_absent()[0]
        self.assertIsNone(self.sauver()["config"])
        self.poser(r"SOFTWARE\EqualizerAPO", {"InstallPath": (SZ, str(self.apo)), "ConfigPath": (SZ, str(self.config))})
        self.poser(self.fx_sortie, {f"{E},5": (SZ, PRE), f"{E},7": (SZ, POST)})
        self.poser(self.apo_sortie, {f"{E},5": (SZ, ORIGINE)})
        self.poser(self.fx_micro, {f"{E},5": (SZ, PRE)})
        code, texte = self.rendre("-SansReglages")
        self.assertEqual((code, self.vide_ou_absent()[0]), (0, avant), texte)

    def test_sans_les_reglages(self):
        self.sauver()
        self.tout_changer()
        self.assertEqual(self.rendre("-SansReglages")[0], 0)
        self.assertEqual((self.reglages / "reglages.json").read_text(), "{}")
        self.assertEqual((self.config / "onde.txt").read_bytes(), b"Preamp: -6 dB\r\n")

    def test_equalizer_apo_disparu(self):
        """Remettre ses identifiants couperait peut-être le son : c'est l'effet d'origine qui revient, et rien d'autre."""
        self.sauver()
        for cas in ("fichier parti", "fichier encore là jusqu'au redémarrage", "dossiers partis"):
            with self.subTest(cas):
                self.poser(self.fx_sortie, {f"{E},5": (SZ, PRE), f"{E},6": (SZ, "{13AB}"), f"{E},7": (SZ, POST)})
                self.poser(self.fx_micro, {f"{E},5": (SZ, PRE)})
                if cas == "fichier parti":
                    (self.apo / "EqualizerAPO.dll").unlink()
                elif cas == "dossiers partis":
                    self.effacer(rf"{self.racine}\SOFTWARE\EqualizerAPO")
                    shutil.rmtree(self.config)
                    shutil.rmtree(self.reglages)
                else:
                    (self.apo / "EqualizerAPO.dll").touch()
                    self.effacer(rf"{self.racine}\SOFTWARE\Classes\CLSID\{POST}")
                if self.config.exists():
                    (self.config / "config.txt").write_bytes(b"neuf")
                    (self.reglages / "reglages.json").write_text("neuf")
                self.verifier_origine()
                if self.config.exists():  # ni l'ancienne config ni les anciens réglages
                    self.assertEqual(((self.config / "config.txt").read_bytes(), (self.reglages / "reglages.json").read_text()), (b"neuf", "neuf"))
        self.assertFalse(self.config.exists() or self.reglages.exists())

    def test_jamais_un_identifiant_d_equalizer_apo_absent(self):
        """Sauvegarde qui le cite sans dire ce qu'il y avait avant, même dans une sous-clé."""
        self.poser(self.sous, {f"{E},9": (MULTI, ["{C18E}", PRE.lower()])})
        for c in (self.apo_sortie, self.apo_micro):
            self.effacer(rf"{self.racine}\{c}")
        self.sauver()
        (self.apo / "EqualizerAPO.dll").unlink()
        code, texte = self.rendre()
        self.assertEqual((code, [x for c in (self.fx_sortie, self.sous, self.fx_micro) for _, v in self.lire(c).values() for x in (PRE, POST) if x in str(v).upper()]), (0, []), texte)
        self.assertEqual((self.lire(self.fx_sortie)[f"{E},6"], self.lire(self.sous)), ((SZ, "{13AB}"), {f"{E},0": (SZ, "{DFF2}")}))

    def verifier_origine(self):
        code, texte = self.rendre()
        self.assertEqual(code, 0, texte)
        fx = self.lire(self.fx_sortie)
        self.assertEqual((fx[f"{E},5"], fx[f"{E},6"], f"{E},7" in fx, fx["m,5"]), ((SZ, ORIGINE), (SZ, "{13AB}"), False, (MULTI, ["{C18E}"])))
        self.assertEqual((self.lire(self.fx_micro), self.lire(self.apo_sortie) or {}), ({}, {}))
        self.assertIn("n'est plus installé", texte)
        self.assertIn("sans égaliseur", texte)

    def test_appareil_recree(self):
        """Pilote réinstallé : l'ancien identifiant n'existe plus. Rien n'est écrit dessus, l'autre appareil est rendu."""
        self.sauver()
        self.tout_changer()
        self.effacer(rf"{self.racine}\{AUDIO}\Render\{SORTIE}")
        code, texte = self.rendre()
        self.assertEqual((code, self.lire(self.fx_sortie), self.lire(self.fx_micro)), (2, None, {f"{E},5": (SZ, PRE)}), texte)
        self.assertIn("n'existe plus", texte)

    def test_sauvegarde_abimee_rien_n_est_ecrit(self):
        self.sauver()
        for fichier in ("sauvegarde.json", "config/config.txt"):
            with self.subTest(fichier):
                f = self.sauvegarde / fichier
                bon = f.read_bytes()
                f.write_bytes(bon + b" ")
                self.tout_changer()
                avant = self.tout()
                code, texte = self.rendre()
                self.assertEqual((code, self.tout()), (1, avant), texte)
                self.assertIn("abîmée", texte)
                f.write_bytes(bon)
                self.assertEqual(self.rendre()[0], 0)

    def test_sauvegarde_jamais_remplacee(self):
        self.sauver()
        bon = (self.sauvegarde / "sauvegarde.json").read_bytes()
        with self.assertRaisesRegex(OSError, "déjà une sauvegarde"):
            self.sauver()
        self.assertEqual((self.sauvegarde / "sauvegarde.json").read_bytes(), bon)

    def test_double_clic(self):
        """Le vrai fichier .cmd, avec un chemin accentué, une apostrophe et un « % »."""
        avant = self.tout()
        self.sauver()
        cmd = secours.ecrire_raccourci(self.t, self.sauvegarde, "-RacineEssai", self.racine, "-Verrou", "Onde-essai-absent")
        self.tout_changer()
        change = self.tout()
        # Guillemets doublés : cmd /c en retire une paire.
        def cliquer(reponse):
            return subprocess.run(f'cmd /c ""{cmd}""', cwd=self.t, input=reponse, capture_output=True, timeout=60)
        r = cliquer(b"n\r\n\r\n")
        self.assertEqual((r.returncode, self.tout()), (3, change), r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace"))
        r = cliquer(b"o\r\n\r\n")
        self.assertEqual((r.returncode, self.tout()), (0, avant), r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace"))

    def test_ferme_onde_d_abord(self):
        self.sauver()
        fermer, verrou, demande = f"Onde-{uuid.uuid4()}", f"Onde-{uuid.uuid4()}", threading.Event()
        import ctypes
        k = ctypes.WinDLL("kernel32")
        k.CreateMutexW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        mutex = k.CreateMutexW(None, False, verrou)

        def onde():  # se ferme en écrivant encore un fichier, comme le vrai
            time.sleep(0.5)
            (self.config / "onde.txt").write_bytes(b"neutre")
            k.CloseHandle(mutex)
            demande.set()
        attendre_ouverture(onde, fermer, demande.is_set)
        code, texte = secours.lancer(self.sauvegarde / "rendre-le-son.ps1", self.sauvegarde, "-Oui", "-RacineEssai", self.racine,
                                     "-Fermer", fermer, "-Verrou", verrou)
        self.assertTrue(demande.is_set(), texte)
        self.assertEqual((code, (self.config / "onde.txt").read_bytes()), (0, b"Preamp: -6 dB\r\n"))

    def test_chemins_hors_des_dossiers_refuses(self):
        self.sauver()
        f = self.sauvegarde / "sauvegarde.json"
        s = json.loads(f.read_text("utf-8"))
        s["config"]["fichiers"][0]["nom"] = r"..\ailleurs.txt"
        f.write_text(json.dumps(s), "utf-8")
        import hashlib
        (self.sauvegarde / "sauvegarde.json.sha256").write_text(hashlib.sha256(f.read_bytes()).hexdigest())
        self.assertEqual(self.rendre()[0], 1)


if __name__ == "__main__":
    unittest.main()
