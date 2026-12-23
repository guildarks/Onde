import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from onde.installation_apo import ApoIntrouvable
from onde.verification import du_pc

R = Path(__file__).parents[1]


class Verification(unittest.TestCase):
    def test_manque_du_pc(self):
        def absent():
            raise ApoIntrouvable("absent")

        def panne():
            raise ImportError("module oublié")
        self.assertEqual([du_pc(absent), du_pc(lambda: None), du_pc(lambda: "ici")], ["absent", "absent", "ici"])
        self.assertRaises(ImportError, du_pc, panne)

    def test_pc_neuf(self):
        """Le contrôle entier, sans Equalizer APO ni sortie audio : s'il échoue, l'installeur refuse tous les nouveaux utilisateurs."""
        code = ("import sys\nfrom onde import installation_apo as a, sorties as s, verification as v\n"
                "absent = lambda valeur='ConfigPath': None\n"
                "a.dossier_config.__defaults__ = a.selecteur.__defaults__ = (absent,)\ns.lire_sortie = lambda: None\nsys.exit(v.verifier(sys.argv[1]))")
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "rapport.json"
            p = subprocess.run([sys.executable, "-c", code, str(f)], cwd=R, capture_output=True, timeout=100)
            r = json.loads(f.read_text("utf-8"))
            self.assertEqual((p.returncode, r["ok"], r.get("erreur"), r.get("apo"), r.get("sortie")), (0, True, None, "absent", "absent"))


if __name__ == "__main__":
    unittest.main()
