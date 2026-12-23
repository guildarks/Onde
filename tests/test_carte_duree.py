"""Durée d'affichage des cartes, à part : ces tests attendent les vraies durées."""
import ctypes
import subprocess
import sys
import time
import unittest

from onde import carte
from tests.test_carte import Cartes


class DureeTest(Cartes, unittest.TestCase):
    def test_bonne_duree(self):
        for duree, grave in ((5, False), (10, True)):
            with self.subTest(duree=duree):
                self.fermee_apres(*self.ouvrir(duree=duree, grave=grave), duree)

    def test_flot_de_messages(self):
        """Avant la 0.45, le minuteur de Windows attendait la fin du flot : la carte restait."""
        h, debut = self.ouvrir(duree=5)
        while h in carte._cartes and time.monotonic() - debut < 8:
            for _ in range(200):
                carte._user32.PostMessageW(h, 0x200, 0, 60 << 16 | 100)
            time.sleep(0.0005)
        self.fermee_apres(h, debut, 5)

    def test_sous_un_jeu_au_premier_plan(self):
        jeu = subprocess.Popen([sys.executable, "-c", "import tkinter as t; r = t.Tk(); r.attributes('-fullscreen', True); "
                                "r.attributes('-topmost', True); r.focus_force(); print(1, flush=True); r.mainloop()"], stdout=subprocess.PIPE)
        self.addCleanup(lambda: (jeu.kill(), jeu.wait(), jeu.stdout.close()))
        jeu.stdout.readline()
        time.sleep(0.5)
        devant = ctypes.windll.user32.GetForegroundWindow()
        h, debut = self.ouvrir(duree=5)
        self.assertEqual(ctypes.windll.user32.GetForegroundWindow(), devant)  # le jeu garde le clavier
        self.fermee_apres(h, debut, 5)


if __name__ == "__main__":
    unittest.main()
