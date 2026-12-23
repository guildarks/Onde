import json
import re
import tempfile
import unittest
from pathlib import Path

from onde import identite
from onde import diagnostic, sorties
from onde.api import Api

PRE, POST = sorties._GUIDS_APO
E = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}"
PAGE = (Path(diagnostic.__file__).parent / "web" / "index.html").read_text("utf-8")


class Diagnostic(unittest.TestCase):
    def test_modes(self):
        for fx, attendu in (({f"{E},5": PRE, f"{E},7": POST}, "SFX/EFX"), ({f"{E},6": POST, f"{E},5": PRE}, "SFX/MFX"),
                            ({f"{E},2": POST, f"{E},1": PRE}, "LFX/GFX"), ({f"{E},5": "{AUTRE}", "b": b"\1"}, "aucun"),
                            ({"{x},13": [PRE], f"{E},5": PRE}, "SFX"), ({}, "aucun")):
            with self.subTest(attendu):
                self.assertEqual(sorties.mode(fx), attendu)

    def test_rien_de_personnel(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "config.txt").write_text("Include: onde.txt\nInclude: C:/Users/camille/secret.txt\n")
            a = {"famille": "Render", "guid": "{G}", "nom": "Casque de Camille", "carte": "Carte de Camille", "apo": True, "effets": "SFX/EFX"}
            texte = diagnostic.rediger(Path(t), {"Render": a, "Capture": None}, "ecoute", lambda: "1.4.2")
            self.assertNotRegex(texte, "(?i)camille|secret|{G}|[a-z]:[\\\\/]")
            for attendu in ("mode SFX/EFX", "Micro par défaut : aucun", "casque oui, micro non", "config.txt : 1", "ecoute"):
                self.assertIn(attendu, texte)
        self.assertIn("Equalizer APO : absent", diagnostic.rediger(None, {}, "accueil", lambda: "absent"))

    def test_appareils_envoyables_a_la_page(self):
        json.dumps(sorties.appareils_par_defaut())  # lecture seule ; les valeurs du registre peuvent être des octets

    def test_ouvrir_seulement_ces_dossiers(self):
        ouverts = []
        with tempfile.TemporaryDirectory() as t:
            api = Api(reglages=Path(t) / "reglages.json", demarrer=ouverts.append)
            self.assertIn("erreur", api.ouvrir_dossier("C:/Windows/notepad.exe"))
            api.ouvrir_dossier("reglages")
            self.assertEqual(ouverts, [Path(t)])


class Aide(unittest.TestCase):
    def test_les_boutons_de_l_aide_menent_quelque_part(self):
        bloc = PAGE[PAGE.index('id="ai"'):PAGE.index("</main>")]
        for v in re.findall('data-vers="(.*?)"', bloc):
            self.assertIn(f'data-vue="{v}"', PAGE)
        for i in re.findall(r'<button[^>]* id="(.*?)"', bloc):
            self.assertIn(f"'{i}'", PAGE)
        self.assertNotRegex(bloc, r'(?:src|href)="https?:')  # lisible hors ligne

    def test_page_issues(self):
        self.assertRegex(PAGE, r'id="ai-hi" hidden>[^<]*Issues[^<]*<span style="user-select:text"></span></p>')
        self.assertRegex(PAGE, r'id="ai-hq">Écris à la personne qui t\'a donné Onde')  # montré tant que l'adresse est vide
        self.assertIn("$('ai-hi').hidden=!r.issues;$('ai-hq').hidden=!!r.issues;", PAGE)
        self.assertEqual(identite.MISES_A_JOUR + identite.CLE_PUBLIQUE, "")  # mises à jour éteintes
        self.assertEqual(identite.CODE_SOURCE, "")  # dépôt privé : la page Issues y est invisible. À remplir pour la version publique

    def test_libelles_cites(self):
        for t in ("Comparer sans effet", "Tester ma voix", "Brancher le micro", "Micro ouvert"):
            self.assertGreater(PAGE.count(t), 1, t)


if __name__ == "__main__":
    unittest.main()
