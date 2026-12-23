import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from onde.api import Api
from onde.applis import GRACE, Systeme, Veilleur, appli_du_fichier, applis_visibles, programmes


class WindowsTest(unittest.TestCase):
    def test_ce_programme_est_dans_la_liste(self):
        self.assertIn(os.getpid(), programmes()[Path(sys._base_executable).name.lower()])

    def test_fin_d_un_programme_vue_tout_de_suite(self):
        p, s = subprocess.Popen([sys._base_executable, "-c", "input()"], stdin=subprocess.PIPE), Systeme()
        self.assertEqual(s.attendre({p.pid}, 0.01), set())
        p.communicate(b"\n")
        debut = time.monotonic()
        self.assertEqual(s.attendre({p.pid}, 5), {p.pid})
        self.assertLess(time.monotonic() - debut, 1)
        s.attendre(set(), 0)
        self.assertEqual(s._poignees, {})

    def test_applis_visibles(self):
        for a in applis_visibles():
            self.assertEqual(a["exe"], a["exe"].lower())
            self.assertTrue(a["nom"])

    def test_fichier_choisi(self):
        a = appli_du_fichier(r"C:\Windows\System32\Notepad.exe")
        self.assertEqual(a["exe"], "notepad.exe")
        self.assertTrue(a["nom"])
        self.assertEqual(appli_du_fichier(r"C:\absent\Jeu.EXE"), {"exe": "jeu.exe", "nom": "Jeu"})
        with self.assertRaises(ValueError):
            appli_du_fichier(r"C:\Windows\notes.txt")


class FauxSysteme:
    """noms : {exe: {pid}}, ou None si Windows ne répond pas. avec : pid qui ont une fenêtre."""

    def __init__(self, noms, avec=()):
        self.noms, self.avec, self.lectures = noms, set(avec), 0

    def programmes(self):
        self.lectures += 1
        if self.noms is None:
            raise OSError
        return {e: set(p) for e, p in self.noms.items()}

    def fenetres(self, pids):
        return {p: p * 10 for p in pids & self.avec}

    def encore(self, pid, fenetre):
        return pid in self.avec

    def attendre(self, pids, duree):
        time.sleep(duree)
        return set()


class VeilleurTest(unittest.TestCase):
    """Le temps est avancé à la main : le fil du Veilleur ne tourne pas (période d'une minute)."""

    def setUp(self):
        self.t, self.recus = 100.0, []
        self.s = FauxSysteme({"wow.exe": {1}, "autre.exe": {2}}, {1, 2})
        self.v = Veilleur(self.recus.append, self.s, periode=60, horloge=lambda: self.t)
        self.addCleanup(self.v.arreter)

    def avancer(self, duree, pas=0.1):
        for _ in range(round(duree / pas)):
            self.t += pas
            self.v.tour()
        return self.v.etat()["ouvertes"]

    def test_etat_immediat_et_seulement_les_associees(self):
        self.assertEqual(self.v.surveiller(["WoW.exe", "discord.exe"])["ouvertes"], ["wow.exe"])

    def test_rien_n_est_lu_sans_association(self):
        self.v.surveiller([])
        self.avancer(3)
        self.assertEqual(self.s.lectures, 0)

    def test_programme_termine(self):
        self.v.surveiller(["wow.exe"])
        self.s.noms, self.s.avec = {"autre.exe": {2}}, {2}
        self.assertEqual(self.avancer(GRACE - 0.1), ["wow.exe"])
        self.assertEqual(self.avancer(0.4), [])

    def test_fenetre_fermee_mais_programme_qui_traine(self):
        self.v.surveiller(["wow.exe"])
        self.s.avec = set()
        self.assertEqual(self.avancer(GRACE + 0.3), [])
        self.s.avec = {1}  # elle revient, par exemple depuis la zone de notification
        self.assertEqual(self.avancer(1.2), ["wow.exe"])

    def test_fenetre_recreee_en_changeant_d_affichage(self):
        self.v.surveiller(["wow.exe"])
        self.s.avec = set()
        self.avancer(GRACE - 0.2)
        self.s.avec = {1}
        self.assertEqual(self.avancer(3), ["wow.exe"])

    def test_chargement_sans_fenetre_reste_ouvert(self):
        self.s.avec = set()
        self.v.surveiller(["wow.exe"])
        self.assertEqual(self.avancer(30), ["wow.exe"])

    def test_relance_le_nouveau_programme_se_charge(self):
        self.v.surveiller(["wow.exe"])
        self.s.noms, self.s.avec = {"wow.exe": {7}}, set()
        self.assertEqual(self.avancer(10), ["wow.exe"])
        self.s.avec = {7}
        self.avancer(2)
        self.s.avec = set()
        self.assertEqual(self.avancer(GRACE + 0.3), [])

    def test_programme_annexe_sans_fenetre_ne_retient_pas_l_appli(self):
        self.s.noms = {"wow.exe": {1, 3, 4}}
        self.v.surveiller(["wow.exe"])
        self.s.noms, self.s.avec = {"wow.exe": {3, 4}}, set()
        self.assertEqual(self.avancer(GRACE + 0.3), [])

    def test_ouverture_vue_en_une_seconde(self):
        self.v.surveiller(["discord.exe"])
        self.s.noms["discord.exe"] = {5}
        self.assertEqual(self.avancer(1.2), ["discord.exe"])

    def test_modifier_la_liste_ne_ferme_rien(self):
        self.v.surveiller(["wow.exe"])
        self.s.noms, self.s.avec = {}, set()
        for _ in range(5):
            self.assertEqual(self.v.surveiller(["wow.exe"])["ouvertes"], ["wow.exe"])

    def test_lecture_ratee(self):
        self.v.surveiller(["wow.exe"])
        self.s.noms, self.s.avec = None, set()
        self.assertEqual(self.avancer(5), ["wow.exe"])

    def test_calme_sans_relire_tous_les_programmes(self):
        self.v.surveiller(["wow.exe"])
        self.avancer(10)
        self.assertLessEqual(self.s.lectures, 12)


