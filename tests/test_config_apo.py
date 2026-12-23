import json
import math
import re
import unittest
from pathlib import Path

from onde.config_apo import NIVEAU_VOIX, OREILLE, PAROLE, Bande, Effets, causes, doser_basses, filtres, gain_db, generer, preampli, preampli_voix, volume_percu
from onde import profils
from onde.profils import FOURNIS, bandes_du_profil


def lignes(texte, debut):
    return [l for l in texte.splitlines() if l.startswith(debut)]


class Filtres(unittest.TestCase):
    def test_chaque_type_a_son_code_equalizer_apo(self):
        texte = generer([
            Bande("lowshelf", 32, 2, 1),
            Bande("peaking", 1000, -1.5, 1.4),
            Bande("highshelf", 16000, 1, 1),
        ])
        self.assertEqual(lignes(texte, "Filter"), [
            "Filter: ON LSC Fc 32 Hz Gain 2 dB Q 0.707",
            "Filter: ON PK Fc 1000 Hz Gain -1.5 dB Q 1.4",
            "Filter: ON HSC Fc 16000 Hz Gain 1 dB Q 0.707",
        ])

    def test_une_bande_a_zero_n_est_pas_ecrite(self):
        self.assertEqual(lignes(generer([Bande("peaking", 1000, 0, 1)]), "Filter"), [])

    def test_jamais_trois_decimales_dans_une_frequence(self):
        # Equalizer APO lit « 32.125 » comme 32 125 Hz (séparateur de milliers).
        texte = generer([Bande("peaking", 32.125, 3, 1)])
        self.assertIn("Fc 32.1 Hz", texte)

    def test_valeurs_refusees(self):
        for bande in (
            Bande("notch", 1000, 1, 1),
            Bande("peaking", 10, 1, 1),
            Bande("peaking", 20001, 1, 1),
            Bande("peaking", 1000, 12.5, 1),
            Bande("peaking", 1000, math.nan, 1),
            Bande("peaking", 1000, 1, 0),
        ):
            with self.subTest(bande=bande), self.assertRaises(ValueError):
                generer([bande])


class VolumePercu(unittest.TestCase):
    def test_le_son_sans_effet_est_seulement_baisse(self):
        self.assertEqual(volume_percu([]), 0)
        self.assertEqual(volume_percu([Bande("peaking", 1000, -12, 0.3)]) < -3, True)  # préampli nul : la bande baisse le volume
        for nom in FOURNIS:
            b = bandes_du_profil(nom)
            for effets in (Effets(), Effets(1, 1, 1), Effets(basses=1), Effets(voix=1, style="sobre")):
                with self.subTest(nom, effets=effets):
                    self.assertLessEqual(volume_percu(b, effets), 0)  # donc jamais de saturation
            if nom != "Plat":
                self.assertGreater(volume_percu(b), preampli(b))  # au même préampli, le son sans effet paraîtrait plus faible

    def test_aucun_profil_du_casque_n_etouffe(self):
        """Voix (1 à 4 kHz) par rapport à Plat, à volume perçu égal. L'ancien « Basses » perdait 3,5 dB."""
        for nom in FOURNIS:
            b = bandes_du_profil(nom)
            voix = sum(gain_db(x, 1000 * 4 ** (i / 40)) for x in b for i in range(41)) / 41
            with self.subTest(nom):
                self.assertGreater(voix + preampli(b) - volume_percu(b), -2)


class EffetsAudio(unittest.TestCase):
    def test_basses_et_voix_claire(self):
        texte = generer([], Effets(basses=0.5, voix=1))
        self.assertEqual(lignes(texte, "Filter"), [
            "Filter: ON LSC Fc 90 Hz Gain 4.5 dB Q 0.707",
            "Filter: ON PK Fc 3000 Hz Gain 8 dB Q 0.8",
        ])

    def test_elargissement_sans_espace_dans_une_affectation(self):
        texte = generer([], Effets(largeur=0.5))
        self.assertEqual(lignes(texte, "Copy"), ["Copy: L=1.25*L+-0.25*R R=-0.25*L+1.25*R"])

    def test_pas_de_copy_sans_elargissement(self):
        self.assertEqual(lignes(generer([]), "Copy"), [])

    def test_intensite_hors_de_0_1_refusee(self):
        for v in (-0.1, 1.1, math.nan):
            with self.subTest(v=v), self.assertRaises(ValueError):
                generer([], Effets(basses=v))


