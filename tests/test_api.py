import re
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

from onde import installation_apo as apo
from onde import reglages as fichiers
from onde.api import Api
from onde.config_apo import Bande, Effets, preampli, preampli_voix
from onde.installation_apo import ApoIntrouvable
from onde.melangeur import Melangeur

ETAT = {
    "by": False,
    "b": [{"t": "peaking", "f": 1000, "g": 6, "q": 1}],
    "fx": [[True, 100], [False, 40], [False, 35]],
}
GUID = "{12345678-1234-1234-1234-123456789abc}"
SORTIE = {"nom": "Casque", "apo": True, "autres": []}


class ApiTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.apo = Path(t.name) / "config"
        self.apo.mkdir()
        self.config = self.apo / "config.txt"
        self.config.write_bytes(b"Preamp: -6 dB\r\nInclude: example.txt\r\n")
        self.reglages = Path(t.name) / "Onde" / "reglages.json"
        self.api = self.creer(lambda: self.apo)

    def creer(self, trouver):
        return Api(self.reglages, trouver_apo=trouver, lire_sortie=lambda: SORTIE)

    def contenu_apo(self):
        return {p.name: p.read_bytes() for p in self.apo.iterdir()}

    def quitter(self, **k):
        """Contenus successifs de onde.txt et onde-micro.txt pendant la fermeture."""
        suite = []

        def noter(dossier, texte, fichier="onde.txt"):
            suite.append((fichier, texte))
            ecrire(dossier, texte, fichier)
        ecrire = apo.ecrire_onde
        with unittest.mock.patch.object(apo, "ecrire_onde", noter), unittest.mock.patch("onde.api.time.sleep"):
            self.api._neutraliser(**k)
        return suite

    def neutre(self, fichier):
        return not re.search(r"^(Preamp|Filter|Copy|Device|If)", (self.apo / fichier).read_text(), re.M)

    def brancher_tout(self):
        self.api._lire_micro = lambda: {"nom": "Micro", "guid": GUID, "frequence": 48000}
        self.assertTrue(self.api.brancher(ETAT)["branche"])
        self.assertTrue(self.api.brancher_micro(ETAT)["micro_branche"])

    def test_quitter_remet_un_son_neutre_sans_saut(self):
        self.brancher_tout()
        self.api.enregistrer({"b": 1})
        config = self.config.read_bytes()
        suite = self.quitter()
        for fichier in ("onde.txt", "onde-micro.txt"):
            textes = [t for f, t in suite if f == fichier]
            bande = [Bande("peaking", 1000, 6)]
            preamplis = [preampli(bande, Effets(basses=1)) if fichier == "onde.txt" else preampli_voix(bande, fe=48000)]
            preamplis += [float(m[1]) if (m := re.search(r"Preamp: (\S+)", t)) else 0 for t in textes]
            self.assertTrue(all(0 <= b - a <= 1.11 for a, b in zip(preamplis, preamplis[1:])), preamplis)
            self.assertTrue(self.neutre(fichier))
        self.assertTrue(all(GUID in t for f, t in suite[:-2] if f == "onde-micro.txt"))
        self.assertEqual(self.config.read_bytes(), config)  # Onde reste branché
        self.assertEqual(fichiers.lire(self.reglages), {"b": 1})

    def test_la_page_ne_remet_pas_l_effet_en_quittant(self):
        self.brancher_tout()
        self.quitter()
        self.assertIn("erreur", self.api.appliquer(ETAT))
        self.assertIn("erreur", self.api.appliquer_micro(ETAT))
        self.assertTrue(self.neutre("onde.txt") and self.neutre("onde-micro.txt"))
        self.api = self.creer(lambda: self.apo)  # lancement suivant
        self.api.appliquer(ETAT)
        self.assertFalse(self.neutre("onde.txt"))

    def test_comparer_au_meme_volume_ou_couper(self):
        self.brancher_tout()
        avec = self.api.appliquer(ETAT)["preampli"]
        r = self.api.appliquer({**ETAT, "by": True})
        texte = (self.apo / "onde.txt").read_text()
        self.assertTrue(avec < r["preampli"] < 0)
        self.assertIn(f"Preamp: {r['preampli']} dB", texte)
        self.assertNotIn("Filter", texte)
        self.assertIn('If: stage != "capture"', texte)  # le micro n'est pas touché
        suite = [float(re.search(r"Preamp: (\S+)", t)[1]) for f, t in self.quitter() if f == "onde.txt" and "Preamp" in t]
        self.assertEqual(suite, sorted(suite))  # remonte sans saut
        self.assertTrue(self.neutre("onde.txt"))
        self.api = self.creer(lambda: self.apo)
        self.assertEqual(self.api.appliquer({**ETAT, "by": True, "plein": True})["preampli"], 0)
        self.assertTrue(self.neutre("onde.txt"))

    def test_effets_limites_et_causes_de_la_baisse(self):
        """Le réglage de l'utilisateur en 0.43 : -17 dB sans explication."""
        self.brancher_tout()
        graves = [{"t": "lowshelf", "f": 33, "g": 12, "q": 1}, {"t": "peaking", "f": 61, "g": 8, "q": 1}]
        r = self.api.appliquer({**ETAT, "b": graves, "fx": [[True, 55], [False, 40], [False, 35]]})
        self.assertEqual((r["basses"], r["effets"]), (0, []))
        self.assertNotIn("Fc 90 Hz", (self.apo / "onde.txt").read_text())
        self.assertEqual([c[0] for c in r["causes"]], ["bandes"])
        r = self.api.appliquer({**ETAT, "b": graves[1:], "fx": [[True, 100], [True, 100], [False, 35]]})
        self.assertEqual(r["causes"][0][0], "bandes")
        self.assertIn("basses", [c[0] for c in r["causes"]])
        self.assertTrue(0 < r["basses"] < 9)
        self.assertEqual([e["f"] for e in r["effets"]], [90, 3000])
        self.assertAlmostEqual(r["effets"][0]["g"], r["basses"])
        r = self.api.appliquer(ETAT)  # 9,6 dB de baisse, effet entier : rien à expliquer
        self.assertEqual((r["basses"], r["causes"]), (None, []))
        self.assertEqual(self.api.appliquer_micro(ETAT)["effets"], [])

    def test_arret_de_windows_pendant_la_descente(self):
        self.brancher_tout()
        with unittest.mock.patch("onde.api.time.sleep", lambda s: self.api._neutraliser(doucement=False)):
            self.api._neutraliser()
        self.assertTrue(self.neutre("onde.txt") and self.neutre("onde-micro.txt"))
        self.api = self.creer(lambda: self.apo)
        self.api.appliquer(ETAT)
        self.assertEqual(len(self.quitter(doucement=False)), 2)

    def test_quitter_apres_un_plantage(self):
        self.brancher_tout()
        self.api = self.creer(lambda: self.apo)  # plantage, puis quitté avant que la page n'ait rien appliqué
        self.quitter()
        self.assertTrue(self.neutre("onde.txt") and self.neutre("onde-micro.txt"))

    def test_quitter_sans_etre_branche_ou_sans_apo(self):
        avant = self.contenu_apo()
        self.assertEqual(self.quitter(), [])
        self.assertEqual(self.contenu_apo(), avant)

        def absent():
            raise ApoIntrouvable("absent")
        self.api = self.creer(absent)
        self.assertEqual(self.quitter(), [])

    def test_quitter_malgre_un_fichier_verrouille(self):
        self.brancher_tout()
        ecrire, essais = apo.ecrire_onde, []

        def refuser(dossier, texte, fichier):
            essais.append(fichier)
            if fichier == "onde.txt" and len(essais) < 6:
                raise PermissionError(13, "pris", fichier)
            ecrire(dossier, texte, fichier)
        with unittest.mock.patch.object(apo, "ecrire_onde", refuser), unittest.mock.patch("onde.api.time.sleep"):
            with self.assertLogs(level="WARNING"):
                self.api._neutraliser()
        self.assertTrue(self.neutre("onde.txt") and self.neutre("onde-micro.txt"))

    def test_quitter_n_attend_pas_un_appel_lent(self):
        self.brancher_tout()
        with self.api._verrou:
            t = threading.Thread(target=self.api._neutraliser, kwargs={"doucement": False}, daemon=True)
            t.start()
            t.join(3)
            self.assertFalse(t.is_alive())

    def test_ouvrir_selecteur(self):
        ouverts = []
        self.api._trouver_selecteur, self.api._demarrer = lambda: Path("C:/apo/D.exe"), lambda exe, cwd: ouverts.append((exe, cwd))
        self.assertEqual(self.api.ouvrir_selecteur(), {})
        self.assertEqual(ouverts, [(Path("C:/apo/D.exe"), str(Path("C:/apo")))])  # sinon : « no Qt platform plugin could be initialized »

        def refuser(chemin, cwd):
            raise OSError(0, "annulé", chemin, numero)
        self.api._demarrer = refuser
        for numero, erreur in ((1223, False), (5, True)):  # 1223 : l'utilisateur a dit non à Windows
            self.assertEqual("erreur" in self.api.ouvrir_selecteur(), erreur)

        def absent():
            raise ApoIntrouvable("absent")
        self.api._trouver_selecteur = absent
        self.assertEqual(self.api.ouvrir_selecteur(), {"erreur": "absent"})

    def test_rien_n_est_ecrit_avant_de_brancher(self):
        avant = self.contenu_apo()
        self.api.etat()
        r = self.api.appliquer(ETAT)
        self.api.debrancher()
        self.assertLess(r["preampli"], -6)
        self.assertEqual(self.contenu_apo(), avant)

    def test_brancher_ecrit_le_reglage_puis_l_include(self):
        e = self.api.brancher(ETAT)
        self.assertTrue(e["branche"])
        self.assertIn(b"Fc 1000 Hz Gain 6 dB", (self.apo / "onde.txt").read_bytes())
        self.assertIn(b"Include: onde.txt", self.config.read_bytes())
        self.assertIn(b"Preamp: -6 dB", self.config.read_bytes())

    def test_brancher_avec_un_reglage_invalide_ne_touche_a_rien(self):
        avant = self.contenu_apo()
        r = self.api.brancher({"b": [{"t": "?", "f": 1, "g": 0, "q": 1}], "fx": [], "by": False})
        self.assertIn("erreur", r)
        self.assertEqual(self.contenu_apo(), avant)

    def test_appliquer_une_fois_branche(self):
        self.api.brancher(ETAT)
        self.api.appliquer({**ETAT, "by": True})
        self.assertNotIn(b"Filter", (self.apo / "onde.txt").read_bytes())

    def test_effet_desactive_ignore(self):
        self.api.brancher(ETAT)
        texte = (self.apo / "onde.txt").read_text()
        self.assertIn("Fc 90 Hz Gain 9 dB", texte)
        self.assertNotIn("Fc 3000 Hz", texte)
        self.assertNotIn("Copy", texte)

    def test_style_de_voix_et_anciens_reglages(self):
        voix = {**ETAT, "fx": [[False, 0], [True, 100], [False, 0]]}
        self.api.brancher(voix)  # enregistré avant les styles : son inchangé
        self.assertIn("Fc 3000 Hz Gain 8 dB Q 0.8", (self.apo / "onde.txt").read_text())
        self.api.appliquer({**voix, "voix": "grave"})
        texte = (self.apo / "onde.txt").read_text()
        self.assertIn("Fc 160 Hz Gain 5 dB Q 0.8", texte)
        self.assertIn("Fc 1000 Hz Gain 6 dB", texte)
        self.assertNotIn("Fc 3000 Hz", texte)

    def test_reglage_d_usine_signale_commente_puis_remis(self):
        self.assertEqual(self.api.etat()["usine"], ["Preamp: -6 dB", "Include: example.txt"])
        e = self.api.commenter_usine()
        self.assertEqual((e["usine"], e["commentees"]), ([], True))
        e = self.api.remettre_usine()
        self.assertEqual((len(e["usine"]), e["commentees"]), (2, False))

    def test_apo_absent_donne_un_message_sans_plantage(self):
        def absent():
            raise ApoIntrouvable("pas installé")
        api = self.creer(absent)
        self.assertEqual(api.etat()["erreur"], "pas installé")
        self.assertEqual(api.brancher(ETAT)["erreur"], "pas installé")
        self.assertLess(api.appliquer(ETAT)["preampli"], -6)

    def test_reglages_conserves(self):
        self.assertIsNone(self.api.etat()["reglages"])
        self.api.enregistrer({"b": [], "nom": "Cinéma"})
        self.assertEqual(self.creer(lambda: self.apo).etat()["reglages"], {"b": [], "nom": "Cinéma"})

    def test_volumes(self):
        m = Melangeur(self.reglages.with_name("volumes.json"), lambda: (None, []))
        m.tour()
        api = Api(self.reglages, trouver_apo=lambda: self.apo, melangeur=m)
        self.assertEqual(api.regler_canal("jeu", {"vol": 40, "muet": True}), {})
        self.assertEqual(api.volumes()["canaux"]["jeu"], {"vol": 40, "muet": True})
        self.assertEqual(api.apercu_rendre(), {"canaux": True, "applis": []})
        self.assertEqual(api.rendre_volumes(), {})
        self.assertIn("erreur", api.proposee("absente.exe"))
        self.assertIn("erreur", api.regler_canal("micro", {"vol": 40}))
        self.assertIn("erreur", api.regler_appli("fermee.exe", {"vol": 40}))

    def test_micro_et_casque_dans_des_fichiers_separes(self):
        guid = "{7b0f79ed-89d8-4c19-8a0a-4d59b014b70a}"
        micro = {"guid": guid, "nom": "Micro", "apo": True, "appels": None}
        api = Api(self.reglages, trouver_apo=lambda: self.apo, lire_sortie=lambda: SORTIE,
                  lire_micro=lambda: micro)
        avant = self.contenu_apo()
        api.appliquer_micro(ETAT)
        self.assertEqual(self.contenu_apo(), avant)  # rien avant l'accord
        api.brancher(ETAT)
        casque = (self.apo / "onde.txt").read_bytes()
        voix = {**ETAT, "fx": [[True, 100], [True, 100], [True, 100]], "voix": "grave"}
        self.assertTrue(api.brancher_micro(voix)["micro_branche"])
        texte = (self.apo / "onde-micro.txt").read_text()
        self.assertEqual(texte.splitlines()[1:3], [f"Device: {guid}", "Stage: capture"])
        self.assertIn("Fc 160 Hz", texte)
        self.assertNotIn("Fc 90 Hz", texte)  # ni basses ni largeur sur un micro
        self.assertNotIn("Copy", texte)
        self.assertEqual((self.apo / "onde.txt").read_bytes(), casque)
        micro["guid"] = guid.replace("7b0f", "aaaa")  # Windows change de micro
        api.appliquer_micro(voix)
        self.assertIn("Device: {aaaa79ed", (self.apo / "onde-micro.txt").read_text())
        autre = guid.replace("7b0f", "bbbb")  # un autre micro pour les appels, à 16 kHz
        micro["appels"] = {"guid": autre, "nom": "Autre", "frequence": 16000, "apo": True}
        api.appliquer_micro(voix)
        lignes = (self.apo / "onde-micro.txt").read_text().splitlines()
        self.assertEqual([l for l in lignes if l.startswith("Device")], ["Device: " + micro["guid"], "Device: " + autre])
        api._neutraliser(doucement=True)  # les deux redeviennent neutres
        self.assertNotIn("Filter", (self.apo / "onde-micro.txt").read_text())
        api._quitte = api._neutre = False
        e = api.debrancher_micro()
        self.assertEqual((e["branche"], e["micro_branche"]), (True, False))
        self.assertIn(b"Preamp: -6 dB", self.config.read_bytes())

    def test_brancher_sans_micro(self):
        api = Api(self.reglages, trouver_apo=lambda: self.apo, lire_micro=lambda: None)
        avant = self.contenu_apo()
        self.assertIn("erreur", api.brancher_micro(ETAT))
        self.assertEqual(self.contenu_apo(), avant)

    def test_reglages_illisibles_mis_de_cote(self):
        self.reglages.parent.mkdir()
        self.reglages.write_bytes(b"{abime")
        self.assertIsNone(self.api.etat()["reglages"])
        self.assertEqual(self.reglages.with_name("reglages.json.illisible").read_bytes(), b"{abime")


if __name__ == "__main__":
    unittest.main()
