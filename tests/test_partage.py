"""Partage d'un réglage par code : tout ce qui fait le son, rien d'autre, et aucun code abîmé accepté."""
import json
import random
import unittest

from onde.api import Api
from onde.config_apo import Bande, generer
from onde.partage import _SIGNES, _controle, coder, lire
from tests.test_accueil import bandes, reglages
from tests.vraie_page import NAVIGATEUR, jouer

SIMPLE = {"b": bandes([4, 3, 1.5, 0, -1, -0.5, 1, 2, 3, 3.5]), "fx": [[False, 25], [False, 40], [False, 35]], "voix": "claire"}
AVANCE = {"b": [{"t": t, "f": f, "g": g, "q": q} for t, f, g, q in zip(["peaking", "lowshelf", "highshelf"] * 3 + ["peaking"], (20, 41, 133, 640, 999, 1234, 5000, 12345, 19999, 20000),
                (-12, 12, 0.3, -3.5, 7.1, 0, 2.25, -0.1, 11.9, 6), (0.3, 8, 1, 2.4, 0.7, 1.1, 5.5, 3.3, 7.9, 1))],
          "fx": [[True, 30], [True, 100], [False, 0]], "voix": "sobre"}


class CodeTest(unittest.TestCase):
    def test_tout_revient(self):
        for r in (SIMPLE, AVANCE):
            code = coder("casque", r)
            self.assertRegex(code, r"^ONDE-1-[0-9A-Za-z]+$")
            self.assertLess(len(code), 90)
            self.assertEqual(lire("casque", code), r)
        self.assertLess(len(coder("casque", SIMPLE)), 45)

    def test_meme_son_chez_l_ami(self):
        lu = lire("casque", coder("casque", AVANCE))
        texte = lambda r: generer([Bande(b["t"], b["f"], b["g"], b["q"]) for b in r["b"]])
        self.assertEqual(texte(lu), texte(AVANCE))

    def test_micro(self):
        code = coder("micro", {**AVANCE, "fx": [[True, 50], [True, 60], [True, 70]]})
        self.assertTrue(code.startswith("ONDE-M-1-"))
        self.assertEqual(lire("micro", code)["fx"], [[False, 0], [True, 60], [False, 0]])

    def test_au_hasard(self):
        h = random.Random(1)
        for _ in range(300):
            r = {"b": [{"f": h.randint(20, 20000), "g": h.randint(-1200, 1200) / 100, "q": h.randint(30, 800) / 100, "t": h.choice(["peaking", "lowshelf", "highshelf"])} for _ in range(10)],
                 "fx": [[h.random() < 0.5, h.randint(0, 100)] for _ in range(3)], "voix": h.choice(["claire", "grave", "sobre"])}
            self.assertEqual(lire("casque", coder("casque", r)), r)

    def test_rien_sur_l_auteur(self):
        self.assertEqual(coder("casque", {**SIMPLE, "preset": "Casque de Camille", "mine": {"x": 1}, "correction": "DT 990"}), coder("casque", SIMPLE))

    def test_recopie_par_une_messagerie(self):
        code = coder("casque", SIMPLE)
        for t in (f"  {code}\n", f"`{code}`", f"« {code} »", code[:20] + "\n" + code[20:], code.replace("-", "–", 1)):
            self.assertEqual(lire("casque", t), SIMPLE)

    def test_un_signe_change_est_toujours_vu(self):
        for page, r in (("casque", SIMPLE), ("micro", {**AVANCE, "fx": [[False, 0], [True, 100], [False, 0]]})):
            code = coder(page, r)
            debut = code.rindex("-") + 1
            for i in range(debut, len(code)):
                for c in _SIGNES:
                    if c != code[i]:
                        with self.assertRaisesRegex(ValueError, "abîmé"):
                            lire(page, code[:i] + c + code[i + 1:])
                with self.assertRaisesRegex(ValueError, "abîmé"):
                    lire(page, code[:i])

    def test_messages(self):
        code = coder("casque", SIMPLE)
        for page, texte, raison in (("casque", "", "Colle d'abord"), ("casque", "bonjour", "pas un code d'Onde"), ("casque", "ONDE-OOOOOOOOOO", "abîmé"), ("casque", None, "pas un code"),
                                    ("micro", code, "réglage de casque"), ("casque", coder("micro", SIMPLE), "réglage de micro"), ("casque", code.replace("-1-", "-2-"), "plus récente"),
                                    ("casque", code.replace("-1-", "-0-"), "abîmé"), ("casque", "ONDE-1-" + "z" * 5000, "abîmé"), ("casque", "ONDE-1-0" + code[7:] + "é", "abîmé")):
            with self.subTest(texte), self.assertRaisesRegex(ValueError, raison):
                lire(page, texte)

    def test_valeurs_hors_limites_refusees_meme_avec_une_bonne_somme(self):
        """Un code fabriqué exprès : fréquence, gain, largeur, type, effet ou longueur impossibles."""
        def fabriquer(bits):
            n = int("1" + bits, 2)
            n, corps = n << 32 | _controle("casque", n), ""
            while n:
                n, r = divmod(n, 62)
                corps = _SIGNES[r] + corps
            return "ONDE-1-" + corps
        b, fin = lambda t, f, q, g: f"1{t:02b}{f:015b}{q:010b}{g:012b}", "0" * 24 + "00"
        suite = "0" + f"{1200:012b}"
        self.assertEqual(lire("casque", fabriquer(b(0, 1000, 100, 1200) + suite * 9 + fin))["b"][0], {"f": 1000, "g": 0, "q": 1, "t": "peaking"})
        for mauvais in (b(3, 1000, 100, 1200), b(0, 19, 100, 1200), b(0, 20001, 100, 1200), b(0, 1000, 29, 1200), b(0, 1000, 801, 1200), b(0, 1000, 100, 2401)):
            with self.assertRaisesRegex(ValueError, "abîmé"):
                lire("casque", fabriquer(mauvais + suite * 9 + fin))
        for f in ("0" * 24 + "11", "01100101" + "0" * 16 + "00", fin + "0", fin[1:]):
            with self.assertRaisesRegex(ValueError, "abîmé"):
                lire("casque", fabriquer(suite * 10 + f))

    def test_reglage_impossible_a_partager(self):
        api = Api("reglages.json")
        for mauvais in ({**SIMPLE, "b": SIMPLE["b"][:9]}, {**SIMPLE, "voix": "x"}, {**SIMPLE, "b": [{**SIMPLE["b"][0], "g": float("nan")}, *SIMPLE["b"][1:]]}):
            self.assertIn("erreur", api.coder_reglage("casque", mauvais))
        self.assertIn("erreur", api.coder_reglage("autre", SIMPLE))
        self.assertIn("abîmé", api.lire_code("casque", "ONDE-1-abc")["erreur"])


