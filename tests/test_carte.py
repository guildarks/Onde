import threading
import unittest
import uuid
import winreg
from unittest import mock

from onde import demarrage
from onde.carte import POSITIONS, ecrans, placer
from onde.fenetre import attendre_ouverture, demander_ouverture
from onde.zone import Zone


class CarteTest(unittest.TestCase):
    def test_six_positions_dans_la_zone(self):
        zone = (1920, -406, 3000, 1514)  # second écran, en hauteur
        places = {p: placer(zone, 340, 76, p, 16) for p in POSITIONS}
        self.assertEqual(places, {
            "haut-gauche": (1936, -390), "haut-centre": (2290, -390), "haut-droite": (2644, -390),
            "bas-gauche": (1936, 1422), "bas-centre": (2290, 1422), "bas-droite": (2644, 1422)})

    def test_ecrans(self):
        liste = ecrans()
        self.assertIn("principal", liste[0]["nom"])
        self.assertEqual(len({e["id"] for e in liste}), len(liste))


class DemarrageTest(unittest.TestCase):
    def test_aller_retour(self):
        cle = rf"Software\Onde-test-{uuid.uuid4()}"  # jamais la vraie clé Run
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, cle)
        essai = cle, cle + r"\Approuves"
        self.assertFalse(demarrage.actif(*essai))
        demarrage.regler(False, *essai)
        demarrage.regler(True, *essai)
        self.assertTrue(demarrage.actif(*essai))
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, essai[1]) as c:  # coupé dans le Gestionnaire des tâches
            winreg.SetValueEx(c, demarrage.NOM, 0, winreg.REG_BINARY, b"\x03" + bytes(11))
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, essai[1])
        self.assertFalse(demarrage.actif(*essai))
        demarrage.regler(True, *essai)
        self.assertTrue(demarrage.actif(*essai))
        demarrage.regler(False, *essai)
        self.assertFalse(demarrage.actif(*essai))


    def test_l_exe_reprend_le_lancement_de_la_version_python(self):
        cle = rf"Software\Onde-test-{uuid.uuid4()}"
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, cle)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cle) as c:
            demarrage.reprendre(cle)
            self.assertFalse(demarrage.actif(cle, cle))  # jamais demandé : rien n'est ajouté
            demarrage.regler(True, cle, cle)
            with mock.patch.object(demarrage.sys, "frozen", True, create=True), \
                    mock.patch.object(demarrage.sys, "executable", r"D:\Onde\Onde.exe"):
                self.assertFalse(demarrage.actif(cle, cle))
                demarrage.reprendre(cle)
                self.assertTrue(demarrage.actif(cle, cle))
            self.assertEqual(winreg.QueryValueEx(c, demarrage.NOM)[0], r'"D:\Onde\Onde.exe" --cache')


class ZoneTest(unittest.TestCase):
    def essayer(self, reponses):
        ouvert, demandes = threading.Event(), []
        zone = Zone(ouvert.set, None)
        zone._envoyer = lambda action: demandes.append(action) or reponses.pop(0)
        zone._poser(essais=2, pause=0)
        return ouvert.wait(0.3), demandes

    def test_un_seul_appel_par_survol(self):
        vus = []
        zone = Zone(None, None)
        zone._faire = vus.append
        for t in (10, 10.1, 11.5, 13, 20):  # la souris bouge sur l'icône, puis y revient
            zone._survol(t)
        self.assertEqual(vus, [4, 4])

    def test_menu(self):
        entrees, demandes = Zone._entrees({"profils": ["Plat", "Rock & Roll"], "profil": "Rock & Roll", "coupe": False, "auto": True})
        self.assertEqual([n for _, _, n in entrees if n],
                         ["Ouvrir Onde", "Profil", "Couper l'égaliseur", "Profils automatiques", "Quitter Onde"])
        self.assertEqual(entrees[2][1], [(0, 100, "Plat"), (8, 101, "Rock && Roll")])
        self.assertEqual(demandes, {100: {"profil": "Plat"}, 101: {"profil": "Rock & Roll"}, 5: {"coupe": True}, 6: {"auto": False}})
        self.assertEqual(entrees[4][0], 8)  # coché

    def test_menu_avant_les_reglages(self):
        entrees, _ = Zone._entrees(None)
        self.assertEqual([bool(o & 1) for o, _, n in entrees if n], [False, True, True, True, False])

    def test_icone_reessayee(self):
        self.assertEqual(self.essayer([0, 0, 1]), (False, [0, 1, 0]))

    def test_sans_icone_la_fenetre_s_ouvre(self):
        self.assertEqual(self.essayer([0] * 4), (True, [0, 1, 0, 1]))


class SecondLancementTest(unittest.TestCase):
    def test_demande_la_fenetre_du_premier(self):
        nom, vu = f"Onde-test-{uuid.uuid4()}", threading.Event()
        self.assertFalse(demander_ouverture(nom))
        attendre_ouverture(vu.set, nom)
        self.assertTrue(demander_ouverture(nom))
        self.assertTrue(vu.wait(2))


if __name__ == "__main__":
    unittest.main()
