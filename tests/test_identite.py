import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

from onde import identite
from onde.fenetre import PAGE


class Nom(unittest.TestCase):
    def test_elision(self):
        t = "Onde s'ouvre. La fermeture d'Onde, avant qu'Onde parte. L'Onde Titre et %APPDATA%\\Onde\\ restent."
        self.assertEqual(identite.renommer(t, "Onde"), t)
        self.assertEqual(identite.renommer(t, "Marée"), "Marée s'ouvre. La fermeture de Marée, avant que Marée parte. "
                                                      "L'Onde Titre et %APPDATA%\\Onde\\ restent.")
        self.assertIn("d'Azur, avant qu'Azur", identite.renommer(t, "Azur"))

    def test_page_renommee(self):
        self.assertEqual(identite.page(PAGE, "Onde"), PAGE)
        copie = identite.page(PAGE, "Marée")
        self.assertNotRegex(copie.read_text("utf-8"), r"\bOnde\b(?!\\)")
        self.assertTrue((copie.parent / "polices" / "RedHatText.woff2").is_file())

    def test_espaces_insecables(self):
        self.assertEqual(identite.nommer("Déjà là : « oui » ? 10 dB, 5 %, {n} s'ouvre"), "Déjà là\u00a0: «\u00a0oui\u00a0»\u00a0? 10\u00a0dB, 5\u00a0%, {n} s'ouvre")
        t = PAGE.read_text("utf-8")
        t = t[t.index("</style>"):]
        self.assertEqual([t[max(0, m.start() - 40):m.end() + 5] for m in identite._FINES.finditer(t)], [], "lancer outils/espaces.py")

    def test_licence_webview2_de_la_bonne_version(self):
        texte = (Path(__file__).parents[1] / "licences" / "webview2.txt").read_text("utf-8")
        version = re.match(r"WebView2 \(Microsoft\) (\S+) ", texte)[1]
        dll = Path(importlib.util.find_spec("webview").origin).parent / "lib" / "Microsoft.Web.WebView2.Core.dll"
        self.assertIn(version.encode("utf-16-le"), dll.read_bytes(), "pywebview a changé : reprendre la licence du paquet officiel")

    def test_fichier_complet(self):
        d = json.loads((Path(identite.__file__).parent / "identite.json").read_text("utf-8"))
        self.assertEqual(set(d), {"nom", "editeur", "licence", "code_source", "mises_a_jour", "cle_publique"})


if __name__ == "__main__":
    unittest.main()
