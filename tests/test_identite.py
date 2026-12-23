import json
import tempfile
import unittest
from pathlib import Path

from onde import identite
from onde.fenetre import PAGE


class Nom(unittest.TestCase):
    def test_elision(self):
        t = "Onde s'ouvre. La fermeture d'Onde, avant qu'Onde parte. L'Onde Titre et %APPDATA%\\Onde\\ restent."
        self.assertEqual(identite.nommer(t, "Onde"), t)
        self.assertEqual(identite.nommer(t, "Marée"), "Marée s'ouvre. La fermeture de Marée, avant que Marée parte. "
                                                      "L'Onde Titre et %APPDATA%\\Onde\\ restent.")
        self.assertIn("d'Azur, avant qu'Azur", identite.nommer(t, "Azur"))

    def test_page_renommee(self):
        self.assertEqual(identite.page(PAGE, "Onde"), PAGE)
        copie = identite.page(PAGE, "Marée")
        self.assertNotRegex(copie.read_text("utf-8"), r"\bOnde\b(?!\\)")
        self.assertTrue((copie.parent / "polices" / "RedHatText.woff2").is_file())

    def test_fichier_complet(self):
        d = json.loads((Path(identite.__file__).parent / "identite.json").read_text("utf-8"))
        self.assertEqual(set(d), {"nom", "editeur", "licence", "code_source", "mises_a_jour", "cle_publique"})


if __name__ == "__main__":
    unittest.main()
