import json
import math
import re
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from onde.api import Api, _lire_reglage
from onde.config_apo import Bande, Effets, filtres, gain_db, generer, preampli, volume_percu
from onde.correction import BASE, FREQUENCES, LIMITE, Corrections, bandes
from tests.moteur_apo import lignes_actives

RACINE = Path(__file__).resolve().parent.parent
CASQUE, ECRAN = "{11111111-1111-1111-1111-111111111111}", "{22222222-2222-2222-2222-222222222222}"
PERSO = ["Marque", "Essai 1", "", "casque", "moi", [0, 0, -4, 0, 3, 0, 0, 0, -2], False, {"usb": "1234:abcd", "k": 100}]
ETAT = {"b": [{"t": "peaking", "f": 1000, "g": 6, "q": 1}], "fx": [[False, 0]] * 3, "by": False}


def courbe(liste):
    return [sum(gain_db(b, 20 * 2 ** (k / 12)) for b in liste) for k in range(120)]


class Base(unittest.TestCase):
    """Ce qui est livré à tout le monde."""

    def setUp(self):
        self.texte = BASE.read_text("utf-8")
        self.casques = json.loads(self.texte)["casques"]

    def test_chaque_correction_respecte_les_limites(self):
        self.assertGreater(len(self.casques), 400)
        for c in self.casques:
            y = courbe(bandes(c[5]))
            with self.subTest(c[:3]):
                self.assertLessEqual(max(map(abs, y)), LIMITE + 0.06)
                self.assertLessEqual(max(abs(b - a) for a, b in zip(y, y[1:])) * 12, 9.1)
                self.assertLessEqual(preampli(bandes(c[5])) + max(y), 0.01)
                self.assertIn(c[4], ("oratory1990", "RTINGS"))
                self.assertIn(c[3], ("casque", "écouteurs"))
        self.assertEqual(len({tuple(c[:3]) for c in self.casques}), len(self.casques))

    def test_seulement_des_fiches_a_licence_libre(self):
        """Les corrections personnelles restent dans les réglages de chacun."""
        self.assertEqual({c[4] for c in self.casques}, {"oratory1990", "RTINGS"})
        self.assertEqual({f.name for f in BASE.parent.iterdir()}, {"corrections.json", "LICENCE.txt"})
        self.assertEqual([f for f in RACINE.rglob("corrections-perso*") if not {".venv", "build"} & set(f.parts)], [])
        self.assertNotIn("perso", (RACINE / "onde.spec").read_text("utf-8"))

    def test_licence_et_auteurs(self):
        licence = (BASE.parent / "LICENCE.txt").read_text("utf-8")
        for mot in ("CC BY-SA 4.0", "oratory1990", "RTINGS", "https://github.com/opra-project/OPRA", "MODIFICATIONS", "ShareAlike 4.0"):
            self.assertIn(mot, licence)
        self.assertRegex(json.loads(self.texte)["version"], r"^[0-9a-f]{40}$")