class Preampli(unittest.TestCase):
    def test_nul_a_plat_et_quand_tout_baisse(self):
        self.assertEqual(preampli([]), 0)
        self.assertEqual(preampli([Bande("peaking", 1000, -6, 1)]), 0)

    def test_compense_une_cloche_seule(self):
        self.assertAlmostEqual(preampli([Bande("peaking", 1000, 6, 1)]), -6, delta=0.11)

    def test_compense_une_cloche_etroite_entre_deux_points_de_mesure(self):
        self.assertLessEqual(preampli([Bande("peaking", 1013, 12, 8)]), -12)

    def test_styles_de_voix(self):
        attendu = {
            ("grave", 1): ["PK Fc 160 Hz Gain 5 dB Q 0.8", "HSC Fc 5000 Hz Gain -3 dB Q 0.707"],
            ("grave", 0.5): ["PK Fc 160 Hz Gain 2.5 dB Q 0.8", "HSC Fc 5000 Hz Gain -1.5 dB Q 0.707"],
            ("sobre", 1): ["PK Fc 3500 Hz Gain -4 dB Q 0.8", "HSC Fc 8000 Hz Gain -4 dB Q 0.707"],
            ("sobre", 0): [],
        }
        for (style, v), filtres in attendu.items():
            lignes = generer([], Effets(voix=v, style=style)).splitlines()
            self.assertEqual([x[11:] for x in lignes if x.startswith("Filter")], filtres)
        self.assertRaises(ValueError, generer, [], Effets(style="?"))

    def test_preampli_des_voix(self):
        self.assertAlmostEqual(preampli([], Effets(voix=1, style="grave")), -5, delta=0.11)
        self.assertEqual(preampli([], Effets(voix=1, style="sobre")), 0)
        # Une voix sobre laisse de la marge là où l'égaliseur monte, et n'en invente pas ailleurs.
        self.assertGreater(preampli([Bande("peaking", 3500, 6, 0.8)], Effets(voix=1, style="sobre")), -3)
        self.assertAlmostEqual(preampli([Bande("peaking", 100, 6)], Effets(voix=1, style="sobre")), -6, delta=0.11)

    def test_compte_les_effets(self):
        self.assertAlmostEqual(preampli([], Effets(basses=1)), -9, delta=0.11)

    def test_bandes_et_effets_se_cumulent(self):
        self.assertLess(preampli([Bande("peaking", 3000, 6, 1)], Effets(voix=1)), -13.9)

    def test_elargissement_compte_au_pire_cas(self):
        # Gauche et droite en opposition : le niveau est multiplié par 1 + v.
        self.assertAlmostEqual(preampli([], Effets(largeur=1)), -6.02, delta=0.11)

    def test_suffit_aussi_aux_autres_frequences_d_echantillonnage(self):
        # Equalizer APO calcule à la fréquence de la sortie ; à 192 kHz les cloches aiguës se cumulent plus.
        bandes = [Bande("peaking", f, 12, 1) for f in (4000, 8000, 16000)]
        for fe in (44100, 48000, 96000, 192000):
            with self.subTest(fe=fe):
                pic = max(sum(gain_db(b, f, fe) for b in bandes) for f in range(2000, 21000, 50))
                self.assertLessEqual(preampli(bandes) + pic, 0.01)

    def test_arrondi_toujours_vers_le_bas(self):
        p = preampli([], Effets(largeur=1))
        self.assertLessEqual(p, -20 * math.log10(2))


