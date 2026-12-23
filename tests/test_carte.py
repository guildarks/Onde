import ctypes
import threading
import time
import unittest
import uuid
import winreg
from unittest import mock

from onde import carte, demarrage
from onde.carte import POSITIONS, couper, ecrans, placer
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


class TexteTest(unittest.TestCase):
    def test_nom_entier_sur_deux_lignes(self):
        nom, fin = "Razer BlackShark V2 Pro (2023)", " : 5 %"
        self.assertEqual(couper("Casque", fin, len, 30), ["Casque : 5 %"])
        self.assertEqual(couper(nom, fin, len, 30), ["Razer BlackShark V2 Pro", "(2023) : 5 %"])

    def test_le_niveau_reste_toujours(self):
        for nom in ("X" * 200, "Un nom de casque vraiment très long " * 6):
            lignes = couper(nom, " : 5 %", len, 30)
            self.assertEqual(len(lignes), 2)
            self.assertTrue(lignes[1].endswith("… : 5 %"))
            self.assertLessEqual(max(map(len, lignes)), 30)


class Cartes:
    """De vraies cartes à l'écran, aux vraies durées, avec une fausse souris."""

    def setUp(self):
        self.souris = None
        faux = mock.patch.object(carte, "_pointeur", lambda: self.souris)
        faux.start()
        self.addCleanup(faux.stop)
        self.addCleanup(self.fermer)

    def fermer(self):
        for h in list(carte._cartes):
            carte._user32.PostMessageW(h, 0x10, 0, 0)
        self.attendre(lambda: not carte._cartes, 3)

    def attendre(self, condition, delai):
        fin = time.monotonic() + delai
        while not condition() and time.monotonic() < fin:
            time.sleep(0.01)
        return bool(condition())

    def ouvrir(self, **options):
        avant = set(carte._cartes)
        carte.montrer("Razer BlackShark V2 Pro (2023)", 5, position="bas-gauche", essai=True, **options)
        self.assertTrue(self.attendre(lambda: set(carte._cartes) - avant, 5))
        return next(iter(set(carte._cartes) - avant)), time.monotonic()

    def fermee_apres(self, h, debut, duree):
        self.assertTrue(self.attendre(lambda: h not in carte._cartes, duree + 3))
        self.assertAlmostEqual(time.monotonic() - debut, duree, delta=0.6)
        self.assertTrue(self.attendre(lambda: not ctypes.windll.user32.IsWindow(h), 0.5))


class GestesTest(Cartes, unittest.TestCase):
    def test_message(self):
        carte.message("Titre", "Une phrase", position="bas-gauche", duree=5)
        self.assertTrue(self.attendre(lambda: carte._cartes, 5))
        self.fermee_apres(next(iter(carte._cartes)), time.monotonic(), 5)

    def test_la_souris_arrete_le_compte(self):
        h, debut = self.ouvrir(duree=5)
        c = carte._cartes[h]
        with mock.patch.object(carte._user32, "WindowFromPoint", lambda p: h):
            self.souris = c.zone[0] + 20, c.zone[1] + 20
            time.sleep(0.2)
            reste = c.reste
            time.sleep(1.5)
            self.assertAlmostEqual(c.reste, reste, delta=0.05)
            self.souris = None
        self.fermee_apres(h, debut, 6.7)

    def test_souris_jamais_bougee(self):
        c = carte._Carte(1, 5, None, (0, 0, 100, 100))
        self.souris = c.depart = 50, 50
        with mock.patch.object(carte._user32, "WindowFromPoint", lambda p: 7):
            self.assertFalse(c.dessus(7))
            self.souris = 51, 50
            self.assertTrue(c.dessus(7))

    def test_jusqu_a_la_croix(self):
        h, _ = self.ouvrir(duree=0, grave=True)
        c = carte._cartes[h]
        time.sleep(1)
        self.assertIsNone(c.reste)
        x, y = (round((v + carte.OMBRE) * c.k) for v in (carte.LARGEUR - 21, 21))
        carte._user32.PostMessageW(h, 0x202, 0, y << 16 | x)
        self.assertTrue(self.attendre(lambda: h not in carte._cartes, 0.6))

    def test_la_nouvelle_remplace_l_ancienne(self):
        self.ouvrir(duree=0)
        for n in range(5):
            carte.montrer(f"Casque {n}", 5, position="bas-gauche", duree=0)
        self.assertTrue(self.attendre(lambda: carte._dernier == numero(), 5))
        self.assertTrue(self.attendre(lambda: len(carte._cartes) == 1, 2))
        time.sleep(0.3)
        self.assertEqual(len(carte._cartes), 1)


def numero():
    """Numéro de la dernière carte demandée."""
    return int(repr(carte._numeros)[6:-1]) - 1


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
                         ["Ouvrir Onde", "Couper mon micro", "Profil", "Couper l'égaliseur", "Profils automatiques", "Quitter Onde"])
        self.assertEqual(entrees[4][1], [(0, 100, "Plat"), (8, 101, "Rock && Roll")])
        self.assertEqual(demandes, {100: {"profil": "Plat"}, 101: {"profil": "Rock & Roll"}, 5: {"coupe": True}, 6: {"auto": False}})
        self.assertEqual(entrees[6][0], 8)  # coché

    def test_menu_avant_les_reglages(self):
        entrees, _ = Zone._entrees(None)
        self.assertEqual([bool(o & 1) for o, _, n in entrees if n], [False, True, True, True, True, False])

    def test_menu_micro_coupe(self):
        self.assertIn((0, 7, "Remettre mon micro"), Zone._entrees(None, True)[0])
        self.assertIn((0, 7, "Couper mon micro"), Zone._entrees(None, False)[0])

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
