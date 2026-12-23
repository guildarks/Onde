import threading
import time
import unittest

import numpy as np

from onde.config_apo import Bande, Effets, coefficients, filtres, preampli, volume_percu
from onde.micro import ECHELLE_VOIX
from onde.spectre import Analyse, Spectre, reponse


def sinus(f, fe, n, niveau=1.0):
    return niveau * np.sin(2 * np.pi * f * np.arange(n) / fe)


class AnalyseTest(unittest.TestCase):
    def test_un_son_pur_leve_la_bonne_barre(self):
        for fe in (44100, 48000, 96000, 192000):
            for f in (100, 1000, 10000):
                a = Analyse(fe)
                a.ajouter(sinus(f, fe, fe, 0.01))
                b = a.barres(120, 10)
                attendue = int(120 * np.log10(f / 20) / 3)
                self.assertLessEqual(abs(b.index(max(b)) - attendue), 3, (fe, f))

    def test_niveau_comme_web_audio(self):
        a = Analyse(48000)
        a.ajouter(sinus(1500, 48000, 48000, 0.01))  # -40 dB, pile sur une raie
        # Blackman : pic à 0,42/2 de l'amplitude, soit -53,6 dB ; (90-53,6)/60*255 = 155
        self.assertAlmostEqual(max(a.barres(120, 10)), 155, delta=1)

    def test_silence_et_retombee(self):
        a = Analyse(48000)
        self.assertEqual(a.barres(50, 0.03), [0] * 50)
        a.ajouter(sinus(1000, 48000, 4096, 0.01))
        haut = max(a.barres(50, 1))
        a.vider()
        self.assertLess(0, max(a.barres(50, 0.033)))
        self.assertLess(max(a.barres(50, 0.1)), haut)
        self.assertEqual(max(a.barres(50, 5)), 0)

    def test_echantillon_invalide_sans_suite(self):
        a = Analyse(48000)
        a.ajouter(np.array([np.nan, np.inf, -np.inf]))
        self.assertEqual(a.barres(50, 0.03), [0] * 50)

    def test_sortie_a_basse_frequence(self):
        a = Analyse(16000)  # casque en mode mains libres : rien au-dessus de 8 kHz
        a.ajouter(np.random.default_rng(1).normal(size=16000))
        b = a.barres(100, 10)
        self.assertEqual(len(b), 100)
        self.assertGreater(b[80], 0)
        self.assertEqual(b[-1], 0)


def egaliser(x, bandes, effets, pre):
    """Ce qu'Equalizer APO fait à ces deux canaux : filtres, préampli, puis élargissement (Copy)."""
    n = 2 * x.shape[1]  # sinon la fin du son revient au début
    liste = filtres(bandes, effets)
    f = np.fft.rfftfreq(n, 1 / 48000)
    z = np.exp(-2j * np.pi * f / 48000)
    h = np.ones(len(z), complex)
    for b in liste:
        num, den = coefficients(b, 48000)
        h *= (num[0] + num[1] * z + num[2] * z * z) / (den[0] + den[1] * z + den[2] * z * z)
    y = np.fft.irfft(np.fft.rfft(x, n) * h, n)[:, :x.shape[1]] * 10 ** (pre / 20)
    a, b = 1 + effets.largeur / 2, -effets.largeur / 2
    return np.array([a * y[0] + b * y[1], b * y[0] + a * y[1]])


class SansEgaliseurTest(unittest.TestCase):
    """La ligne « Sans » se calcule à partir du son déjà égalisé : elle doit redonner celui d'origine."""

    def test_redonne_le_son_d_origine(self):
        x = np.random.default_rng(3).normal(size=(2, 48000)) * 0.03
        correction = [Bande("peaking", f, g) for f, g in ((63, -4), (250, 3), (1000, -2.5), (4000, 5), (8000, -6))]
        basses = [Bande("lowshelf", 32, 7), Bande("peaking", 64, 6), Bande("peaking", 125, 4), Bande("highshelf", 16000, 1)]
        for bandes, effets in (([], Effets()), (basses, Effets()), (basses + correction, Effets()),
                               (basses + correction, Effets(1, 0.6, 0.8)), ([], Effets(largeur=1)), (correction, Effets(voix=1, style="grave"))):
            pre = preampli(bandes, effets)
            apres, avant = Analyse(48000), Analyse(48000)
            y = egaliser(x, bandes, effets, pre).mean(axis=0)
            cible = volume_percu(bandes, effets)  # même volume que « Comparer sans effet »
            gain = 10 ** ((cible - pre) / 20) / reponse(filtres(bandes, effets), 48000)
            ecarts = []
            for i in range(0, 48000, 800):  # une seconde, à 60 images par seconde
                apres.ajouter(y[i:i + 800])
                avant.ajouter(x.mean(axis=0)[i:i + 800])
                apres.avancer(1 / 60)
                ecarts.append(np.array(apres.hauteurs(120, gain)) - avant.barres(120, 1 / 60, 10 ** (cible / 20)))
            ecart = np.abs(np.mean(ecarts[20:], axis=0)) * 60 / 255  # sur un bruit, chaque image prise seule fluctue
            self.assertLess(ecart[28:].max(), 0.5, effets)  # dès 100 Hz
            self.assertLess(ecart[8:28].max(), 1, effets)  # plus bas, une barre ne contient qu'une ou deux raies

    def test_meme_echelle_pour_le_casque_et_le_micro(self):
        self.assertEqual(Analyse(48000)._plage, ECHELLE_VOIX["plage"])


