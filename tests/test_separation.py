"""Le réglage du casque ne change jamais la voix, et celui du micro jamais le casque."""
import tempfile
import unittest
from pathlib import Path

from onde.api import Api
from onde.profils import FOURNIS, MICRO
from tests.moteur_apo import lignes_actives

CASQUE, MICRO_1, MICRO_2, MICRO_3 = (f"{{{c * 8}-1111-1111-1111-111111111111}}" for c in "0abc")
FREQ = (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)


def page(gains, by=False, fx=((False, 50),) * 3):
    return {"b": [{"t": "lowshelf" if i == 0 else "highshelf" if i == 9 else "peaking", "f": f, "g": g, "q": 1}
                  for i, (f, g) in enumerate(zip(FREQ, gains))], "fx": fx, "by": by, "voix": "grave"}


class SeparationTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.appels = None
        (self.d / "config.txt").write_text("")
        self.api = Api(self.d / "Onde" / "reglages.json", trouver_apo=lambda: self.d, lire_sortie=lambda: None,
                       lire_micro=lambda: {"guid": MICRO_1, "nom": "Micro", "frequence": 48000, "apo": True, "appels": self.appels})
        self.api.brancher(page(FOURNIS["Plat"]))
        self.api.brancher_micro(page(MICRO["Plat"]))

    def voix(self, guid=MICRO_1):
        return lignes_actives(self.d, f"Microphone Razer {guid}", "capture")

    def casque(self):
        return [lignes_actives(self.d, f"Casque Razer {CASQUE}", e) for e in ("pre-mix", "post-mix")]

    def test_le_casque_ne_change_jamais_la_voix(self):
        tout = ((True, 100),) * 3
        for nom, gains in MICRO.items():
            self.api.appliquer_micro(page(gains))
            attendu = self.voix()
            self.assertEqual(any(c == "Filter" for c, _ in attendu), nom != "Plat")
            for profil in FOURNIS.values():  # comme le ferait un clic ou un profil automatique
                for by in (False, True):  # « Comparer sans effet » du casque
                    for fx in (((False, 50),) * 3, tout):
                        self.api.appliquer(page(profil, by, fx))
                        self.assertEqual(self.voix(), attendu)

    def test_le_micro_ne_change_jamais_le_casque(self):
        self.api.appliquer(page(FOURNIS["Basses"], fx=((True, 100),) * 3))
        attendu = self.casque()
        self.assertEqual(attendu[0], [])
        self.assertIn("Copy", [c for c, _ in attendu[1]])
        for gains in MICRO.values():
            for by in (False, True):
                self.api.appliquer_micro(page(gains, by))
                self.assertEqual(self.casque(), attendu)

    def test_les_deux_micros_de_windows(self):
        self.appels = {"guid": MICRO_2, "nom": "Autre", "frequence": 48000, "apo": True}
        self.api.appliquer_micro(page(MICRO["Radio"]))
        self.assertTrue(self.voix())
        self.assertEqual(self.voix(MICRO_2), self.voix())  # une fois chacun, pas deux
        self.assertEqual(self.voix(MICRO_3), [])
        self.appels["frequence"] = 16000
        self.api.appliquer_micro(page(MICRO["Radio"]))
        self.assertNotIn("Fc 8000 Hz", str(self.voix(MICRO_2)))  # impossible à cette fréquence
        self.assertIn("Fc 8000 Hz", str(self.voix()))

    def test_le_moteur_voit_une_fuite(self):
        """Contrôle du test lui-même : sans la condition, le réglage du casque touche la voix."""
        self.api.appliquer(page(FOURNIS["Basses"]))
        f = self.d / "onde.txt"
        f.write_text("".join(l for l in f.read_text().splitlines(True) if not l.startswith(("If", "EndIf"))))
        self.assertTrue(self.voix())


if __name__ == "__main__":
    unittest.main()