class Choix(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "corrections-perso.json").write_text(json.dumps({"casques": [PERSO, ["abîmé"], [*PERSO[:5], [99] * 9, True]]}), "utf-8")
        self.c = Corrections(self.d)

    def noms(self, texte):
        return [f"{c['marque']} {c['modele']}" for c in self.c.chercher(texte)["trouves"]]

    def test_recherche(self):
        self.assertEqual(self.noms("steelseries nova pro")[0].split()[0], "SteelSeries")
        self.assertIn("Beyerdynamic DT 990 Pro", self.noms("bayerdynamic dt990"))
        self.assertTrue(self.c.chercher("beyerdynamic dt990")["proches"])
        self.assertEqual(self.noms("k702"), self.noms("AKG K 702"))
        # Un autre numéro est un autre casque : jamais proposé.
        self.assertEqual(self.noms("sony wh1000xm4"), [])
        self.assertEqual(self.noms("zzzz"), [])
        self.assertEqual(self.noms("  "), [])
        self.assertTrue(all("source" in c and "usb" not in c for c in self.c.chercher("sony")["trouves"]))

    def test_reconnu_seulement_si_certain(self):
        cle = "Marque|Essai 1|"
        self.assertEqual(self.c.reconnaitre((0x1234, 0xABCD), "autre nom"), cle)
        self.assertEqual(self.c.reconnaitre(None, "marque essai 1"), cle)
        self.assertIsNone(self.c.reconnaitre((0x1234, 0xABCE), "Marque Essai"))
        self.assertIsNone(self.c.reconnaitre(None, "Beyerdynamic DT990"))  # deux fiches possibles

    def test_choix_garde_par_sortie(self):
        self.c.choisir(CASQUE, "Marque|Essai 1|")
        self.assertEqual((self.c.etat(CASQUE)["k"], self.c.etat(CASQUE)["actif"]), (100, False))  # jamais activée toute seule
        self.assertEqual(self.c.poses(), ())
        self.c.regler(CASQUE, k=50, actif=True)
        relu = Corrections(self.d)
        self.assertEqual(relu.poses(), ((CASQUE, tuple(bandes(PERSO[5], 0.5))),))
        self.assertIsNone(relu.etat(ECRAN))
        relu.choisir(ECRAN, relu.chercher("sennheiser hd800s")["trouves"][0]["cle"])
        self.assertEqual(relu.etat(ECRAN)["k"], 50)
        self.assertRaises(ValueError, relu.choisir, CASQUE, "inconnu")
        (self.d / "corrections-perso.json").unlink()
        self.assertTrue(Corrections(self.d).etat(CASQUE)["absent"])
        self.assertEqual(Corrections(self.d).poses(), ())


