import json
import tempfile
import unittest
import unittest.mock
import uuid
import winreg
from pathlib import Path

from onde import desinstallation as d
from onde import fenetre
from onde import installation_apo as apo

CONFIG = "# à moi\r\nPreamp: -6 dB\r\nInclude: example.txt\r\nGraphicEQ: 25 0; 40 0\r\nFilter: ON PK Fc 100 Hz Gain 3 dB Q 1".encode("cp1252")


class Desinstaller(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name) / f"essai-{uuid.uuid4()}"
        self.l = d.Lieux(self.t)
        self.config = self.t / "config"
        for x in (self.config, self.l.reglages / "maj", self.l.headsetcontrol, self.l.menu):
            x.mkdir(parents=True)
        (self.config / "config.txt").write_bytes(CONFIG)
        (self.l.reglages / "reglages.json").write_text("{}")
        (self.l.headsetcontrol / "h.exe").touch()
        for f in ("cmd", "lnk"):
            (self.l.menu / f"Rendre le son.{f}").touch()
        self.racine = self.l.run[0].rsplit("\\", 1)[0]
        for cle, nom in (self.l.run, self.l.approuve, self.l.reprise):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cle) as c:
                winreg.SetValueEx(c, nom, 0, winreg.REG_SZ, "x")
                winreg.SetValueEx(c, "Autre", 0, winreg.REG_SZ, "à garder")
        self.addCleanup(self.effacer)
        self.questions, self.ouverts, self.soucis = [], [], []

    def effacer(self):
        for cle in (self.l.run[0], self.l.approuve[0], self.l.reprise[0], self.racine):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, cle)

    def valeurs(self, cle):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle) as c:
            return [winreg.EnumValue(c, i)[0] for i in range(winreg.QueryInfoKey(c)[1])]

    def lancer(self, retirer=False, reponse=d.ARRETER, **options):
        def demander(texte, oui):
            self.questions.append((texte.split("?")[0], oui))
            return retirer

        def signaler(etape, erreur):
            self.soucis.append(etape)
            return reponse
        self.l.noms = (f"F{uuid.uuid4()}", f"I{uuid.uuid4()}")  # chaque désinstallation est un processus à part
        return d.desinstaller(self.l, demander=demander, signaler=signaler, ouvrir=self.ouverts.append, **options)

    def brancher(self):
        apo.mettre_en_pause(self.config)
        apo.commenter_usine(self.config)
        for f in (apo.FICHIER_ONDE, apo.FICHIER_MICRO):
            apo.ecrire_onde(self.config, "Preamp: -3 dB\n", f)
            apo.ajouter_include(self.config, f)
        self.assertNotEqual((self.config / "config.txt").read_bytes(), CONFIG)

    def test_config_rendue_reglages_gardes(self):
        self.brancher()
        self.assertEqual(self.lancer(), 0)
        self.assertEqual((self.config / "config.txt").read_bytes().rstrip(b"\r\n"), CONFIG)
        self.assertFalse((self.config / "onde.txt").exists() or (self.config / "onde-micro.txt").exists())
        self.assertTrue((self.l.reglages / "reglages.json").exists() and (self.l.menu / "Rendre le son.lnk").exists())
        self.assertFalse(self.l.headsetcontrol.exists() or (self.l.reglages / "maj").exists())
        self.assertEqual([self.valeurs(x[0]) for x in (self.l.run, self.l.approuve, self.l.reprise)], [["Autre"]] * 3)
        self.assertEqual(self.questions, [])  # ni sur les réglages (choix déjà fait), ni sur Equalizer APO : Onde ne l'a pas installé

    def test_effacer_les_reglages(self):
        self.assertEqual((self.lancer(effacer=True), self.questions), (0, []))
        self.assertFalse(self.l.reglages.exists() or self.l.menu.exists())  # le dossier du menu, vide, part aussi
        self.assertTrue((self.config / "config.txt").exists())

    def test_equalizer_apo_seulement_si_onde_l_a_installe_et_sur_demande(self):
        (self.l.reglages / "assistant.json").write_text(json.dumps({"etape": "fin", "par_onde": True}))
        with unittest.mock.patch.object(apo, "selecteur", lambda: Path("C:/x/DeviceSelector.exe")):
            self.lancer()
            self.assertEqual((self.ouverts, self.questions[-1][1]), ([], False))
            self.lancer(retirer=True)
        self.assertEqual(self.ouverts, [Path("C:/x/Uninstall.exe")])

    def test_silencieux(self):
        self.brancher()
        (self.l.reglages / "assistant.json").write_text(json.dumps({"par_onde": True}))
        self.assertEqual((self.lancer(silencieux=True), self.questions, self.ouverts), (0, [], []))
        self.assertTrue((self.l.reglages / "reglages.json").exists())

    def test_une_etape_echoue(self):
        self.brancher()
        with unittest.mock.patch.object(d, "rendre_config", side_effect=PermissionError("refusé")):
            self.assertEqual((self.lancer(), self.soucis), (1, ["remettre un son neutre"]))
            self.assertEqual(self.valeurs(self.l.run[0]), ["Onde", "Autre"])  # rien d'autre n'est retiré
            self.assertEqual(self.lancer(silencieux=True), 1)
            self.assertEqual(self.lancer(reponse=d.CONTINUER), 0)
        with unittest.mock.patch.object(d, "rendre_config", side_effect=[PermissionError("refusé"), None]) as f:
            self.assertEqual((self.lancer(reponse=d.REESSAYER), f.call_count), (0, 2))

    def test_reglages_impossibles_a_effacer(self):
        """Un fichier tenu ouvert : c'est dit, rien n'est annoncé comme réussi."""
        with (self.l.reglages / "reglages.json").open():
            self.assertEqual((self.lancer(effacer=True), self.soucis), (1, ["supprimer les réglages"]))
        self.assertEqual(self.lancer(effacer=True, silencieux=True), 0)
        self.assertFalse(self.l.reglages.exists())

    def test_equalizer_apo_absent(self):
        def absent():
            raise apo.ApoIntrouvable("absent")
        self.l.config = absent
        self.assertEqual((self.lancer(), self.soucis), (0, []))


class Fermer(unittest.TestCase):
    def test_ferme(self):
        import subprocess
        import sys
        n = uuid.uuid4()
        code = ("import sys,time;from onde import fenetre as f;fini=[];f.reserver_instance(sys.argv[2]);"
                "f.attendre_ouverture(lambda:fini.append(1),sys.argv[1]);print('pret',flush=True)\nwhile not fini:time.sleep(.02)")
        p = subprocess.Popen([sys.executable, "-c", code, f"F{n}", f"I{n}"], cwd=Path(fenetre.__file__).parents[1], stdout=subprocess.PIPE)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.kill)
        p.stdout.readline()
        self.assertFalse(d.fermer(.3, f"Sourd{n}", f"I{n}"))
        self.assertTrue(d.fermer(15, f"F{n}", f"I{n}"))
        self.assertEqual(p.wait(5), 0)


if __name__ == "__main__":
    unittest.main()