class Fichier(unittest.TestCase):
    def test_comparer_sans_effet_ne_traite_rien(self):
        texte = generer(bandes_du_profil("Basses"), Effets(1, 1, 1), actif=False)
        self.assertEqual([l for l in texte.splitlines() if not l.startswith("#")], [])

    def test_le_preampli_precede_les_filtres(self):
        commandes = [l.split(":")[0] for l in generer(bandes_du_profil("Musique")).splitlines()
                     if not l.startswith("#")]
        self.assertEqual(commandes[:2], ["If", "Preamp"])
        self.assertEqual(commandes.count("Preamp"), 1)

    def test_les_micros_sont_exclus(self):
        # Equalizer APO applique aussi la config aux entrées audio où il est activé.
        texte = generer(bandes_du_profil("Musique"), Effets(largeur=1))
        commandes = [l for l in texte.splitlines() if not l.startswith("#")]
        self.assertEqual(commandes[0], 'If: stage != "capture"')
        self.assertEqual(commandes[-1], "EndIf:")

    def test_micro_a_basse_frequence(self):
        b = [Bande("peaking", 1000, 12), Bande("highshelf", 16000, 12), Bande("peaking", 7000, 12)]
        guid = "{7b0f79ed-89d8-4c19-8a0a-4d59b014b70a}"
        texte = generer(b, micro=guid, fe=16000)
        self.assertNotIn("16000", texte)  # filtre impossible, donc instable
        pire = max(sum(gain_db(x, f, 16000) for x in (b[0], b[2])) for f in range(50, 8000, 10))
        self.assertLessEqual(pire + preampli(b, fe=16000), 0.05)

    def test_micro_identifiant_verifie(self):
        with self.assertRaises(ValueError):
            generer([], micro="{x}\nInclude: autre.txt")

    def test_ascii_et_point_decimal(self):
        for nom in FOURNIS:
            with self.subTest(nom=nom):
                texte = generer(bandes_du_profil(nom), Effets(0.25, 0.4, 0.35))
                self.assertTrue(texte.isascii())
                self.assertNotIn(",", texte.split("\n", 1)[1])


class Courbe(unittest.TestCase):
    def test_gain_au_centre_d_une_cloche(self):
        self.assertAlmostEqual(gain_db(Bande("peaking", 1000, 6, 1), 1000), 6, places=6)

    def test_plateaux_moitie_du_gain_a_la_frequence_centrale(self):
        for t in ("lowshelf", "highshelf"):
            with self.subTest(t=t):
                self.assertAlmostEqual(gain_db(Bande(t, 1000, 6, 1), 1000), 3, places=3)

    def test_plateaux_du_bon_cote(self):
        self.assertAlmostEqual(gain_db(Bande("lowshelf", 1000, 6, 1), 20), 6, places=2)
        self.assertAlmostEqual(gain_db(Bande("lowshelf", 1000, 6, 1), 20000), 0, places=2)
        self.assertAlmostEqual(gain_db(Bande("highshelf", 1000, 6, 1), 20), 0, places=2)
        self.assertAlmostEqual(gain_db(Bande("highshelf", 1000, 6, 1), 20000), 6, places=2)


class VolumeDeLaVoix(unittest.TestCase):
    def test_meme_volume_et_jamais_de_saturation(self):
        def voix(b, pre, fe):
            e = lambda g: sum(10 ** ((n + gain_db(OREILLE, f) + g(f)) / 10) for f, n in PAROLE.items())
            return pre + 10 * math.log10(e(lambda f: sum(gain_db(x, f, fe) for x in b)) / e(lambda f: 0))
        types = ["lowshelf"] + ["peaking"] * 8 + ["highshelf"]
        for k in (0, 0.5, 1, 1.5):
            for nom, gains in profils.MICRO.items():
                with self.subTest(nom=nom, k=k):
                    b = [Bande(t, f, max(-12, min(12, g * k))) for t, f, g in zip(types, profils.FREQUENCES, gains)]
                    pre = preampli_voix(b, fe=48000)
                    self.assertLessEqual(max(sum(gain_db(x, f) for x in b) for f in range(20, 20000, 40)) + pre, 0.05)
                    niveau = voix(b, pre, 48000)
                    self.assertLess(niveau, NIVEAU_VOIX + 0.06)
                    if k <= 1:
                        self.assertAlmostEqual(niveau, NIVEAU_VOIX, delta=0.4)  # Radio : 0,34 dB, inaudible

    def test_ecrit_pour_le_micro_seulement(self):
        guid = "{7b0f79ed-89d8-4c19-8a0a-4d59b014b70a}"
        self.assertIn("Preamp: -6 dB", generer([], micro=guid, fe=48000))
        self.assertIn("Preamp: 0 dB", generer([]))
        self.assertNotIn("Preamp", generer([], actif=False, micro=guid))  # Onde quitté : micro brut


