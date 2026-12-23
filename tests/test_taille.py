import unittest

from onde.taille import GRANDE, PETITE, au_lancement, cible


class Tailles(unittest.TestCase):
    def test_au_lancement(self):
        for largeur, hauteur in ((1920, 1040), (1366, 728), (1280, 680)):
            for k in (1, 1.25, 1.5):
                for voulue in (PETITE, GRANDE):
                    t, _, mini = au_lancement(voulue, (0, 0, largeur, hauteur), k)
                    self.assertTrue(all(a * k <= b and m <= a for a, b, m in zip(t, (largeur, hauteur), mini)), (largeur, k, t, mini))
        self.assertEqual(au_lancement(PETITE, (0, 0, 1920, 1040), 1), (PETITE, (550, 220), (420, 520)))
        self.assertEqual(au_lancement(PETITE, (0, 0, 1920, 1040), 1.5)[:2], (PETITE, (230, 46)))

    def test_meme_centre(self):
        self.assertEqual(cible((550, 220, 820, 600), GRANDE, (0, 0, 1920, 1040)), (360, 90, 1200, 860))

    def test_reste_dans_l_ecran(self):
        self.assertEqual(cible((1920, 100, 820, 600), GRANDE, (1920, -406, 1080, 1880)), (1920, -30, 1080, 860))
        self.assertEqual(cible((1000, 500, 820, 600), GRANDE, (0, 0, 1920, 1040)), (720, 180, 1200, 860))


if __name__ == "__main__":
    unittest.main()