@unittest.skipUnless(NAVIGATEUR, "ni Chrome ni Edge")
class PageTest(unittest.TestCase):
    def essayer(self, page, recu):
        avant = f"F.coder_reglage=(p,s)=>({{code:'ONDE-'+p+s.b[4].f}});F.lire_code=(p,t)=>t=='bon'?{{reglage:{json.dumps(recu)}}}:{{erreur:'Ce code est abîmé.'}};"
        return jouer("""$$('pg1').click();await pause(60);const o=[$$('pgc').value],lu=()=>{const s=dernier('enregistrer')?.[0]??REG;return VUE=='micro'?s.micro:s},son=()=>{const s=lu();return{b:s.b,fx:s.fx,voix:s.voix,preset:s.preset}};
 $$('pgr').value='faux';$$('pge').click();await pause(60);o.push(texte('pgs'),$$('dl').open,son());$$('pgr').value='bon';$$('pge').click();await pause(60);o.push($$('dl').open,son());$$('un').click();await pause(60);o.push(son());return o""".replace("VUE", repr(page)),
                     reglages("micro" if page == "micro" else "egaliseur"), avant=avant)

    def test_essayer_puis_annuler(self):
        for page in ("casque", "micro"):
            with self.subTest(page):
                recu = lire(page, coder(page, AVANCE))
                r = self.essayer(page, recu)
                avant = reglages()["micro"] if page == "micro" else reglages()
                avant = {k: avant[k] for k in ("b", "fx", "voix", "preset")}
                self.assertEqual(r, [f"ONDE-{page}{avant['b'][4]['f']}", "Ce code est abîmé.", True, avant, False, {**recu, "preset": ""}, avant])


if __name__ == "__main__":
    unittest.main()
