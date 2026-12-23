import tempfile
import threading
import unittest
from pathlib import Path

from onde.fermeture import Fermeture


class FermetureTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.fichier, self.faits = Path(d.name) / "fenetre.json", []
        self.icone, self.montree, self.fait = True, True, threading.Event()

    def creer(self):
        def noter(quoi, rend=None):
            def f():
                self.faits.append(quoi)
                self.fait.set()
                return rend() if rend else None
            return f
        return Fermeture(self.fichier, lambda: self.icone, noter("question", lambda: self.montree),
                         noter("cacher"), noter("quitter"))

    def croix(self, f):
        self.fait.clear()
        vraiment = f.demandee()
        if not vraiment:
            self.assertTrue(self.fait.wait(2))
        return vraiment

    def test_question_une_seule_fois_puis_cachee(self):
        f = self.creer()
        self.assertFalse(self.croix(f))
        self.assertEqual(self.faits, ["question"])
        f.choisir(True)
        self.assertFalse(self.croix(f))
        self.assertFalse(self.croix(self.creer()))  # retenu au lancement suivant
        self.assertEqual(self.faits, ["question", "cacher", "cacher", "cacher"])

    def test_quitter_vraiment(self):
        f = self.creer()
        f.choisir(False)
        self.assertEqual(self.faits, ["quitter"])
        self.assertTrue(f.demandee())
        f.quitter()  # second clic
        self.assertEqual(self.faits, ["quitter"])
        self.assertFalse(self.croix(self.creer()))  # la croix attend le son neutre, puis quitte
        self.assertEqual(self.faits, ["quitter", "quitter"])

    def test_garder_l_egaliseur(self):
        f = self.creer()
        self.assertEqual(f.etat(), {"garder": True, "egaliseur": False})
        f.regler_egaliseur(True)
        g = self.creer()
        self.assertTrue(g.egaliseur_garde)
        self.croix(g)
        self.assertEqual(self.faits, ["question"])  # ce choix ne répond pas à la question de la croix
        g.regler(False)
        self.assertEqual(self.creer().etat(), {"garder": False, "egaliseur": True})
        self.fichier.write_text('{"garder": true}')  # fichier d'avant la 0.20
        self.assertEqual(self.creer().etat(), {"garder": True, "egaliseur": False})

    def test_quitter_par_le_menu_ne_change_pas_le_choix(self):
        f = self.creer()
        f.quitter()
        self.assertTrue(f.demandee())
        self.assertFalse(self.croix(self.creer()))

    def test_sans_icone_la_croix_quitte(self):
        self.icone = False
        f = self.creer()
        f.regler(True)
        self.assertFalse(self.croix(f))
        self.assertEqual(self.faits, ["quitter"])

    def test_page_muette_la_fenetre_se_cache(self):
        self.montree = False
        f = self.creer()
        self.assertFalse(f.demandee())
        for _ in range(200):
            if "cacher" in self.faits:
                break
            threading.Event().wait(0.01)
        self.assertEqual(self.faits, ["question", "cacher"])

    def test_cacher_cette_fois_ne_retient_rien(self):
        f = self.creer()
        f.choisir(None)
        self.assertEqual(self.faits, ["cacher"])
        self.assertFalse(self.fichier.exists())


if __name__ == "__main__":
    unittest.main()
