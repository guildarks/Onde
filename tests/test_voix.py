import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from onde import voix
from onde.api import Api
from onde.config_apo import Bande, Effets, filtres
from onde.correction import FREQUENCES, bandes
from onde.micro import Micro, filtrer
from onde.voix import BARRES, CENTRES, REFERENCES, MaVoix, analyser, au_meme_volume, doser, spectre, portrait, reference
from tests.test_micro import FausseEntree
from tests.voix_fabriquee import fabriquer

MICRO, AUTRE = "{11111111-1111-1111-1111-111111111111}", "{22222222-2222-2222-2222-222222222222}"
F = np.array(CENTRES)


def courbe(gains, f):
    return float(voix._courbe(bandes(gains), [f])[0])


def monte(f0, pente, bas=-99, haut=99):
    return lambda f: float(np.clip(pente * np.log2(f / f0), bas, haut)) if f > f0 else 0.0


class Reference(unittest.TestCase):
    def test_une_voix_au_spectre_de_reference_donne_zero_partout(self):
        """Le test demandé : même unité des deux côtés, donc aucune correction."""
        for genre, reference in REFERENCES.items():
            for fe in (16000, 44100, 48000):
                with self.subTest(genre=genre, fe=fe):
                    x = fabriquer(reference, fe, graine=fe)
                    self.assertEqual(analyser(x, fe, genre)["gains"], [0.0] * 9)

    def test_ecart_brut_avant_la_marge_naturelle(self):
        """La marge de 1,5 dB pourrait cacher une erreur d'unité : l'écart est donc contrôlé avant elle, bande par bande."""
        for genre, reference in REFERENCES.items():
            v = np.mean([spectre(fabriquer(reference, graine=g), 48000)[0] for g in range(4)], axis=0)
            f = np.arange(60, 20000.0)  # ce que la voix fabriquée contient vraiment : la référence, reliée entre ses points
            p = 10 ** (np.interp(np.log2(f), np.log2(F), reference) / 10)
            exact = np.array([p[(f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))].mean() for c in F])
            e = 10 * np.log10(v / exact)
            e -= e[(F >= 300) & (F <= 3000)].mean()
            self.assertLess(abs(e[F >= 200]).max(), 0.4, genre)
            self.assertLess(abs(10 * np.log10(exact) - np.array(reference))[F >= 200].max(), 1.3)
            # En niveaux par tiers d'octave, l'écart serait de 3 dB par octave.
            bande = e + 10 * np.log10(F)
            self.assertGreater(np.ptp(bande[(F >= 200) & (F <= 8000)]), 12)

    def test_valeurs_publiees(self):
        """Converties en tiers d'octave, elles redonnent les niveaux de parole déjà utilisés par Onde, à 1 dB près dès 200 Hz."""
        from onde.config_apo import PAROLE
        e = np.array([m + 10 * np.log10(0.2316 * f) - PAROLE[f] for f, m in zip(CENTRES, REFERENCES["moyenne"]) if f >= 200])
        self.assertLess(np.ptp(e), 1.0)


class Dessin(unittest.TestCase):
    def test_une_voix_de_reference_suit_sa_ligne(self):
        for genre in REFERENCES:
            for fe in (16000, 48000):
                voix, ligne = portrait(fabriquer(REFERENCES[genre], fe=fe), fe), reference(genre, fe)
                ecarts = [(v - r) * 60 / 255 for v, r in zip(voix, ligne) if r is not None and v > 0]
                self.assertGreater(len(ecarts), 40)
                milieu = np.median(ecarts)
                self.assertLess(max(abs(e - milieu) for e in ecarts), 1.5, (genre, fe))

    def test_hors_des_mesures_rien_n_est_trace(self):
        ligne = reference("moyenne", 16000)
        f = [20 * 1000 ** ((i + 0.5) / BARRES) for i in range(BARRES)]
        self.assertTrue(all((r is None) == (x < 100 or x > 16000 / 2.2) for r, x in zip(ligne, f)))


