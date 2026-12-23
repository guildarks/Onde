"""La page elle-même : ce qui peut s'afficher, et où."""
import re
import subprocess
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

import onde

PAGE = (Path(onde.__file__).parent / "web" / "index.html").read_text("utf-8")
SEULS = {"area", "br", "circle", "hr", "img", "input", "link", "meta", "path"}


class Blocs(HTMLParser):
    """Enfants directs de la zone des pages, avec leurs attributs."""
    pile, blocs = (), ()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.pile and self.pile[-1] == "vues":
            self.blocs += (a,)
        if tag not in SEULS:
            self.pile += (a.get("id") or tag,)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        self.pile = self.pile[:-1]


class PageTest(unittest.TestCase):
    def test_chaque_carte_dit_sur_quelle_page_elle_se_montre(self):
        """« Calibrer ma voix » n'en disait rien : elle apparaissait partout, assistant compris."""
        b = Blocs()
        b.feed(PAGE[PAGE.index("</head>"):PAGE.index("<script", PAGE.index("</head>"))])
        self.assertGreater(len(b.blocs), 12)
        for a in b.blocs:
            self.assertTrue(a.get("data-vue") or a.get("data-de"), a)
        self.assertEqual([a.get("id") for a in b.blocs if "assistant" in (a.get("data-vue") or a["data-de"]).split()], ["as"])

    def test_pendant_l_assistant_tout_le_reste_est_cache(self):
        self.assertIn("body.assistant #vues>:not(#as){display:none!important}", PAGE)
        self.assertIn("b.toggle('assistant',vue=='assistant')", PAGE)

    def test_un_seul_composant_dessine_les_graphiques(self):
        self.assertEqual(PAGE.count("getContext("), 1)
        self.assertEqual(PAGE.count("class Graphe{"), 1)

    def test_calibrer_propose_seulement_quand_tout_est_pret(self):
        etapes = PAGE[PAGE.index("const AS={"):PAGE.index("function essaiX")]
        self.assertEqual(re.findall(r"^ (\w+):.*calX\(", etapes, re.M), ["fin"])


class MemoireTest(unittest.TestCase):
    def test_numpy_ne_reserve_pas_un_tampon_par_coeur(self):
        code = "import onde.voix, psutil; print(psutil.Process().memory_info().private >> 20)"
        mo = int(subprocess.run([sys.executable, "-c", code], cwd=Path(onde.__file__).parents[1], capture_output=True, text=True, check=True).stdout)
        self.assertLess(mo, 150)


if __name__ == "__main__":
    unittest.main()