class Applique(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "config.txt").write_text("Include: onde.txt\nInclude: onde-micro.txt\n")
        (self.d / "onde-micro.txt").write_text("#\n")
        (self.d / "corrections-perso.json").write_text(json.dumps({"casques": [PERSO]}), "utf-8")
        self.sortie = {"guid": CASQUE, "nom": "Casque", "ecran": False}
        self.api = Api(self.d / "reglages.json", trouver_apo=lambda: self.d, lire_sortie=lambda: self.sortie,
                       lire_micro=lambda: None, trouver_casque=lambda: None, dire_courbe=lambda c: setattr(self, "ligne", c))

    def recu(self, sortie, etage="post-mix"):
        """(préampli total, courbe) appliqués à cet appareil."""
        l = lignes_actives(self.d, sortie, etage)
        b = [m for c, v in l if c == "Filter" and (m := re.fullmatch(r"ON (\w+) Fc (\S+) Hz Gain (\S+) dB Q (\S+)", v))]
        types = {"PK": "peaking", "LSC": "lowshelf", "HSC": "highshelf"}
        return sum(float(v.split()[0]) for c, v in l if c == "Preamp"), courbe([Bande(types[m[1]], *map(float, m.groups()[1:])) for m in b])

    def test_pour_sa_sortie_seulement(self):
        self.api.appliquer(ETAT)
        avant = (self.d / "onde.txt").read_bytes()
        self.api.regler_correction("choisir", "Marque|Essai 1|")
        self.api.appliquer(ETAT)
        self.assertEqual((self.d / "onde.txt").read_bytes(), avant)  # choisi, pas encore activé : rien ne change
        self.api.regler_correction("activer", True)
        p = self.api.appliquer(ETAT)["preampli"]
        pre, y = self.recu(CASQUE)
        tout = [Bande("peaking", 1000, 6), *bandes(PERSO[5])]
        self.assertAlmostEqual(pre, p)
        self.assertAlmostEqual(p, preampli(tout))
        self.assertLessEqual(pre + max(y), 0.01)
        self.assertTrue(all(math.isclose(a, b, abs_tol=0.01) for a, b in zip(y, courbe(tout))))
        pre, y = self.recu(ECRAN)  # l'écran ne reçoit que le profil
        self.assertAlmostEqual(pre, preampli([Bande("peaking", 1000, 6)]))
        self.assertAlmostEqual(max(y), 6, delta=0.05)
        self.assertEqual(self.recu(ECRAN, "capture"), (0, [0] * 120))
        self.sortie = {"guid": ECRAN, "nom": "Écran", "ecran": True}
        self.assertAlmostEqual(self.api.appliquer(ETAT)["preampli"], pre)
        self.assertIn("erreur", self.api.regler_correction("choisir", "Marque|Essai 1|"))

    def test_ligne_sans_egaliseur_suit_le_fichier(self):
        """La courbe donnée au spectre est celle qu'Equalizer APO lit dans onde.txt, correction et effets compris."""
        reglage = {**ETAT, "fx": [[True, 80], [True, 60], [True, 50]]}
        self.api.etat()
        self.api.appliquer(reglage)
        self.assertIsNone(self.ligne)  # Equalizer APO pas vu sur cette sortie : pas de ligne
        for mode, trace in (("aucun", False), ("n° 9", False), ("LFX/GFX", True), ("SFX/MFX", True), ("SFX/EFX", True)):
            self.sortie |= {"apo": True, "mode": mode}
            self.api.sorties()
            self.assertEqual(self.ligne is not None, trace, mode)
        self.api.regler_correction("choisir", "Marque|Essai 1|")
        self.api.regler_correction("activer", True)

        def verifier():
            pre, y = self.recu(CASQUE)
            self.assertTrue(all(math.isclose(a, b, abs_tol=0.02) for a, b in zip(y, courbe(self.ligne[0]))))
            self.assertAlmostEqual(self.ligne[1], pre, delta=0.01)
        r = _lire_reglage(reglage)
        tout, effets = [*r[0], *bandes(PERSO[5])], r[1]
        self.api.appliquer(reglage)
        verifier()
        for cote in ("avec", "sans"):
            self.api.regler_correction("comparer", cote)
            self.api.appliquer(reglage)
            verifier()
        self.api.regler_correction("comparer", None)
        self.api.appliquer({**reglage, "by": True})  # « Comparer sans effet » : la ligne se pose sur les barres
        self.assertEqual(self.ligne, ((), volume_percu(tout, effets)))
        verifier()
        self.api.appliquer({**reglage, "by": True, "plein": True})
        self.assertEqual(self.ligne, ((), 0))
        self.sortie = {**self.sortie, "guid": ECRAN}
        self.api.sorties()
        self.api.appliquer(reglage)
        self.assertEqual(len(self.ligne[0]), len(filtres(r[0], effets)))  # sans la correction du casque

    def test_comparer_au_meme_volume_sans_saturer(self):
        self.api.regler_correction("choisir", "Marque|Essai 1|")
        self.api.regler_correction("activer", True)
        volumes = {}
        for cote, liste in (("avec", [Bande("peaking", 1000, 6), *bandes(PERSO[5])]), ("sans", [Bande("peaking", 1000, 6)])):
            self.api.regler_correction("comparer", cote)
            self.api.appliquer(ETAT)
            pre, y = self.recu(CASQUE)
            self.assertLessEqual(pre + max(y), 0.01)
            self.assertTrue(all(math.isclose(a, b, abs_tol=0.01) for a, b in zip(y, courbe(liste))))
            volumes[cote] = pre - preampli(liste) + volume_percu(liste)
        self.assertAlmostEqual(volumes["avec"], volumes["sans"], delta=0.21)
        self.api.regler_correction("comparer", None)
        self.api.appliquer({**ETAT, "by": True, "plein": True})
        self.assertEqual(self.recu(CASQUE), (0, [0] * 120))  # égaliseur coupé : la correction aussi

    def test_quitter_descend_sans_saut(self):
        self.api.regler_correction("choisir", "Marque|Essai 1|")
        self.api.regler_correction("activer", True)
        self.api.appliquer(ETAT)
        suite = []
        ecrire = self.api._ecrire_tous
        self.api._ecrire_tous = lambda *a, **k: (ecrire(*a, **k), suite.append(self.recu(CASQUE)[0]))[0]
        with unittest.mock.patch("onde.api.time.sleep"):
            self.api._neutraliser()
        self.assertEqual(suite, sorted(suite))
        self.assertTrue(all(b - a <= 1.3 for a, b in zip(suite, suite[1:])), suite)
        self.assertEqual(self.recu(CASQUE), (0, [0] * 120))

    def test_identifiant_inattendu_refuse(self):
        self.assertRaises(ValueError, generer, [], Effets(propres=(("x\nInclude: y", ()),)))


if __name__ == "__main__":
    unittest.main()