class Graves(unittest.TestCase):
    def total(self, bandes, effets, siens=()):
        return max(sum(gain_db(b, f) for b in filtres([*bandes, *siens], effets)) for f in range(5, 250))

    def test_le_cumul_s_arrete_a_12_db(self):
        basses, correction = bandes_du_profil("Basses"), (Bande("peaking", 63, 5),)
        for bandes in (basses, [Bande("lowshelf", 33, 11)]):
            for voulu in (0.55, 1):
                e = doser_basses(bandes, Effets(voulu, 0.6, style="grave"))
                self.assertLessEqual(self.total(bandes, e), 12.01)
                self.assertTrue(0 < e.basses <= voulu)
                p = doser_basses(bandes, Effets(voulu, propres=(("x", correction),)))
                # Bandes et correction peuvent dépasser seules : l'effet n'ajoute alors rien.
                self.assertLessEqual(self.total(bandes, p, correction), max(12.01, self.total(bandes, Effets(), correction)))
        self.assertGreater(self.total(basses, doser_basses(basses, Effets(1))), 11.7)  # pas plus réduit que nécessaire

    def test_ne_touche_que_l_effet(self):
        plat = bandes_du_profil("Plat")
        for e in (Effets(), Effets(1), Effets(0.37, 1, 1)):
            self.assertEqual(doser_basses(plat, e), e)
        fortes = [Bande("lowshelf", 33, 12), Bande("peaking", 61, 8)]
        self.assertEqual(doser_basses(fortes, Effets(0.55)).basses, 0)
        aigus = [Bande("peaking", 4000, 12), Bande("peaking", 4100, 12)]  # au-dessus de 12 dB, mais pas dans les graves
        self.assertEqual(doser_basses(aigus, Effets(1)).basses, 1)

    def test_causes(self):
        bandes = bandes_du_profil("Basses")
        c = dict(causes(bandes, Effets(1, largeur=1), bandes))
        self.assertEqual(c["bandes"], -preampli(bandes))
        self.assertAlmostEqual(c["largeur"], 6, delta=0.15)
        e = doser_basses(bandes, Effets(1))
        self.assertAlmostEqual(c["basses"], preampli(bandes) - preampli(bandes, e), delta=0.1)
        self.assertNotIn("voix", c)
        siens = [Bande("peaking", 4000, 6)]
        self.assertIn("correction", dict(causes([], Effets(propres=(("x", siens),)), siens)))


class Profils(unittest.TestCase):
    def test_dix_bandes_plateaux_aux_extremites(self):
        self.assertEqual(len(FOURNIS), 8)
        page = (Path(profils.__file__).parent / "web" / "index.html").read_text("utf-8")
        for nom, attendus in (("P", FOURNIS), ("PM", profils.MICRO)):  # la page et Python disent la même chose
            js = re.search(rf"const {nom}=(\{{.*?\}})", page)[1].replace("P.Plat", str([0] * 10))
            js = re.sub(r"(?<=[\[,-])\.", "0.", js).replace("'", '"')
            self.assertEqual({k: tuple(v) for k, v in json.loads(js).items()}, attendus)
        for nom in FOURNIS:
            b = bandes_du_profil(nom)
            self.assertEqual([x.type for x in b], ["lowshelf"] + ["peaking"] * 8 + ["highshelf"])


if __name__ == "__main__":
    unittest.main()
