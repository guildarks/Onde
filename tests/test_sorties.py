import unittest
import uuid
import winreg
from unittest.mock import patch

from onde import demarrage, sorties
from onde.sorties import apo_dans

CASQUE = "{EC1CC9CE-FAED-4822-828A-82A81A6F018F}"


class Sorties(unittest.TestCase):
    def test_reconnait_equalizer_apo(self):
        self.assertTrue(apo_dans(["{DFF21CE1-F70F-11D0-B917-00A0C9223196}", CASQUE.lower()]))
        self.assertTrue(apo_dans([["x", "{EACD2258-FCAC-4FF4-B36D-419E924A6D79}"]]))

    def test_autre_traitement_audio(self):
        self.assertFalse(apo_dans(["{DFF21CE1-F70F-11D0-B917-00A0C9223196}", 3, b"\x00", None]))

    def test_le_cable_du_surround_mis_a_part(self):
        """Jamais proposé pour Equalizer APO, et repéré s'il y est activé."""
        cable = "CABLE Output (VB-Audio Virtual Cable)"
        lire = lambda famille, guid: {"famille": famille, "guid": guid, "nom": "x", "carte": "VB-Audio Virtual Cable" if guid == "{c}" else "Razer", "apo": True, "effets": "SFX"}
        with patch.object(sorties, "_appareil", lire), patch.object(sorties, "_par_defaut", lambda flux: (("{c}", cable), None) if flux else (("{r}", "Casque"), None)), \
                patch.object(sorties, "_traites", lambda famille: {"{c}": cable}), patch.object(sorties, "_frequence", lambda guid: 48000):
            a = sorties.appareils_par_defaut()
            self.assertEqual((a["Capture"], a["Render"]["guid"]), (None, "{r}"))
            m = sorties.lire_micro()
            self.assertEqual((m["cable"], m["apo"]), (True, False))
        with patch.object(sorties, "_appareil", lire), patch.object(sorties, "modes", lambda: {g: {"famille": "Capture", "nom": "x", "carte": lire("", g)["carte"], "mode": "SFX"} for g in ("{c}", "{r}")}):
            self.assertEqual([x["guid"] for x in sorties.cables_actifs()], ["{c}"])

    def test_choix_de_la_sortie(self):
        """Celle des appels suit seulement si c'était la même, le câble ou l'écran."""
        from onde import assistant, vbcable
        for appels, roles in (({"meme": True, "cable": False, "ecran": False}, ["sortie", "appels"]), ({"meme": False, "cable": True, "ecran": False}, ["sortie", "appels"]),
                              ({"meme": False, "cable": False, "ecran": True}, ["sortie", "appels"]), ({"meme": False, "cable": False, "ecran": False}, ["sortie"])):
            faits = []
            with patch.object(sorties, "lire_sortie", lambda: {"communication": appels}), patch.object(vbcable.Systeme, "choisir", lambda self, role, i: faits.append((role, i))):
                assistant.Systeme.choisir_sortie(None, "{x}")
            self.assertEqual(faits, [(r, "{0.0.0.00000000}.{x}") for r in roles])

    def test_ouvert_une_seule_fois_apres_le_redemarrage(self):
        """RunOnce, dans une clé d'essai : la fenêtre devant, et « Lancer Onde avec Windows » ne bouge pas."""
        cle = (rf"Software\Onde-essai-{uuid.uuid4()}", demarrage.UNE_FOIS[1])
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, cle[0])
        demarrage.une_fois(cle)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle[0]) as c:
            commande = winreg.QueryValueEx(c, cle[1])[0]
        self.assertRegex(commande, r" --reprise \d{10}$"); self.assertNotIn("--cache", commande)
        self.assertTrue(demarrage.UNE_FOIS[0].endswith("RunOnce"))


if __name__ == "__main__":
    unittest.main()
