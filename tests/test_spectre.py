import threading
import time
import unittest

import numpy as np

from onde.config_apo import Bande, Effets, coefficients, filtres, preampli, preampli_voix, volume_percu
from onde.micro import SANS
from onde.spectre import VOIX_NORMALE, Accord, Analyse, Cadrage, Spectre, reponse, taille
from onde.voix import REFERENCES
from tests.voix_fabriquee import fabriquer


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
        a = Analyse(48000, bas=-90)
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
            cible = volume_percu(bandes, effets)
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


def filtrer(x, liste, pre):
    n = 2 * len(x)
    h = np.interp(np.fft.rfftfreq(n, 1 / 48000), np.fft.rfftfreq(taille(48000), 1 / 48000), reponse(liste, 48000))
    return np.fft.irfft(np.fft.rfft(x, n) * h, n)[:len(x)] * 10 ** (pre / 20)


def page_micro(x, bandes, effets):
    """Ce que la page Micro dessine : l'enregistrement après l'égaliseur, puis le micro brut (micro._dessiner)."""
    y, apres, sans, images = filtrer(x, filtres(bandes, effets), preampli_voix(bandes, effets)), Analyse(48000), Analyse(48000), []
    accord = Accord(48000)
    for i in range(0, len(x) - 799, 800):
        apres.ajouter(y[i:i + 800])
        sans.ajouter(x[i:i + 800])
        for a in (apres, sans):
            a.avancer(1 / 60)
        images.append(apres.hauteurs(120, accord.gain(apres.niveaux, sans.niveaux, 1 / 60)) + sans.hauteurs(120, SANS))
    return np.array(images)


def page_casque(x, bandes, effets, volume=0.0):
    """Ce que la page Égaliseur dessine du même son, joué à ce volume (dB) : la capture ne voit que le son égalisé."""
    liste, pre = filtres(bandes, effets), preampli(bandes, effets)
    y, analyse, cadrage = filtrer(x * 10 ** (volume / 20), liste, pre), Analyse(48000), Cadrage(48000)
    applique, images = reponse(liste, 48000) * 10 ** (pre / 20), []
    for i in range(0, len(x) - 799, 800):
        analyse.ajouter(y[i:i + 800])
        analyse.avancer(1 / 60)
        cadrage.suivre(analyse.niveaux, applique, 1 / 60)
        b, s = cadrage.gains(applique)
        images.append(analyse.hauteurs(120, b) + analyse.hauteurs(120, s))
    return np.array(images)


def niveau(x):
    a, c = Analyse(48000), Cadrage(48000)
    for i in range(0, len(x) - 799, 800):
        a.ajouter(x[i:i + 800])
        a.avancer(1 / 60)
        c.suivre(a.niveaux, 1, 1 / 60)
    return c._niveau