class FausseCapture:
    frequence = 48000

    def __init__(self, journal, son=True, panne=False, perimee=False):
        self.journal, self.son, self.panne, self._perimee = journal, son, panne, perimee
        journal.append("ouvre")

    def lire(self):
        if self.panne:
            raise OSError("débranché")
        return sinus(1000, 48000, 1600, 0.1) if self.son else None

    def perimee(self):
        return self._perimee

    def du_son(self):
        return self.son

    def reprendre(self):
        self.journal.append("reprend")

    def fermer(self):
        self.journal.append("ferme")


class SpectreTest(unittest.TestCase):
    def setUp(self):
        self.journal, self.recus = [], []

    def creer(self, *captures, sommeil=10):
        suite = iter(captures)

        def ouvrir():
            quoi = next(suite, {})
            if isinstance(quoi, Exception):
                raise quoi
            self.capture = FausseCapture(self.journal, **quoi)
            return self.capture
        s = Spectre(self.recus.append, ouvrir, reprise=0.02, sommeil=sommeil)
        self.addCleanup(s.arreter)
        return s

    def attendre(self, condition, delai=5):
        fin = time.monotonic() + delai
        while not condition():
            self.assertLess(time.monotonic(), fin, (self.journal, len(self.recus)))
            time.sleep(0.01)

    def test_rien_n_est_capture_sans_demande(self):
        s = self.creer()
        s.montrer(True)
        self.assertEqual(self.journal, [])

    def test_reduire_arrete_et_restaurer_reprend(self):
        s = self.creer()
        s.regler(40)
        self.attendre(lambda: any(map(any, self.recus)))
        self.assertEqual(len(self.recus[-1]), 40)
        s.montrer(False)
        self.attendre(lambda: self.journal == ["ouvre", "ferme"])
        s.regler(50)  # la page peut encore parler : toujours pas de capture
        time.sleep(0.1)
        self.assertEqual(self.journal, ["ouvre", "ferme"])
        s.montrer(True)
        self.attendre(lambda: self.recus and len(self.recus[-1]) == 50)

    def test_masquer_arrete(self):
        s = self.creer()
        s.regler(40)
        self.attendre(lambda: self.recus)
        s.regler(0)
        self.attendre(lambda: self.journal == ["ouvre", "ferme"])

    def test_silence_n_envoie_qu_une_fois(self):
        s = self.creer({"son": False})
        s.regler(10)
        self.attendre(lambda: self.recus)
        time.sleep(0.3)
        self.assertEqual(self.recus, [[0] * 10])

    def test_ligne_sans_egaliseur(self):
        s = self.creer()
        s.egaliseur(((Bande("peaking", 1000, 12),), 0))
        s.regler(40)
        self.attendre(lambda: self.recus and max(self.recus[-1]) > 200)
        self.assertEqual(len(self.recus[-1]), 80)
        time.sleep(0.5)
        r = self.recus[-1]
        self.assertAlmostEqual((max(r[:40]) - max(r[40:])) * 60 / 255, 12, delta=0.5)
        s.egaliseur(None)
        self.attendre(lambda: len(self.recus[-1]) == 40)

    def test_debranche_puis_rebranche(self):
        s = self.creer({"panne": True}, OSError("aucune sortie"), {})
        s.regler(10)
        self.attendre(lambda: any(map(any, self.recus)))
        self.assertEqual(self.journal, ["ouvre", "ferme", "ouvre"])
        self.assertIn([], self.recus)

    def test_changement_de_sortie(self):
        s = self.creer({"perimee": True}, {})
        s.regler(10)
        self.attendre(lambda: self.journal == ["ouvre", "ferme", "ouvre"])

    def test_long_silence_endort_puis_le_son_reveille(self):
        s = self.creer({"son": False}, sommeil=0.1)
        s.regler(10)
        self.attendre(lambda: self.journal == ["ouvre", "ferme"])
        time.sleep(0.2)
        self.assertEqual(self.journal, ["ouvre", "ferme"])
        self.capture.son = True
        self.attendre(lambda: any(map(any, self.recus)))
        self.assertEqual(self.journal, ["ouvre", "ferme", "reprend"])

    def test_page_bloquee_n_empeche_pas_l_arret(self):
        s = self.creer()
        bloque = threading.Event()
        self.addCleanup(bloque.set)
        s._facteur._envoyer = lambda barres: bloque.wait()
        s.regler(10)
        self.attendre(lambda: self.journal)
        time.sleep(0.1)
        s.regler(0)
        self.attendre(lambda: self.journal == ["ouvre", "ferme"])

    def test_images_en_retard_jetees(self):
        s = self.creer()
        s._facteur._envoyer = lambda barres: (self.recus.append(barres), time.sleep(0.1))
        s.regler(10)
        time.sleep(0.6)
        s.regler(0)
        time.sleep(0.25)
        self.assertLessEqual(len(self.recus), 9)  # 36 analyses, mais aucune file d'attente

    def test_un_seul_fil(self):
        s = self.creer()
        avant = threading.active_count()
        for _ in range(5):
            s.regler(10)
            s.regler(0)
        s.regler(10)
        self.attendre(lambda: self.recus)
        self.assertLessEqual(threading.active_count(), avant + 2)


if __name__ == "__main__":
    unittest.main()
