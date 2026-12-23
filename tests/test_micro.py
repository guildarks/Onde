import threading
import time
import unittest
import unittest.mock

import comtypes
import numpy as np

from onde.config_apo import Bande, Effets, filtres, gain_db, preampli_voix
from onde.micro import SANS, Entree, Micro, Retour, comparer_appels, filtrer, message, verifier
from onde.profils import FREQUENCES, MICRO
from onde.spectre import Facteur

FE = 48000
VOIX = Effets(voix=1, style="claire")


def bruit(secondes, graine=1):
    return np.random.default_rng(graine).normal(0, 0.05, int(FE * secondes)).astype(np.float32)


def egaliser(x, bandes, effets, fe=FE):
    f = np.fft.rfftfreq(len(x), 1 / fe)
    grille = np.geomspace(20, fe / 2, 400)
    gains = [preampli_voix(bandes, effets) + sum(gain_db(b, g, fe) for b in filtres(bandes, effets)) for g in grille]
    return np.fft.irfft(np.fft.rfft(x) * 10 ** (np.interp(f, grille, gains) / 20), len(x))


class VerifierTest(unittest.TestCase):
    def test_apres_avant_plat_et_incertain(self):
        x = bruit(3)
        self.assertEqual(verifier(egaliser(x, [], VOIX), x, FE, [], VOIX)["avis"], "apres")
        self.assertEqual(verifier(x, x, FE, [], VOIX)["avis"], "avant")
        self.assertEqual(verifier(x, x, FE, [], Effets())["avis"], "plat")
        decale = verifier(0.5 * egaliser(x, [], VOIX), x, FE, [], VOIX)  # autre préampli dans config.txt
        self.assertEqual((decale["avis"], decale["decalage"]), ("apres", -6.0))
        for fe in (16000, 192000):
            self.assertEqual(verifier(egaliser(x, [], VOIX, fe), x, fe, [], VOIX)["avis"], "apres")
        self.assertEqual(verifier(x * 0, x * 0, FE, [], VOIX)["avis"], "incertain")
        autre = egaliser(x, [Bande("highshelf", 400, 12), Bande("lowshelf", 300, -12)], Effets())
        self.assertEqual(verifier(autre, x, FE, [], VOIX)["avis"], "incertain")


class FausseEntree:
    def __init__(self, essai, brut, appels):
        if appels and essai.sans_appels:
            raise OSError("refusé")
        self.essai, self.brut, self.appels, self.frequence = essai, brut, appels, FE
        self.fermee = False
        essai.entrees.append(self)

    def attendre(self, delai):
        time.sleep(0.01)

    def lire(self):
        if self.essai.panne:
            raise OSError("débranché")
        niveau = self.essai.niveau_brut if self.brut else self.essai.niveau
        x = np.full(480, niveau, np.float32)
        self.essai.blocs.append(x)
        return [(x, time.perf_counter(), niveau)]

    def perimee(self):
        return False

    def meme_micro(self, autre):
        return self.essai.meme_micro

    def fermer(self):
        self.fermee = True


class FausseSortie:
    brute = True
    place = 9600

    def __init__(self, essai, frequence):
        self.frequence, self.recu, self.fermee, self.file, self.essai = frequence, [], False, 0, essai
        essai.sorties.append(self)

    def avance(self):
        self.file = max(0, self.file - self.essai.vidange)
        return self.file

    def ecrire(self, x):
        self.recu.append(np.array(x))
        self.file += len(x)

    def heure_de_sortie(self):
        return time.perf_counter() + 0.03

    def perimee(self):
        return False

    def fermer(self):
        self.fermee = True


