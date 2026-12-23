"""« Couper mon micro », avec de faux micros : rien n'est changé dans Windows."""
import json
import re
import tempfile
import time
import unittest
from pathlib import Path

import onde
from onde import coupure
from onde.coupure import Coupure, nom, verifier

PAGE = (Path(onde.__file__).parent / "web" / "index.html").read_text("utf-8")
CTRL_ALT_M = {"ctrl": True, "alt": True, "maj": False, "vk": 77}


class Faux:
    def __init__(self, identifiant, muet=False):
        self.id, self._muet, self.gestes, self.avant = identifiant, muet, [], None

    def muet(self):
        return self._muet

    def couper(self, oui):
        if self.avant:
            self.avant()
        self._muet = oui
        self.gestes.append(oui)


class CoupureTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.fichier = Path(d.name) / "coupure.json"
        self.a, self.b = Faux("a"), Faux("b")
        self.defaut, self.tous = [self.a, self.b], [self.a, self.b]
        self.cartes, self.icones, self.poses, self.pris = [], [], [], []

    def ouvrir(self):
        def poser(r):
            self.poses.append(r)
            return r not in self.pris
        c = Coupure(self.fichier, annoncer=lambda *t: self.cartes.append(t), icone=self.icones.append, lire=lambda: list(self.defaut),
                    trouver=lambda i: next((m for m in self.tous if m.id == i), None), poser=poser)
        c.demarrer()
        self.addCleanup(c.arreter)
        c._faire(lambda: None)  # première lecture faite
        return c

    def attendre(self, vrai):
        fin = time.monotonic() + 5
        while not vrai():
            self.assertLess(time.monotonic(), fin, "trop long")
            time.sleep(0.02)

    def ecrit(self):
        return json.loads(self.fichier.read_bytes())

    def test_jamais_coupe_sans_geste(self):
        c = self.ouvrir()
        time.sleep(0.7)  # au moins une relecture
        c.arreter()
        self.assertEqual((self.a.gestes, self.b.gestes, self.cartes, self.fichier.exists()), ([], [], [], False))

    def test_les_deux_micros_puis_remis_en_quittant(self):
        c = self.ouvrir()
        e = c.regler(True)
        self.assertTrue(e["coupe"] and self.a.muet() and self.b.muet())
        self.assertEqual(self.icones[-1], True)
        c.arreter()
        self.assertFalse(self.a.muet() or self.b.muet())
        self.assertEqual(self.ecrit()["coupes"], [])

    def test_ecrit_avant_de_couper(self):
        vus = []
        self.a.avant = lambda: vus.append(self.ecrit()["coupes"])
        self.ouvrir().regler(True)
        self.assertEqual(vus, [["a", "b"]])

    def test_sans_trace_possible_rien_n_est_coupe(self):
        c = self.ouvrir()
        self.fichier.mkdir()  # écriture impossible
        with self.assertRaises(OSError):
            c.regler(True)
        self.assertEqual((self.a.gestes, self.b.gestes), ([], []))

    def test_deja_coupe_ailleurs_reste_coupe_en_quittant(self):
        self.b._muet = True
        c = self.ouvrir()
        self.assertTrue(c.etat()["partiel"])
        c.regler(True)
        c.arreter()
        self.assertEqual((self.a.muet(), self.b.muet(), self.b.gestes), (False, True, []))

    def test_apres_un_plantage_previent_sans_remettre(self):
        self.fichier.write_text(json.dumps({"coupes": ["a"]}), "utf-8")
        self.a._muet = True
        c = self.ouvrir()
        self.assertTrue(c.etat()["reste"])
        self.assertEqual([t for t, _ in self.cartes], ["Ton micro est resté coupé"])
        self.assertEqual(self.a.gestes, [])
        self.assertFalse(c.regler(False)["reste"])
        self.assertFalse(self.a.muet())

    def test_apres_un_plantage_deja_remis_ne_dit_rien(self):
        self.fichier.write_text(json.dumps({"coupes": ["a"]}), "utf-8")
        c = self.ouvrir()
        self.assertEqual((c.etat()["reste"], self.cartes, self.ecrit()["coupes"]), (False, [], []))

    def test_debranche_pendant_la_coupure(self):
        c = self.ouvrir()
        c.regler(True)
        self.defaut, self.tous = [self.b], [self.b]
        c.arreter()
        self.assertEqual((self.b.muet(), self.ecrit()["coupes"]), (False, ["a"]))  # le prochain lancement préviendra

    def test_nouveau_micro_jamais_coupe_tout_seul(self):
        c = self.ouvrir()
        c.regler(True)
        n = Faux("n")
        self.defaut, self.tous = [n], [*self.tous, n]
        e = c._faire(lambda: None)
        self.assertEqual((e["coupe"], n.gestes), (False, []))
        self.assertIn("autre micro", self.cartes[-1][1])

    def test_changements_faits_dans_windows(self):
        c = self.ouvrir()
        self.a._muet = self.b._muet = True
        self.attendre(lambda: c.etat()["coupe"])
        self.a._muet = self.b._muet = False
        self.attendre(lambda: len(self.cartes) == 2)
        self.assertEqual([t for t, _ in self.cartes], ["Micro coupé", "Micro actif"])
        c.arreter()
        self.assertEqual(self.a.gestes, [])

    def test_discord_dit_une_seule_fois_meme_apres_relance(self):
        c = self.ouvrir()
        for oui in (True, False, True):
            c.regler(oui)
        c.arreter()
        self.ouvrir().regler(True)
        self.assertEqual(sum("Discord" in t for _, t in self.cartes), 1)
        self.assertIn("Discord", self.cartes[0][1])

    def test_sans_micro(self):
        self.defaut = []
        with self.assertRaisesRegex(ValueError, "Aucun micro"):
            self.ouvrir().regler(True)
        self.assertIsNone(self.icones[-1])

    def test_raccourci_garde_et_retire(self):
        c = self.ouvrir()
        self.assertEqual((c.etat()["raccourci"], self.poses), ("", []))  # désactivé par défaut
        self.assertEqual(c.choisir_raccourci(CTRL_ALT_M)["raccourci"], "Ctrl+Alt+M")
        c.arreter()
        d = self.ouvrir()
        self.assertEqual(d.etat()["raccourci"], "Ctrl+Alt+M")
        self.assertEqual(d.choisir_raccourci(None)["raccourci"], "")

    def test_raccourci_pris_garde_l_ancien(self):
        c = self.ouvrir()
        c.choisir_raccourci(CTRL_ALT_M)
        autre = {**CTRL_ALT_M, "vk": 0x78}
        self.pris.append(autre)
        with self.assertRaisesRegex(ValueError, "déjà pris"):
            c.choisir_raccourci(autre)
        self.assertEqual((c.etat()["raccourci"], self.poses[-1]), ("Ctrl+Alt+M", CTRL_ALT_M))

    def test_basculer(self):
        c = self.ouvrir()
        self.assertTrue(c.basculer()["coupe"])
        self.assertFalse(c.basculer()["coupe"])
        self.b._muet = True  # un seul coupé : le geste coupe l'autre
        self.assertTrue(c.basculer()["coupe"])

    def test_desinstallation(self):
        self.fichier.write_text(json.dumps({"coupes": ["a", "parti"]}), "utf-8")
        self.a._muet = self.b._muet = True
        coupure.rendre_apres_plantage(self.fichier, lambda i: next((m for m in self.tous if m.id == i), None))
        self.assertEqual((self.a.muet(), self.b.muet()), (False, True))


