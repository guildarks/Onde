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
        self.questions, self.ouverts, self.soucis, self.dits = [], [], [], []

    def effacer(self):
        for cle in (self.l.run[0], self.l.approuve[0], self.l.reprise[0], self.racine):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, cle)

    def valeurs(self, cle):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle) as c:
            return [winreg.EnumValue(c, i)[0] for i in range(winreg.QueryInfoKey(c)[1])]

    def lancer(self, reponse=d.ARRETER, **options):
        def demander(texte, oui):
            self.questions.append((texte.split("?")[0], oui))
            return False

        def signaler(etape, erreur):
            self.soucis.append(etape)
            return reponse
        self.l.noms = (f"F{uuid.uuid4()}", f"I{uuid.uuid4()}")  # chaque désinstallation est un processus à part
        return d.desinstaller(self.l, demander=demander, signaler=signaler, prevenir=self.dits.append, **{"enlever_apo": lambda: self.ouverts.append("apo"), "cable": self.FauxCable(self), **options})

    class FauxCable:
        """VB-CABLE et la fenêtre de VB-Audio."""
        installe, resultat = True, "retire"
        def __init__(self, t): self.t = t
        def retirer(self):
            self.t.ouverts.append("cable")
            if isinstance(self.resultat, Exception): raise self.resultat
            return self.resultat

    def brancher(self):
        apo.mettre_en_pause(self.config)
        apo.commenter_usine(self.config)
        for f in (apo.FICHIER_ONDE, apo.FICHIER_MICRO):
            apo.ecrire_onde(self.config, "Preamp: -3 dB\n", f)
            apo.ajouter_include(self.config, f)
        self.assertNotEqual((self.config / "config.txt").read_bytes(), CONFIG)

    def test_jeu_qui_vise_encore_le_cable(self):
        vus = []
        self.assertEqual(self.lancer(oublier=lambda dossier: vus.append(dossier) or ["Mon jeu"]), d.REDEMARRER)
        self.assertEqual(vus, [self.l.reglages])
        self.assertFalse((self.config / "onde.txt").exists())

    def test_sans_jeu_dans_le_cable_rien_a_redemarrer(self):
        self.assertEqual(self.lancer(oublier=lambda dossier: []), 0)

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

    def test_vb_cable_puis_equalizer_apo_puis_un_seul_redemarrage(self):
        self.assertEqual((self.lancer(), self.ouverts), (0, []))  # rien de coché
        self.assertEqual((self.lancer(retirer_cable=True, retirer_apo=True), self.ouverts), (d.REDEMARRER, ["cable", "apo"]))
        self.assertIn("Remove Driver", self.dits[0]); self.assertIn("Ne redémarre pas encore", self.dits[0])
        self.ouverts.clear(); self.assertEqual((self.lancer(retirer_apo=True), self.ouverts), (d.REDEMARRER, ["apo"]))

    def test_un_refus_ou_un_echec_n_arrete_pas_la_suite(self):
        c = self.FauxCable(self)
        for c.resultat in ("refuse", OSError("paquet absent"), RuntimeError("x")):
            self.ouverts.clear(); self.assertEqual((self.lancer(cable=c, retirer_cable=True, retirer_apo=True), self.ouverts), (d.REDEMARRER, ["cable", "apo"]))
        def echec(): raise OSError("accord refusé")
        c.resultat = "refuse"; self.assertEqual(self.lancer(cable=c, retirer_cable=True, retirer_apo=True, enlever_apo=echec), 0)  # rien n'a changé : pas de redémarrage
        self.assertIn("Equalizer APO n'a pas été retiré", self.dits[-1]); self.assertEqual(self.soucis, [])

    def test_deja_a_moitie_retire(self):
        c = self.FauxCable(self); c.installe = False
        self.assertEqual((self.lancer(cable=c, retirer_cable=True), self.dits), (d.REDEMARRER, []))  # aucune fenêtre annoncée

    def test_desinstalleur_d_equalizer_apo_attendu_jusqu_au_bout(self):
        vus, reste = [], [True, True, False]
        with unittest.mock.patch.object(apo, "selecteur", lambda: Path("C:/x/DeviceSelector.exe")), unittest.mock.patch.object(d.time, "sleep", lambda s: None):
            d.enlever_apo(lambda *a: vus.append(a[:2]), lambda: reste.pop(0))
            self.assertEqual((vus, reste), ([(Path("C:/x/Uninstall.exe"), ["/S"])], []))
            with self.assertRaises(OSError): d.enlever_apo(lambda *a: 0, lambda: True, delai=0)

    def test_silencieux(self):
        self.brancher()
        (self.l.reglages / "assistant.json").write_text(json.dumps({"par_onde": True}))
        self.assertEqual((self.lancer(silencieux=True, retirer_cable=True, retirer_apo=True), self.questions, self.ouverts), (0, [], []))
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