class MicroTest(unittest.TestCase):
    def setUp(self):
        self.niveau = self.niveau_brut = 0.25
        self.sans_appels, self.meme_micro = False, True
        self.panne, self.vidange = False, 960  # trames jouées entre deux regards
        self.entrees, self.sorties, self.blocs, self.etats = [], [], [], []
        self.micro = Micro(self.etats.append, entree=lambda brut=False, appels=False: FausseEntree(self, brut, appels),
                           sortie=lambda f: FausseSortie(self, f), reprise=0.05, duree=0.3)
        self.addCleanup(self.micro.arreter)

    def attendre(self, condition, delai=5):
        fin = time.monotonic() + delai
        while not condition():
            self.assertLess(time.monotonic(), fin, "trop long")
            time.sleep(0.005)

    def ouvrir(self):
        self.micro.afficher(True)
        self.attendre(lambda: self.etats and self.etats[-1]["ouvert"])

    def ferme(self):
        return bool(self.etats) and not self.etats[-1]["ouvert"] and all(e.fermee for e in self.entrees)

    def test_ferme_tant_que_la_page_n_est_pas_affichee(self):
        self.micro.montrer(True)
        self.micro.tester(True)
        self.micro.regler_direct(True, 50)
        time.sleep(0.1)
        self.assertEqual((self.entrees, self.sorties), ([], []))

    def test_nomme_les_applis_qui_utilisent_le_micro(self):
        self.micro.reglage = [], Effets()
        self.ouvrir()
        for voisins, attendu in ((lambda: ["Discord"], {"noms": ["Discord"]}), (lambda: 1 / 0, None)):  # refus de Windows : le test marche quand même
            self.micro._voisins = voisins
            self.micro.tester(True)
            self.attendre(lambda: self.etats[-1]["avis"] is None)
            self.attendre(lambda: self.etats[-1]["avis"])
            self.assertEqual(self.etats[-1]["avis"]["voisins"], attendu)

    def test_quitter_la_page_ferme_le_micro_et_l_ecoute(self):
        self.ouvrir()
        self.micro.regler_direct(True, 50)
        self.attendre(lambda: self.sorties and self.sorties[0].recu)
        self.micro.afficher(False)
        self.attendre(self.ferme)
        self.assertTrue(self.sorties[0].fermee)
        self.ouvrir()  # l'écoute ne reprend pas toute seule
        time.sleep(0.1)
        self.assertEqual(len(self.sorties), 1)
        self.assertFalse(self.etats[-1]["direct"])

    def test_reduire_ferme_et_restaurer_rouvre(self):
        self.ouvrir()
        self.micro.montrer(False)
        self.attendre(self.ferme)
        self.micro.montrer(True)
        self.attendre(lambda: self.etats[-1]["ouvert"])

    def test_test_enregistre_rejoue_puis_efface(self):
        self.ouvrir()
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("phase") == "enregistre")
        self.attendre(lambda: self.etats[-1].get("phase") == "rejoue")
        enregistres = list(self.blocs)
        self.attendre(lambda: self.etats[-1].get("phase") == "")
        joue = np.concatenate(self.sorties[0].recu)
        self.assertAlmostEqual(float(joue[0]), 0.25)
        self.assertGreater(len(joue), 0.2 * FE)
        self.assertTrue(self.sorties[0].fermee)
        self.assertTrue(any(not x.any() for x in enregistres))  # blocs remis à zéro

    def enregistrer(self):
        self.vidange, self.micro._duree = 96, 1  # relecture lente : le temps de changer de profil
        self.ouvrir()
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("phase") == "rejoue")
        self.micro.tester(False)
        self.attendre(lambda: self.etats[-1].get("phase") == "")

    def test_meme_enregistrement_avec_plusieurs_profils(self):
        self.niveau, self.niveau_brut = 0.125, 0.25  # après et avant l'égaliseur
        self.enregistrer()
        self.assertTrue(self.etats[-1]["garde"] and self.etats[-1]["brut"])
        self.micro.reglage = ([Bande("lowshelf", 1000, -12)], Effets())
        plat = 0.25 * SANS
        douze, six = (10 ** (preampli_voix([Bande("lowshelf", 1000, g)], Effets(), FE) / 20) for g in (-12, -6))
        n = len(self.sorties)
        for choix, reglage, attendu in (("avant", None, plat), ("actuel", None, 0.0628 * douze), ("p:Plat", ([], Effets()), plat),
                                        ("p:Doux", ([Bande("lowshelf", 1000, -6)], Effets()), 0.1253 * six)):
            self.micro.rejouer(choix, reglage)
            self.attendre(lambda: self.etats[-1].get("choix") == choix)
            self.attendre(lambda: abs(self.sorties[-1].recu[-1][-1] - attendu) < 0.003)
        self.assertEqual(len(self.sorties), n + 1)  # d'un profil à l'autre sans s'arrêter
        self.micro.tester(False)
        self.attendre(lambda: self.etats[-1]["phase"] == "")
        self.assertTrue(self.etats[-1]["garde"])
        self.micro.effacer()
        self.attendre(lambda: not self.etats[-1]["garde"])
        self.micro.rejouer("avant")
        time.sleep(0.1)
        self.assertEqual(self.etats[-1]["phase"], "")

    def test_mode_des_appels(self):
        def essayer():
            self.micro.effacer()
            self.attendre(lambda: not self.etats[-1].get("garde"))
            self.micro.tester(True)
            self.attendre(lambda: self.etats[-1].get("phase") == "rejoue")
            self.micro.tester(False)
            return self.etats[-1]["avis"]["appels"]
        self.ouvrir()
        self.micro.reglage = ([], Effets())
        self.assertFalse(any(e.appels for e in self.entrees))  # jamais hors du test
        essayer()
        appels = [e for e in self.entrees if e.appels]
        self.attendre(lambda: appels[0].fermee)  # la relecture, elle, n'en a pas besoin
        self.assertEqual(len(appels), 1)
        self.meme_micro = False
        self.assertEqual(essayer(), "autre_micro")
        self.meme_micro, self.sans_appels = True, True
        self.assertEqual(essayer(), "incertain")

    def test_comparer_le_mode_des_appels(self):
        x = bruit(3)
        y = egaliser(x, [], VOIX)
        autre = egaliser(x, [Bande("highshelf", 2000, -12)], Effets())
        for recu, attendu in ((y, "pareil"), (x, "sans"), (autre, "autre"), (None, "incertain"), (x[:100], "incertain")):
            self.assertEqual(comparer_appels(recu, y, x, FE), attendu)

    def test_reglage_actuel_suivi_en_direct(self):
        self.enregistrer()
        douze = 0.0628 * 10 ** (preampli_voix([Bande("lowshelf", 1000, -12)], Effets(), FE) / 20)
        self.micro.reglage = ([], Effets())
        self.micro.rejouer("actuel")
        self.attendre(lambda: self.etats[-1]["choix"] == "actuel" and self.sorties[-1].recu)
        self.micro.reglage = ([Bande("lowshelf", 1000, -12)], Effets())
        self.attendre(lambda: self.etats[-1]["phase"] == "" or abs(self.sorties[-1].recu[-1][-1] - douze) < 0.003)
        self.assertEqual(self.etats[-1]["phase"], "rejoue")

    def test_enregistrement_efface_en_quittant_la_page(self):
        self.ouvrir()
        vus = []
        vrai = np.concatenate
        with unittest.mock.patch("onde.micro.np.concatenate", lambda l: vus.append(vrai(l)) or vus[-1]):
            self.micro.tester(True)
            self.attendre(lambda: self.etats[-1].get("phase") == "rejoue")
        self.micro.afficher(False)
        self.attendre(self.ferme)
        self.assertEqual((len(vus), [bool(x.any()) for x in vus]), (2, [False, False]))
        self.ouvrir()
        self.assertFalse(self.etats[-1]["garde"])

    def test_sortie_absente_a_la_relecture(self):
        bonne = self.micro._sortie
        self.micro._sortie = lambda f: 1 / 0
        self.ouvrir()
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("garde"))
        self.assertEqual((self.etats[-1]["phase"], "impossible" in self.etats[-1]["erreur"]), ("", True))
        self.micro._sortie = bonne
        self.micro.rejouer("avant")
        self.attendre(lambda: self.etats[-1]["phase"] == "rejoue")
        self.assertEqual(self.etats[-1]["erreur"], "")

    def test_filtre_comme_equalizer_apo(self):
        """Des sons purs relus au centième de dB de la courbe écrite dans onde-micro.txt."""
        t = np.arange(FE) / FE
        for nom in MICRO:
            b = [Bande(x, f, g) for x, f, g in zip(["lowshelf"] + ["peaking"] * 8 + ["highshelf"], FREQUENCES, MICRO[nom])]
            e = Effets(voix=0.4, style="grave")
            for f in (50, 440, 3000, 9000):
                y = filtrer(np.sin(2 * np.pi * f * t) * 0.1, FE, b, e)[FE // 4:FE * 3 // 4]
                attendu = preampli_voix(b, e, FE) + sum(gain_db(x, f, FE) for x in filtres(b, e, FE))
                self.assertAlmostEqual(20 * np.log10(np.sqrt((y ** 2).mean() * 2) / 0.1), attendu, 1, (nom, f))

    def test_arreter_le_test(self):
        self.ouvrir()
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("phase") == "enregistre")
        self.micro.tester(False)
        self.attendre(lambda: self.etats[-1].get("phase") == "")
        time.sleep(0.4)
        self.assertEqual(self.sorties, [])

    def test_enregistrement_vide_signale(self):
        self.niveau = self.niveau_brut = 0
        self.ouvrir()
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("avis"))
        self.assertEqual(self.etats[-1]["avis"]["avis"], "rien")
        self.assertEqual(self.sorties, [])

    def test_spectre_en_direct_puis_pendant_la_reecoute(self):
        images = self.images = []
        self.micro._images = Facteur(images.append)
        self.ouvrir()
        time.sleep(0.1)
        self.assertEqual(images, [])  # spectre coupé : rien n'est calculé
        self.micro.regler_spectre(50)
        self.attendre(lambda: images and max(images[-1]) > 0)
        self.assertEqual(len(images[-1]), 100)  # après, puis « Sans »
        self.enregistrer()
        self.micro.reglage = ([], Effets())
        self.micro.rejouer("actuel")
        self.attendre(lambda: self.etats[-1]["phase"] == "rejoue")
        def confondues():  # à plat, une fois le lissage passé
            a = np.array(images[-1])
            return a.max() > 0 and np.abs(a[:50] - a[50:]).max() <= 3
        self.attendre(confondues, 2)
        self.micro.afficher(False)
        self.attendre(self.ferme)
        self.attendre(lambda: images[-1] == [])
        n = len(images)
        time.sleep(0.2)
        self.assertEqual(len(images), n)  # page quittée : plus rien

    def test_volume_de_l_ecoute(self):
        self.ouvrir()
        self.micro.regler_direct(True, 50)
        self.attendre(lambda: self.sorties and len(self.sorties[0].recu) > 3)
        self.assertAlmostEqual(float(self.sorties[0].recu[-1][0]), 0.125)

    def test_niveau_et_saturation(self):
        self.ouvrir()
        self.attendre(lambda: abs(self.etats[-1]["db"] + 12) < 0.1)
        self.assertEqual(self.etats[-1]["sature"], "")
        self.niveau_brut = 1.0  # écrêté à la source, même si le préampli a baissé le reste
        self.attendre(lambda: self.etats[-1]["sature"] == "micro")

    def test_panne_affichee_puis_reprise(self):
        self.ouvrir()
        self.panne = True
        self.attendre(lambda: self.etats[-1].get("erreur"))
        self.assertFalse(self.etats[-1]["ouvert"])
        self.panne = False
        self.attendre(lambda: self.etats[-1]["ouvert"])

    def test_quitter_et_revenir_aussitot_efface_le_test(self):
        self.ouvrir()
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("phase") == "enregistre")
        self.micro.afficher(False)
        self.micro.afficher(True)
        self.attendre(lambda: sum(not e.appels for e in self.entrees) == 4 and self.etats[-1].get("phase") == "")
        self.assertTrue(self.entrees[0].fermee)
        time.sleep(0.4)
        self.assertEqual(self.sorties, [])

    def test_changer_de_sortie_eteint_l_ecoute(self):
        self.ouvrir()
        self.micro.regler_direct(True, 50)
        self.attendre(lambda: self.sorties and self.sorties[0].recu)
        self.sorties[0].perimee = lambda: True
        self.attendre(lambda: "a changé" in self.etats[-1].get("erreur", ""))
        time.sleep(0.1)
        self.assertEqual(len(self.sorties), 1)
        self.assertFalse(self.etats[-1]["direct"])

    def test_flux_brut_en_panne_ou_absent(self):
        self.ouvrir()
        def panne():
            raise OSError
        self.entrees[1].lire = panne
        self.attendre(lambda: self.etats[-1].get("source") is False)
        self.assertEqual(len(self.entrees), 2)  # le micro n'a pas été rouvert
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("avis"))
        self.assertEqual(self.etats[-1]["avis"]["avis"], "sans_brut")

    def test_reglage_change_pendant_le_test(self):
        self.ouvrir()
        self.micro.reglage = ([], Effets())
        self.micro.tester(True)
        self.attendre(lambda: self.etats[-1].get("phase") == "enregistre")
        self.micro.reglage = ([], VOIX)
        self.attendre(lambda: self.etats[-1].get("avis"))
        self.assertEqual(self.etats[-1]["avis"]["avis"], "modifie")

    def test_sortie_lente_sans_retard_accumule(self):
        self.ouvrir()
        lire = self.entrees[0].lire
        self.entrees[0].lire = lambda: lire() * 12  # 120 ms de son d'un coup
        self.micro.regler_direct(True, 50)
        self.attendre(lambda: self.sorties and len(self.sorties[0].recu) >= 5)
        self.assertLessEqual(len(self.sorties[0].recu[0]), 480)
        self.assertEqual(self.sorties[0].file % 480, 0)

    def test_sans_sortie_le_micro_reste_ouvert(self):
        def sortie(frequence):
            raise OSError("aucune sortie")
        self.micro._sortie = sortie
        self.ouvrir()
        self.micro.regler_direct(True, 50)
        self.attendre(lambda: self.etats[-1]["erreur"])
        self.assertTrue(self.etats[-1]["ouvert"])
        self.attendre(lambda: not self.etats[-1]["direct"])


