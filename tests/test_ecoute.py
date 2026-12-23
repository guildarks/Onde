"""Réécoute de sa voix : ce que les autres reçoivent, sans l'égaliseur du casque, en SFX/MFX comme en SFX/EFX."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from onde import ecoute
from onde import installation_apo as apo
from onde.api import Api
from onde.config_apo import Bande, Effets
from onde.micro import Micro
from onde.profils import FOURNIS, MICRO
from tests.moteur_apo import lignes_actives
from tests.test_micro import FausseEntree, FausseSortie
from tests.test_separation import CASQUE, MICRO_1, page

CORRECTION = ((CASQUE, (Bande("peaking", 2000, -5),)),)


class SortieReelle(FausseSortie):
    """Note, à chaque bloc de voix, ce qu'Equalizer APO lui ajoute. Un flux brut n'échappe qu'aux étages SFX et MFX."""

    def __init__(self, essai, frequence):
        super().__init__(essai, frequence)
        self.brute = essai.brute

    def ecrire(self, x):
        super().ecrire(x)
        e = self.essai
        e.ajoute.append([] if self.brute and e.mode == "SFX/MFX" else e.casque())


class EcouteTest(unittest.TestCase):
    niveau = niveau_brut = 0.25
    sans_appels, meme_micro, panne, vidange = False, True, False, 960

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name) / "config"
        self.d.mkdir()
        (self.d / "config.txt").write_text("")
        self.mode, self.brute = "SFX/EFX", True
        self.entrees, self.sorties, self.blocs, self.etats, self.ajoute = [], [], [], [], []
        self.micro = Micro(self.etats.append, entree=lambda brut=False, appels=False: FausseEntree(self, brut, appels),
                           sortie=lambda f: SortieReelle(self, f), reprise=0.05, duree=0.3)
        self.api = Api(Path(t.name) / "Onde" / "reglages.json", trouver_apo=lambda: self.d, micro=self.micro,
                       lire_sortie=lambda: {"guid": CASQUE, "nom": "Casque", "apo": True, "mode": self.mode},
                       lire_micro=lambda: {"guid": MICRO_1, "nom": "Micro", "frequence": 48000, "apo": True, "appels": None})
        self.api._corrections.poses = lambda: CORRECTION
        self.micro.casque = self.api._ecouter_voix
        self.addCleanup(self.api._rendre_casque)
        self.addCleanup(self.micro.arreter)
        self.reglage = page(FOURNIS["Basses"], fx=((True, 100),) * 3)
        self.api.brancher(self.reglage)
        self.api.appliquer(self.reglage)
        self.api.brancher_micro(page(MICRO["Radio"]))

    def attendre(self, condition, delai=8):
        fin = time.monotonic() + delai
        while not condition():
            self.assertLess(time.monotonic(), fin, "trop long")
            time.sleep(0.005)

    def casque(self):
        return lignes_actives(self.d, f"Casque Razer {CASQUE}", "post-mix")

    def onde(self):
        return (self.d / "onde.txt").read_bytes()

    def enregistrer(self):
        self.micro.afficher(True)
        self.attendre(lambda: self.etats and self.etats[-1]["ouvert"])
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1]["phase"] == "rejoue")

    def fini(self):
        self.attendre(lambda: self.etats[-1]["phase"] == "" and not self.api._pause.ouverte)

    def verifier_voix(self):
        self.assertTrue(self.ajoute)
        for lignes in self.ajoute:  # aucun filtre ; la baisse seule reste, pour que les autres sons ne montent pas
            self.assertEqual([c for c, _ in lignes if c != "Preamp"], [])
            self.assertTrue(all(float(v.split()[0]) <= 0 for _, v in lignes))
        self.ajoute.clear()

    def test_chaque_ecoute_dans_les_deux_modes(self):
        for mode in ("SFX/MFX", "SFX/EFX"):
            with self.subTest(mode=mode):
                self.mode = mode
                avant, normal = self.onde(), self.casque()
                self.assertIn("Filter", [c for c, _ in normal])
                self.enregistrer()  # « Tester ma voix »
                self.attendre(lambda: self.ajoute)
                self.assertEqual(self.onde() == avant, mode == "SFX/MFX")  # rien n'est touché quand le flux brut suffit
                self.assertEqual(self.etats[-1]["sans_egaliseur"], True)
                self.assertEqual(self.etats[-1]["casque_coupe"], mode == "SFX/EFX")
                self.fini()
                self.verifier_voix()
                self.assertEqual(self.onde(), avant)
                for choix, reglage in (("avant", None), ("actuel", None), ("p:Douce", ([Bande("peaking", 500, 3)], Effets()))):
                    self.micro.rejouer(choix, reglage)
                    self.attendre(lambda: self.etats[-1]["phase"] == "rejoue")
                    self.fini()
                    self.verifier_voix()
                self.micro.calibrage = [1.0] * 9
                self.micro.rejouer("cal:apres")  # calibration
                self.attendre(lambda: self.etats[-1]["phase"] == "rejoue")
                self.fini()
                self.verifier_voix()
                self.micro.regler_direct(True, 50)  # « M'entendre en direct »
                self.attendre(lambda: len(self.ajoute) > 10)
                self.micro.regler_direct(False, 50)
                self.attendre(lambda: not self.api._pause.ouverte and self.sorties[-1].fermee)
                self.verifier_voix()
                self.assertEqual((self.onde(), self.casque()), (avant, normal))
                self.assertFalse((self.d / ecoute.DOSSIER).exists())

    def test_sans_flux_brut_l_egaliseur_est_coupe_aussi(self):
        self.mode, self.brute = "SFX/MFX", False
        self.enregistrer()
        self.fini()
        self.verifier_voix()

    def test_volume_sur(self):
        percu = self.api._plat()
        self.assertLess(percu, -3)
        self.api._ecouter_voix(True)
        self.assertEqual(self.casque(), [("Preamp", f"{percu:.1f} dB")])

    def test_reglage_change_pendant_l_ecoute(self):
        self.api._ecouter_voix(True)
        self.api.appliquer(page([0] * 9 + [5]))  # profil automatique, par exemple
        self.assertEqual([c for c, _ in self.casque()], ["Preamp"])
        self.api._ecouter_voix(False)
        rendu = self.onde()
        self.api.appliquer(page([0] * 9 + [5]))
        self.assertEqual(self.onde(), rendu)
        self.assertNotIn(b"ecoute", rendu)

    def test_deja_plat_rien_n_est_ecrit(self):
        self.api._corrections.poses = lambda: ()
        self.api.appliquer(page(FOURNIS["Plat"]))
        avant = self.onde()
        self.assertEqual(self.api._ecouter_voix(True), (True, False))
        self.assertEqual(self.onde(), avant)

    def test_coupure_impossible_la_page_le_sait(self):
        avant = self.onde()
        with mock.patch.object(apo, "ecrire_onde", side_effect=PermissionError):
            self.assertEqual(self.api._ecouter_voix(True), (False, False))
        self.assertFalse(self.api._pause.ouverte)
        self.assertEqual(self.onde(), avant)

    def test_quitter_pendant_l_ecoute(self):
        self.api._ecouter_voix(True)
        with mock.patch("onde.api.time.sleep"):
            self.api._neutraliser()
        self.assertEqual(self.casque(), [])
        self.assertNotIn(b"ecoute", self.onde())
        self.assertFalse((self.d / ecoute.DOSSIER).exists())

    def test_programme_tue(self):
        """Onde tué pendant l'écoute : l'égaliseur revient sans personne pour le remettre."""
        normal = self.casque()
        code = ("import sys, time; from pathlib import Path; from onde import ecoute; d = Path(sys.argv[1]); f = d / 'onde.txt'; "
                "p = ecoute.Pause(); p.debuter(d); f.write_text(ecoute.envelopper(f.read_text(), -5)); print(1, flush=True); time.sleep(60)")
        p = subprocess.Popen([sys.executable, "-c", code, str(self.d)], stdout=subprocess.PIPE, cwd=Path(__file__).parents[1])
        self.addCleanup(p.stdout.close)
        p.stdout.readline()
        self.assertEqual(self.casque(), [("Preamp", "-5.0 dB")])
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, check=True)
        p.wait()
        self.attendre(lambda: self.casque() == normal, 2)
        self.api.appliquer(self.reglage)  # lancement suivant
        self.assertFalse((self.d / ecoute.DOSSIER).exists())
        self.assertNotIn(b"ecoute", self.onde())


if __name__ == "__main__":
    unittest.main()