class Analyse(unittest.TestCase):
    def test_corrige_les_tendances_et_laisse_le_reste(self):
        lire = lambda **k: analyser(fabriquer(REFERENCES["grave"], **k), 48000, "grave")["gains"]  # noqa: E731
        sourde = lire(monter=monte(1000, -5, bas=-10))
        self.assertGreater(courbe(sourde, 4000), 3)
        self.assertLess(abs(courbe(sourde, 400)), 1)
        self.assertEqual(lire(monter=lambda f: 6 * np.exp(-0.5 * (np.log2(f / 1000) / 0.12) ** 2)), [0.0] * 9)  # un pic étroit
        enorme = lire(monter=monte(500, -9, bas=-30))
        self.assertLessEqual(max(abs(courbe(enorme, f)) for f in range(60, 12000, 40)), 6.05)

    def test_ne_monte_jamais_une_zone_de_bruit(self):
        for nom, k in {"coupé": {"monter": lambda f: -80.0 * (f > 4000)}, "souffle": {"monter": monte(1000, -11, bas=-22), "bruit": 1.5e-3}}.items():
            x = fabriquer(REFERENCES["grave"], **k)
            v, b, _, _ = spectre(x, 48000)
            g = analyser(x, 48000, "grave")["gains"]
            vides = F[(v < 10 * b) & (F > 200)]
            self.assertTrue(len(vides), nom)
            self.assertLessEqual(max(courbe(g, f) for f in vides), 0.4, nom)
            self.assertLessEqual(max(courbe(g, f) for f in (50, 80, 120)), 0.4, nom)

    def test_dit_quoi_changer(self):
        for probleme, k in {"faible": {"niveau": 0.002, "bruit": 1e-5}, "bruit": {"bruit": 0.03}, "sature": {"niveau": 0.6}, "court": {"secondes": 7}}.items():
            self.assertEqual(analyser(np.clip(fabriquer(REFERENCES["grave"], **k), -1, 1), 48000, "grave"), {"probleme": probleme})
        self.assertEqual(analyser(np.zeros(48000 * 15, np.float32), 48000, "grave"), {"probleme": "rien"})

    def test_avec_un_style_12_db_au_plus(self):
        gains = [0, 0, 0, -6, 0, 0, 0, 6, 3]
        style = [Bande("peaking", 4000, 10), Bande("peaking", 250, -9)]
        siens = doser(gains, style, Effets())
        self.assertTrue(siens)
        seul, tout = voix._courbe(filtres(style, Effets())), voix._courbe([*style, *siens])
        self.assertTrue(np.all(abs(tout) <= np.maximum(12, abs(seul)) + 0.06))
        self.assertEqual([b.g for b in doser(gains, [], Effets())], [-6, 6, 3])  # seul : entier

    def test_avant_et_apres_au_meme_volume(self):
        x = fabriquer(REFERENCES["grave"], niveau=0.1, monter=monte(1000, -5, bas=-10))
        avant, apres = au_meme_volume(x, 48000, [0, 0, 0, 0, 0, 0, 0, 6, 3], filtrer)
        niveaux = [10 * np.log10(np.nansum(spectre(y, 48000)[0] * F * [10 ** (voix._courbe([voix.OREILLE], [f])[0] / 10) for f in F])) for y in (avant, apres)]
        self.assertAlmostEqual(*niveaux, delta=0.4)
        self.assertLessEqual(max(abs(avant).max(), abs(apres).max()), abs(x).max() * 1.01)


class Lecteur(FausseEntree):
    """Rejoue une lecture, dix fois plus vite."""
    son = None

    def lire(self):
        self.place = getattr(self, "place", 0)
        x = np.resize(self.son[self.place:self.place + 4800], 4800).copy()
        self.place = (self.place + 4800) % (len(self.son) - 4800)
        return [(x, time.perf_counter(), float(abs(x).max()))]


