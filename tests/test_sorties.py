import unittest

from onde.sorties import apo_dans

CASQUE = "{EC1CC9CE-FAED-4822-828A-82A81A6F018F}"


class Sorties(unittest.TestCase):
    def test_reconnait_equalizer_apo(self):
        self.assertTrue(apo_dans(["{DFF21CE1-F70F-11D0-B917-00A0C9223196}", CASQUE.lower()]))
        self.assertTrue(apo_dans([["x", "{EACD2258-FCAC-4FF4-B36D-419E924A6D79}"]]))

    def test_autre_traitement_audio(self):
        self.assertFalse(apo_dans(["{DFF21CE1-F70F-11D0-B917-00A0C9223196}", 3, b"\x00", None]))


if __name__ == "__main__":
    unittest.main()