class CanauxTest(unittest.TestCase):
    def test_voix_sur_un_seul_canal(self):
        e = Entree.__new__(Entree)
        e._energies, e._porteurs = np.zeros(2), np.ones(2, bool)
        x, pic = e._en_mono(np.column_stack((np.ones(480), np.zeros(480))))
        self.assertEqual((x[0], pic), (1.0, 1.0))
        x, pic = e._en_mono(np.zeros((480, 2)))
        self.assertEqual((len(x), pic), (480, 0.0))

    def test_canal_faible_sans_saut_de_niveau(self):
        e = Entree.__new__(Entree)
        e._energies, e._porteurs = np.zeros(2), np.ones(2, bool)
        niveaux = set()
        for k in range(400):  # reprise qui oscille autour de -20 dB
            faible = 0.08 if k // 50 % 2 else 0.125
            e._en_mono(np.column_stack((np.ones(480), np.full(480, faible))))
            niveaux.add(tuple(e._porteurs.tolist()))
        self.assertEqual(len(niveaux), 1)


class RetourTest(unittest.TestCase):
    def test_derive_corrigee_sans_accumuler(self):
        self.sorties = []
        s = FausseSortie(self, FE)
        s.avance = lambda: 960  # deux blocs d'avance : trop
        r = Retour(s)
        for _ in range(100):
            r.jouer(np.zeros(480, np.float32), 0, 1)
        self.assertEqual(len(s.recu[-1]), 477)
        s.avance = lambda: 100  # presque à sec
        for _ in range(100):
            r.jouer(np.zeros(480, np.float32), 0, 1)
        self.assertEqual(len(s.recu[-1]), 483)

    def test_silence_ajoute_quand_le_son_manque(self):
        self.sorties = []
        s = FausseSortie(self, FE)
        s.avance = lambda: 0
        r = Retour(s)
        for _ in range(21):
            r.jouer(np.ones(480, np.float32), 0, 1)
        self.assertEqual((r.trous, len(s.recu)), (1, 22))


class MessageTest(unittest.TestCase):
    def test_micro_bloque_par_windows(self):
        self.assertIn("Confidentialité", message(comtypes.COMError(-2147024891, "", None)))
        self.assertIn("Aucun micro", message(comtypes.COMError(-2147023728, "", None)))


if __name__ == "__main__":
    unittest.main()