class Page(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "config.txt").write_text("Include: onde.txt\nInclude: onde-micro.txt\n")
        Lecteur.son = fabriquer(REFERENCES["grave"], monter=monte(1000, -5, bas=-10))

        class Essai:
            sans_appels, meme_micro, panne, entrees, blocs = True, True, False, [], []
        self.etats = []
        self.m = Micro(self.etats.append, entree=lambda brut=False, appels=False: Lecteur(Essai, brut, appels), sortie=lambda fe: self.fail("rien ne doit être joué"), duree=1.5)
        self.addCleanup(self.m.arreter)
        self.micro = {"guid": MICRO, "nom": "Micro", "frequence": 48000, "apo": True, "appels": None}
        self.api = Api(self.d / "reglages.json", trouver_apo=lambda: self.d, lire_sortie=lambda: None, lire_micro=lambda: self.micro, micro=self.m)
        self.etat = {"b": [{"t": "peaking", "f": 1000, "g": 2, "q": 1}], "fx": [[False, 0]] * 3, "by": False, "preset": ""}

    def attendre(self, c):
        fin = time.time() + 15
        while not c():
            self.assertLess(time.time(), fin, "trop long")
            time.sleep(0.02)

    def config(self):
        self.api.appliquer_micro(self.etat)
        return (self.d / "onde-micro.txt").read_text()

    def test_lire_garder_couper_et_oublier(self):
        avant = self.config()
        self.m.afficher(True)
        self.attendre(lambda: self.etats and self.etats[-1]["ouvert"])
        self.api.calibrer_voix("grave")
        self.attendre(lambda: self.etats[-1].get("calibrage"))
        self.assertGreater(self.etats[-1]["calibrage"]["gains"][7], 2)
        self.assertEqual(self.config(), avant)  # rien n'est appliqué avant l'accord
        self.assertEqual(self.api.regler_ma_voix("garder")["ma_voix"]["actif"], True)
        apres = self.config()
        self.assertIn("Fc 4000 Hz", apres)
        self.assertIn("Fc 1000 Hz Gain 2 dB", apres)
        self.assertIn(f"Device: {MICRO}", apres)
        self.api.brancher_micro(self.etat)
        self.assertEqual((self.d / "onde-micro.txt").read_text(), apres)
        self.assertEqual({f.name for f in self.d.iterdir()}, {"config.txt", "onde-micro.txt", "ma-voix.json"} | {f.name for f in self.d.glob("*.onde-*")} | {f.name for f in self.d.glob("config*")})  # jamais le son
        # Ni sans effet, ni sur un autre micro.
        self.assertFalse(self.api._avec_ma_voix({**self.etat, "by": True}, [], Effets(), self.micro)[1].propres)
        self.micro = {**self.micro, "guid": AUTRE}
        self.assertEqual(self.config(), avant.replace(MICRO, AUTRE))
        self.assertIn("erreur", self.api.regler_ma_voix("garder"))
        self.micro = {**self.micro, "guid": MICRO}
        self.api.regler_ma_voix("couper")
        self.assertEqual(self.config(), avant)
        self.assertEqual(len(MaVoix(self.d).etat(MICRO)["gains"]), len(FREQUENCES))
        self.m.afficher(False)  # quitter la page efface la lecture et sa proposition
        self.attendre(lambda: not self.etats[-1]["ouvert"])
        self.assertIsNone(self.m.calibrage)
        self.assertIn("erreur", self.api.ajuster_voix([0.0] * 9))
        self.assertIsNone(self.api.dessin_voix("grave")["voix"])
        self.api.regler_ma_voix("supprimer")
        self.assertIsNone(MaVoix(self.d).etat(MICRO))

    def test_deplacer_les_points_avant_de_garder(self):
        avant = self.config()
        self.m.afficher(True)
        self.attendre(lambda: self.etats and self.etats[-1]["ouvert"])
        self.assertIn("erreur", self.api.ajuster_voix([1.0] * 9))  # pas encore de lecture
        self.api.calibrer_voix("grave")
        self.attendre(lambda: self.etats[-1].get("calibrage"))
        dessin = self.api.dessin_voix("grave")
        self.assertEqual((len(dessin["voix"]), len(dessin["reference"])), (BARRES, BARRES))
        for faux in ([0.0] * 8, [7.0] + [0.0] * 8, [float("nan")] * 9):
            self.assertIn("erreur", self.api.ajuster_voix(faux))
        gains = [0, 0, 0, 1.5, 0, 0, -2, 3, 0]
        self.api.ajuster_voix(gains)
        self.assertEqual(self.config(), avant)
        self.assertEqual(self.api.regler_ma_voix("garder")["ma_voix"]["gains"], gains)
        self.assertIn("Fc 2000 Hz Gain -2 dB", self.config())


if __name__ == "__main__":
    unittest.main()
