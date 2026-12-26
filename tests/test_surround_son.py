"""Le traitement de la liaison surround, sans appareil audio (onde-surround.exe --fichier)."""
import subprocess
import unittest
from pathlib import Path

import numpy as np

R = Path(__file__).parents[1]
EXE = R / "build/surround/release/onde-surround.exe"
HZ, N, RETARD = 48000, 512, 48
MESURES = np.frombuffer((R / "surround/hrir.bin").read_bytes(), "<f4").reshape(7, 2, N)
PLACES = (0, 1, 2, 4, 5, 6, 7)


def passer(x, surround=True):
    r = subprocess.run([EXE, "--fichier", "1" if surround else "0"], input=x.astype("<f4").tobytes(), capture_output=True, check=True)
    return np.frombuffer(r.stdout, "<f4").reshape(-1, 2)


def niveau(x):
    """Pondération K, sans porte : même mesure que la liaison."""
    f = np.fft.rfftfreq(len(x), 1 / HZ)
    z = np.exp(-2j * np.pi * f / HZ)
    k = (1.53512486 - 2.69169619 * z + 1.19839281 * z**2) / (1 - 1.69065929 * z + .73248077 * z**2) * (1 - z)**2 / (1 - 1.99004745 * z + .99007225 * z**2)
    return 10 * np.log10(np.mean(np.fft.irfft(np.fft.rfft(x, axis=0) * k[:, None], len(x), axis=0)**2, axis=0).sum())


@unittest.skipUnless(EXE.is_file(), "liaison non fabriquée")
class SonTest(unittest.TestCase):
    def bruit(self, s=2, niveau=.05, graine=1):
        return np.random.default_rng(graine).normal(0, niveau, (int(s * HZ), 8))

    def test_chaque_canal_recoit_sa_mesure(self):
        for m, c in enumerate(PLACES):
            x = np.zeros((HZ, 8)); x[:, 7 if c != 7 else 4] += 1e-3  # tient le mode 7.1 allumé, puis on compare
            y0 = passer(x); x[HZ // 2, c] += .5; y = (passer(x) - y0)[HZ // 2 + RETARD:][:N]
            np.testing.assert_allclose(y, .5 * .8 * MESURES[m].T, atol=2e-4, err_msg=str(c))

    def test_gauche_a_gauche(self):
        e = 10 * np.log10((MESURES**2).sum(2)); d = e[:, 0] - e[:, 1]
        self.assertTrue(all(d[i] > 3 for i in (0, 3, 5)) and all(d[i] < -3 for i in (1, 4, 6)) and abs(d[2]) < 1.5, d)

    def test_stereo_intacte(self):
        x = np.zeros((HZ, 8)); x[:, :2] = self.bruit(1)[:, :2]
        for oui in (True, False):
            np.testing.assert_array_equal(passer(x, oui)[RETARD:], x[:-RETARD, :2].astype("<f4"))

    def test_jamais_de_saturation_basses_comprises(self):
        t = np.arange(2 * HZ) / HZ
        x = np.sign(np.sin(2 * np.pi * 50 * t))[:, None] * np.ones(8)  # le pire : tout à fond, en phase
        for oui in (True, False):
            self.assertLessEqual(np.abs(passer(x, oui)).max(), .9701)
        x[:, :] = 0; x[:, 3] = np.sin(2 * np.pi * 50 * t)
        self.assertLessEqual(np.abs(passer(x)).max(), .6)

    def test_comparaison_au_meme_volume(self):
        for graine, poids in ((1, (1, 1, 1, 0, .3, .3, .5, .5)), (2, (1, 1, .2, .1, 0, 0, 0, .1)), (3, (.2, .2, .1, 0, 1, 1, 1, 1))):
            x = self.bruit(14, .03, graine) * poids
            s, m = passer(x), self.comparer(x)
            self.assertLess(abs(niveau(s[-4 * HZ:]) - niveau(m[-4 * HZ:])), .5, poids)

    def comparer(self, x):
        """Surround pendant 10 s, puis sans : comme le bouton."""
        r = subprocess.run([EXE, "--fichier", "10"], input=x.astype("<f4").tobytes(), capture_output=True, check=True)
        return np.frombuffer(r.stdout, "<f4").reshape(-1, 2)

    def test_valeurs_folles(self):
        x = self.bruit(1); x[1000, 4], x[2000, 5] = np.nan, np.inf
        self.assertTrue(np.isfinite(passer(x)).all())


if __name__ == "__main__":
    unittest.main()