class RaccourciTest(unittest.TestCase):
    def test_refuses(self):
        rien = lambda vk, maj: ""
        for r in ({"vk": 77}, {"vk": 77, "maj": True}, {"vk": 0x73, "alt": True}, {"vk": 13, "ctrl": True}, {"vk": "M", "ctrl": True}, {"vk": True, "ctrl": True}, "M"):
            with self.subTest(r), self.assertRaises(ValueError):
                verifier(r, rien)
        with self.assertRaisesRegex(ValueError, "écrire « € »"):
            verifier({"ctrl": True, "alt": True, "vk": 69}, lambda vk, maj: "€")

    def test_acceptes(self):
        self.assertEqual(nom(verifier({"vk": 0x7C})), "F13")
        self.assertEqual(nom(verifier({"ctrl": True, "maj": True, "vk": 77}, None)), "Ctrl+Maj+M")
        self.assertIsNone(verifier(None))


class PageTest(unittest.TestCase):
    def test_couper_le_son_n_est_plus_muet(self):
        self.assertIn(">Couper le son</button>", PAGE)
        self.assertIsNone(re.search(r">\s*Muet\s*<", PAGE))

    def test_les_trois_essais_du_micro_previennent(self):
        self.assertEqual(PAGE.count("&&micCoupe())return"), 3)  # tester, s'entendre, calibrer


if __name__ == "__main__":
    unittest.main()