class FilTest(unittest.TestCase):
    def attendre(self, condition):
        fin = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), fin, "trop long")
            time.sleep(0.005)

    def test_changements_envoyes_dans_l_ordre(self):
        recus, s = [], FauxSysteme({"wow.exe": {1}}, {1})
        v = Veilleur(recus.append, s, periode=0.01)
        self.addCleanup(v.arreter)
        n = v.surveiller(["wow.exe"])["n"]
        s.avec = set()
        self.attendre(lambda: recus and recus[-1]["ouvertes"] == [])
        s.avec = {1}
        self.attendre(lambda: recus[-1]["ouvertes"] == ["wow.exe"])
        self.assertTrue(n < recus[0]["n"] < recus[-1]["n"])

    def test_premiere_lecture_ratee_puis_reussie(self):
        recus, s = [], FauxSysteme(None)
        v = Veilleur(recus.append, s, periode=0.01)
        self.addCleanup(v.arreter)
        self.assertEqual(v.surveiller(["wow.exe"])["n"], 0)  # la page ignore cet état
        s.noms = {"autre.exe": {2}}
        self.attendre(lambda: recus)  # « rien d'ouvert » est dit aussi, pour rendre le réglage d'avant
        self.assertEqual(recus[0], {"n": 1, "ouvertes": []})


class ApiApplisTest(unittest.TestCase):
    def test_choix_et_surveillance(self):
        with tempfile.TemporaryDirectory() as t:
            api = Api(Path(t) / "r.json", veilleur=Veilleur(lambda e: None, FauxSysteme({"a.exe": {1}}), periode=60),
                      lire_applis=lambda: [{"exe": "a.exe", "nom": "A"}], demander_fichier=lambda: r"C:\x\B.exe",
                      lire_sortie=lambda: None, lire_micro=lambda: None)
            self.assertEqual(api.surveiller(["a.exe"])["ouvertes"], ["a.exe"])
            self.assertEqual(api.sorties()["applis"]["ouvertes"], ["a.exe"])
            self.assertEqual(api.applis_ouvertes()["applis"][0]["nom"], "A")
            self.assertEqual(api.choisir_exe(), {"appli": {"exe": "b.exe", "nom": "B"}})
            api._demander_fichier = lambda: None
            self.assertEqual(api.choisir_exe(), {"appli": None})
            api._demander_fichier = lambda: r"C:\x\B.txt"
            self.assertIn("erreur", api.choisir_exe())


if __name__ == "__main__":
    unittest.main()