class CoteACoteTest(unittest.TestCase):
    """Le même son dans les deux graphiques : la page Égaliseur et la page Micro doivent montrer la même image."""

    @classmethod
    def setUpClass(cls):
        x = fabriquer(REFERENCES["grave"], secondes=16)
        cls.voix = x * 10 ** ((VOIX_NORMALE - niveau(x)) / 20)

    REGLAGES = (([], Effets()), ([Bande("lowshelf", 33, 12), Bande("peaking", 61, 8), Bande("highshelf", 16000, 3.5)], Effets()),
                ([Bande("peaking", 250, -4), Bande("peaking", 4000, 6)], Effets(voix=0.5)))

    def test_meme_image(self):
        for bandes, effets in self.REGLAGES:
            micro = page_micro(self.voix, bandes, effets)[480:]
            for volume in (0, -17, 15):
                ecart = abs(page_casque(self.voix, bandes, effets, volume)[480:].mean(axis=0) - micro.mean(axis=0)) * 60 / 255
                self.assertLess(ecart.max(), 1.6, (bandes, volume, ecart.argmax()))  # dB, sur 60

    def test_ni_preampli_ni_volume_n_ecrasent_les_barres(self):
        (plat, _), (basses, e) = self.REGLAGES[:2]
        a, b = (page_casque(self.voix, l, Effets())[480:, 120:].mean(axis=0) for l in (plat, basses))
        self.assertLess(abs(a - b).max() * 60 / 255, 1)  # la ligne « Sans » ne dépend pas du réglage

    def test_une_musique_occupe_la_hauteur_d_une_voix(self):
        h = np.random.default_rng(5)
        f = np.maximum(np.fft.rfftfreq(16 * 48000, 1 / 48000), 30)
        x = np.fft.irfft(np.fft.rfft(h.standard_normal(16 * 48000)) * f ** -0.7, 16 * 48000)
        musique = page_casque(x / x.std() * 0.15, *self.REGLAGES[1])[480:, :120]
        voix = page_micro(self.voix, [], Effets())[480:, :120]
        utiles = slice(28, 104)  # de 100 Hz à 8 kHz
        ecart = (musique.mean(axis=0)[utiles].mean() - voix.mean(axis=0)[utiles].mean()) * 60 / 255
        self.assertLess(abs(ecart), 8, ecart)
        self.assertGreater(musique.mean(axis=0)[68:104].min(), 40)  # plus rien de vide au-dessus de 1 kHz
        self.assertLess((musique >= 255).mean(), 0.02)

    def test_changer_de_reglage_ne_fait_pas_glisser_la_ligne_sans(self):
        c, plat, fort = Cadrage(48000), np.ones(2049), np.full(2049, 10 ** (-17 / 20))
        son = np.full(2049, 1e-3)
        for _ in range(600):
            c.suivre(son, plat, 1 / 60)
        avant = c.gains(plat)[1] * son
        np.testing.assert_allclose(c.gains(fort)[1] * son * fort, avant)
        np.testing.assert_allclose(c.gains(fort)[0] * son * fort, c.gains(plat)[0] * son)

    def test_un_debut_presque_muet_ne_compte_pas(self):
        """Du bruit de fond avant la musique tenait l'image 20 dB trop haut pendant plusieurs secondes."""
        c, fort, faible = Cadrage(48000), np.full(2049, 1e-3), np.full(2049, 1e-5)
        c.suivre(fort, 1, 1)
        juste = c._niveau
        for debut, puis, delai in ((faible, fort, 1), (fort, faible, 200)):  # une musique plus faible est suivie après 3 s
            c = Cadrage(48000)
            for son, n in ((debut, 300), (puis, delai)):
                for _ in range(n):
                    c.suivre(son, 1, 1 / 60)
            self.assertAlmostEqual(c._niveau, juste - (0 if puis is fort else 40), delta=0.01)

    def test_au_micro_un_profil_courant_garde_sa_hauteur(self):
        """Le micro n'est recadré que si son préampli l'a baissé : à plat, 6 dB exactement, comme la ligne « Sans »."""
        a, x = Accord(48000), np.full(2049, 1e-3)
        self.assertAlmostEqual(a.gain(x / 2, x, 1 / 60) * 0.5, SANS)
        self.assertAlmostEqual(a.gain(x * 1e-4, x * 1e-4, 1 / 60) * 0.5, SANS)  # le bruit de la pièce ne change rien

    def test_silence_ne_monte_pas_l_image(self):
        c = Cadrage(48000)
        c.suivre(np.full(2049, 1e-3), 1, 1)
        avant = c._niveau
        for _ in range(600):
            c.suivre(np.full(2049, 1e-9), 1, 1 / 60)
        self.assertEqual(c._niveau, avant)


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
        self.attendre(lambda: self.recus and max(self.recus[-1]) > 100)
        self.assertEqual(len(self.recus[-1]), 80)
        time.sleep(1.2)
        r = self.recus[-1]
        # Un son pur à 1 kHz : les deux tracés sont au même volume à l'oreille, donc à la même hauteur.
        self.assertAlmostEqual((max(r[:40]) - max(r[40:])) * 60 / 255, 0, delta=0.7)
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
