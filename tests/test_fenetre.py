import ctypes
import re
import threading
import time
import unittest
import uuid
from pathlib import Path

from onde.fenetre import PAGE, attendre_ouverture, demander_ouverture, reserver_instance


class InstanceUnique(unittest.TestCase):
    def test_la_deuxieme_est_refusee(self):
        nom = f"Onde-test-{uuid.uuid4()}"
        self.assertTrue(reserver_instance(nom))
        self.assertFalse(reserver_instance(nom))

    def test_relance_pendant_la_fermeture(self):
        """Le lancement refusé ne garde rien : la place est libre dès que l'autre Onde se termine."""
        nom, k = f"Onde-test-{uuid.uuid4()}", ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        autre = k.CreateMutexW(None, False, nom)
        self.assertFalse(reserver_instance(nom))
        k.CloseHandle(autre)
        self.assertTrue(reserver_instance(nom))

    def test_n_ecoute_plus_en_se_fermant(self):
        nom, vu, fini = f"Onde-test-{uuid.uuid4()}", threading.Event(), threading.Event()
        attendre_ouverture(vu.set, nom, fini.is_set)
        self.assertTrue(demander_ouverture(nom))
        self.assertTrue(vu.wait(2))
        fini.set()
        time.sleep(0.5)
        self.assertFalse(demander_ouverture(nom))


class AccueilTest(unittest.TestCase):
    def test_le_cable_d_abord_et_sa_panne_n_empeche_rien(self):
        import tempfile
        from onde.fenetre import accueillir
        faits = []
        class A:
            def accueillir(self, premiere): faits.append(premiere)
        class C:
            reprise = False
            def au_lancement(self): faits.append("cable"); raise OSError
        with tempfile.TemporaryDirectory() as d, self.assertLogs("onde.fenetre", "ERROR"): accueillir(A(), Path(d), C())
        self.assertEqual(faits, ["cable", True])
        C.reprise = True; faits.clear()
        with tempfile.TemporaryDirectory() as d: accueillir(A(), Path(d), C())
        self.assertEqual(faits, [True])  # après le redémarrage, la fenêtre n'attend pas les appareils : le fil du surround s'en charge


class PageTest(unittest.TestCase):
    def test_un_nom_par_element(self):
        """Deux éléments du même nom : le code du second agirait sur le premier. dn et dt : une seule boîte à la fois."""
        noms = re.findall(r'\bid="([A-Za-z0-9-]+)"', PAGE.read_text("utf-8"))
        self.assertEqual({n for n in noms if noms.count(n) > 1} - {"dn", "dt"}, set())


if __name__ == "__main__":
    unittest.main()
