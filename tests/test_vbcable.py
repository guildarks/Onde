import tempfile
import unittest
import zipfile
from pathlib import Path

from onde import elevation, reglages, telechargement, vbcable
from onde.vbcable import Cable

RAZER, MICRO, AUTRE = {"id": "{r}", "nom": "Casque"}, {"id": "{m}", "nom": "Micro"}, {"id": "{a}", "nom": "Écran"}
ECRAN = {"id": "{e}", "nom": "Écran", "ecran": True}
CABLE, CABLE_MICRO = {"id": "{c}", "nom": "CABLE Input (VB-Audio Virtual Cable)"}, {"id": "{cm}", "nom": "CABLE Output (VB-Audio Virtual Cable)"}
VIDE = {"a_redemarrer": False, "remis": "", "attendus": [], "changes": [], "canaux": "", "reprise": False, "moitie": False}
TOUS = {"sortie": RAZER, "appels": RAZER, "micro": MICRO, "micro_appels": MICRO}
PRIS = {"sortie": CABLE, "appels": CABLE, "micro": CABLE_MICRO, "micro_appels": CABLE_MICRO}


class Faux:
    """prend : le câble devient la sortie et le micro dès son installation, comme vu en vrai."""
    def __init__(self, present=False, effet="accepte", prend=False, canaux=2, tetu=False):
        self.present, self.effet, self.demarre, self.lances, self.prend, self.canaux, self.tetu = present, effet, 1000, [], prend, canaux, tetu
        self.par_defaut, self.brancher, self.choisis, self.inscrits, self.reglages, self.pendant = dict(TOUS), {"{r}", "{m}", "{a}", "{e}"}, [], 0, 0, lambda: None

    moitie = False
    def installe(self): return self.present
    def montre(self): return self.present or self.moitie
    def defauts(self): return dict(self.par_defaut)
    def branches(self): return set(self.brancher)
    def allume(self): return self.demarre
    def inscrire(self): self.inscrits += 1
    delegue = False
    def deleguer(self):
        if self.delegue: self.present = True
        return self.delegue
    def remettre(self): self.remises = getattr(self, "remises", 0) + 1
    def cable(self): return ("{c}", self.canaux) if self.present else None

    def regler_canaux(self, appareil, canaux):
        self.reglages += 1
        if self.tetu: raise OSError("refus")
        self.canaux = canaux

    def choisir(self, role, i):
        self.choisis.append(role)
        if not self.tetu: self.par_defaut[role] = next(a for a in (RAZER, MICRO, AUTRE, ECRAN, CABLE, CABLE_MICRO) if a["id"] == i)

    def lancer(self, programme):
        self.lances.append((programme.name, programme.is_file()))
        self.pendant()
        if self.effet == "refuse": raise elevation.Refus("non")
        if self.effet == "erreur": raise RuntimeError
        self.present = self.effet == "accepte"
        if self.present:
            self.brancher |= {"{c}", "{cm}"}
            if self.prend: self.par_defaut = dict(PRIS)


class VbCableTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.zip = self.d / "x.zip"
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr(vbcable.INSTALLEUR, b"faux")
            z.writestr("pilote.sys", b"x")
        for nom, v in (("EMPREINTE", telechargement.empreinte(self.zip)), ("EMPREINTE_INSTALLEUR", __import__("hashlib").sha256(b"faux").hexdigest())):
            self.addCleanup(setattr, vbcable, nom, getattr(vbcable, nom))
            setattr(vbcable, nom, v)

    def cable(self, **o):
        self.s, self.t, self.dits = Faux(**o), 0, []
        self.addCleanup(setattr, vbcable.time, "sleep", vbcable.time.sleep); vbcable.time.sleep = lambda s: None
        return self.ouvrir()

    def ouvrir(self):
        """Un nouvel Onde, avec le même Windows et le même dossier."""
        return Cable(self.d, self.s, self.zip, lambda *a: self.dits.append(a[0]), lambda: self.t)

    def suivre(self, c, secondes=0):
        for _ in range(1 + secondes // 5):
            c.suivre(); self.t += 5 if secondes else 0
        return c.etat()

    def redemarrer(self):
        self.s.demarre += 500; self.t += 100
        c = self.ouvrir(); c.au_lancement()
        return c

    def test_deja_installe_rien_n_est_lance(self):
        c = self.cable(present=True)
        self.assertEqual((c.installer(), self.s.lances, (self.d / "cable.json").exists()), ("deja", [], False))

    def test_installe_puis_tout_est_reste_pareil(self):
        c = self.cable()
        self.assertEqual((c.installer(), self.s.lances, self.s.inscrits), ("fait", [(vbcable.INSTALLEUR, True)], 1))
        self.assertEqual((self.suivre(c), self.s.canaux), (VIDE | {"a_redemarrer": True, "canaux": "ok"}, 8))
        c = self.redemarrer()
        self.assertEqual((c.etat(), c.reprise, c.attend), (VIDE | {"canaux": "ok", "reprise": True}, True, True))
        c.vu("reprise"); self.suivre(c, 130)
        self.assertEqual((c.etat(), c.reprise, c.attend, self.s.choisis, self.dits), (VIDE | {"canaux": "ok"}, False, False, [], []))

    def test_tout_est_remis_des_l_installation_puis_apres_le_redemarrage(self):
        c = self.cable(prend=True); c.installer(); e = self.suivre(c)
        self.assertEqual((self.s.par_defaut, e["remis"], self.dits), (TOUS, "", []))  # le son est gardé, sans rien annoncer avant le redémarrage
        self.s.par_defaut = dict(PRIS)  # Windows recommence au démarrage
        c = self.redemarrer()
        self.assertEqual((self.s.par_defaut, c.etat()["remis"], len(self.dits)), (TOUS, "Ta sortie et ton micro ont été remis", 0))  # la page de reprise le dit, pas la petite carte
        self.suivre(c, 130); self.assertFalse(c.attend)

    def test_seulement_ce_qui_est_passe_sur_le_cable(self):
        c = self.cable(); c.installer(); self.s.par_defaut |= {"appels": CABLE, "micro": AUTRE}
        self.assertEqual((self.suivre(c)["remis"], self.s.choisis, self.s.par_defaut["micro"]), ("", ["appels"], AUTRE))  # dit seulement après le redémarrage
        self.assertEqual(self.suivre(self.redemarrer())["remis"], "Ta sortie a été remise")

    def test_choix_de_l_utilisateur_jamais_defait(self):
        c = self.cable(prend=True); c.installer(); self.suivre(c, 20); self.s.par_defaut["sortie"] = CABLE  # il le reprend, avant le redémarrage
        self.suivre(c); self.suivre(c); self.assertEqual(self.s.par_defaut["sortie"], CABLE)
        c = self.redemarrer(); self.suivre(c, 130)
        self.assertEqual((self.s.par_defaut["sortie"], c.attend), (CABLE, False))
        for r in PRIS: self.s.par_defaut[r] = PRIS[r]  # et bien plus tard
        self.suivre(self.redemarrer(), 20); self.assertEqual(self.s.par_defaut, PRIS)

    def test_cable_choisi_sans_qu_il_ait_rien_pris(self):
        c = self.cable(); c.installer(); self.suivre(c, 20); self.s.par_defaut["sortie"] = CABLE; self.suivre(c)
        self.suivre(self.redemarrer(), 20); self.assertEqual((self.s.par_defaut["sortie"], self.s.choisis), (CABLE, []))

    def test_windows_change_encore_un_peu_apres_le_demarrage(self):
        """La clé du casque se rebranche 40 s après l'ouverture de session : Windows reprend le câble et l'écran."""
        c = self.cable(prend=True); c.installer(); self.suivre(c, 20); c = self.redemarrer(); self.suivre(c, 40)
        for fois in range(2):
            self.s.brancher -= {"{r}"}; self.s.par_defaut |= {"sortie": ECRAN, "appels": ECRAN, "micro": CABLE_MICRO}; self.suivre(c)
            self.t += 5; self.s.brancher |= {"{r}"}; self.suivre(c)
            self.assertEqual(self.s.par_defaut, TOUS, fois)
        self.assertTrue(c.attend); self.suivre(c, 130); self.assertEqual((c.attend, self.s.par_defaut), (False, TOUS))

    def test_windows_passe_sur_l_ecran(self):
        c = self.cable(); c.installer(); self.s.par_defaut |= {"sortie": ECRAN, "appels": ECRAN}; self.suivre(c)
        self.assertEqual((self.s.par_defaut, c.etat()["remis"]), (TOUS, ""))
        self.s.par_defaut |= {"appels": ECRAN}; c = self.redemarrer(); self.assertEqual((self.s.par_defaut, c.etat()["remis"]), (TOUS, "Ta sortie a été remise"))

    def test_ecran_choisi_par_l_utilisateur(self):
        c = self.cable(); c.installer(); self.suivre(c, 20); self.s.par_defaut["sortie"] = ECRAN; self.suivre(c, 20)
        self.assertEqual((self.s.par_defaut["sortie"], self.s.choisis), (ECRAN, []))
        self.s.par_defaut["sortie"] = CABLE; c = self.redemarrer(); self.assertEqual(self.s.par_defaut["sortie"], ECRAN)  # c'est ce choix qui est remis
        self.suivre(c, 20); self.s.par_defaut["appels"] = ECRAN; self.suivre(c, 130)  # et après le redémarrage
        self.assertEqual((self.s.par_defaut["appels"], c.attend), (ECRAN, False))

    def test_choix_fait_onde_ferme_apres_le_redemarrage(self):
        c = self.cable(); c.installer(); self.suivre(c, 20); self.suivre(self.redemarrer(), 20)
        self.s.par_defaut["sortie"] = CABLE; self.suivre(self.ouvrir(), 130)
        self.assertEqual(self.s.par_defaut["sortie"], CABLE)

    def test_windows_s_entete(self):
        """Jamais une lutte sans fin."""
        c = self.cable(prend=True); c.installer()
        for i in range(30):
            self.s.brancher ^= {"{x}"}; self.s.par_defaut["sortie"] = CABLE; self.suivre(c)
        self.assertLessEqual(self.s.choisis.count("sortie"), 5)

    def test_a_moitie_retire(self):
        """Désinstallé sans redémarrer : rien n'est lancé par-dessus, et la fiche d'une installation en cours reste."""
        c = self.cable(); self.s.moitie = True
        self.assertEqual((c.installer(), self.s.lances, c.etat()["moitie"]), ("redemarrer", [], True))
        c = self.cable(prend=True); c.installer(); self.s.present, self.s.moitie = False, True; self.suivre(c)
        self.assertEqual((self.s.par_defaut, (self.d / "cable.json").exists()), (TOUS, True))

    def test_le_cable_prend_la_place_juste_apres_s_etre_montre(self):
        """Windows branche le câble, puis en fait la sortie un instant après : ce n'est pas l'utilisateur."""
        c = self.cable(); c.installer(); self.suivre(c); self.t += 1; self.s.par_defaut = dict(PRIS); self.suivre(c)
        self.assertEqual(self.s.par_defaut, TOUS)
        c = self.redemarrer(); self.t += 1; self.s.par_defaut = dict(PRIS); self.suivre(c)
        self.assertEqual(self.s.par_defaut, TOUS)

    def test_nouvel_appareil_choisi_avant_le_redemarrage(self):
        c = self.cable(); c.installer(); self.suivre(c); self.s.par_defaut["sortie"] = AUTRE; self.suivre(c, 20)
        self.s.par_defaut["sortie"] = CABLE; self.redemarrer()
        self.assertEqual(self.s.par_defaut["sortie"], AUTRE)

    def test_casque_debranche_au_redemarrage_on_attend(self):
        c = self.cable(prend=True); c.installer(); self.suivre(c); self.s.par_defaut = dict(PRIS); self.s.brancher -= {"{r}"}
        c = self.redemarrer(); e = self.suivre(c, 30)
        self.assertEqual((e["attendus"], e["changes"], c.attend, self.s.par_defaut["sortie"], self.s.par_defaut["micro"]), (["Casque"], [], True, CABLE, MICRO))
        c.vu("reprise"); c = self.redemarrer(); self.assertEqual(self.suivre(c)["attendus"], ["Casque"])  # même après un autre redémarrage
        self.s.brancher.add("{r}"); e = self.suivre(c)
        self.assertEqual((self.s.par_defaut, e["attendus"], e["remis"], self.dits[-1]), (TOUS, [], "Ta sortie et ton micro ont été remis", "Ta sortie a été remise"))

    def test_windows_ne_garde_pas_le_choix(self):
        c = self.cable(prend=True, tetu=True); c.installer(); self.suivre(c, 20)
        self.assertEqual(([x["role"] for x in c.etat()["changes"]], len(self.s.choisis) < 8), ([*TOUS], True))
        with self.assertRaises(OSError): c.remettre()
        self.s.tetu = False; c.remettre(); c.suivre()
        self.assertEqual((self.s.par_defaut, c.etat()["changes"]), (TOUS, []))

    def test_laisser_ainsi_ne_redemande_plus(self):
        c = self.cable(prend=True, tetu=True); c.installer(); self.suivre(c, 20); c.laisser()
        self.assertEqual(c.etat()["changes"], [])
        self.s.tetu = False; self.suivre(self.redemarrer(), 20); self.assertEqual(self.s.par_defaut, PRIS)

    def test_fiche_de_la_0_48(self):
        """Elle ne notait ni la reprise ni ce qui est fait : on remet, sans la page."""
        c = self.cable(present=True, prend=True); self.s.brancher |= {"{c}", "{cm}"}; self.s.par_defaut |= {"appels": CABLE, "micro_appels": CABLE_MICRO}
        reglages.ecrire(self.d / "cable.json", {"avant": TOUS, "demarrage": 200})
        c.au_lancement()
        self.assertEqual((self.s.par_defaut, c.reprise, c.etat()["remis"], self.s.canaux, self.s.inscrits), (TOUS, False, "Ta sortie et ton micro ont été remis", 8, 0))
        self.suivre(c, 130); self.assertFalse(c.attend)

    def test_pas_encore_redemarre_la_reprise_est_reinscrite(self):
        c = self.cable(); c.installer(); self.ouvrir().au_lancement(); self.assertEqual(self.s.inscrits, 2)
        self.redemarrer(); self.assertEqual(self.s.inscrits, 2)

    def test_reprise_impossible_a_inscrire_l_installation_reste(self):
        c = self.cable(); self.s.inscrire = lambda: (_ for _ in ()).throw(OSError("registre"))
        with self.assertLogs("onde.vbcable", "ERROR"): self.assertEqual(c.installer(), "fait")

    def test_suivi_pendant_l_installation_garde_la_fiche(self):
        c = self.cable(prend=True); self.s.pendant = c.suivre
        self.assertEqual(c.installer(), "fait"); self.suivre(c); self.assertEqual(self.s.par_defaut, TOUS)

    def test_cable_retire_la_fiche_part(self):
        c = self.cable(); c.installer(); self.s.present = False; c.suivre()
        self.assertEqual((c.etat(), (self.d / "cable.json").exists()), (VIDE, False))

    def test_7_1_une_fois_puis_la_stereo_choisie_reste(self):
        c = self.cable(); c.installer(); self.suivre(c); c = self.redemarrer(); self.suivre(c, 20); self.s.canaux = 2
        self.suivre(self.redemarrer(), 20); self.assertEqual(self.s.canaux, 2)

    def test_7_1_perdu_au_redemarrage_est_refait(self):
        c = self.cable(); c.installer(); self.suivre(c); self.s.canaux = 2; c = self.redemarrer()
        self.assertEqual((self.s.canaux, c.etat()["canaux"]), (8, "ok"))

    def test_7_1_refuse_l_aide_a_la_main(self):
        c = self.cable(tetu=True); c.installer()
        with self.assertLogs("onde.vbcable", "ERROR"): e = self.suivre(c, 20)
        self.assertEqual((e["canaux"], self.s.reglages, c.regler_71()), ("echec", 1, False))

    def test_retirer(self):
        """« Remove Driver » : le câble emporte la sortie, Windows passe sur l'écran ; les vrais appareils reviennent."""
        c = self.cable(present=True); reglages.ecrire(self.d / "cable.json", {"avant": TOUS, "demarrage": 1})
        def retire(): self.s.effet, self.s.moitie = "ferme", True; self.s.par_defaut |= {"appels": ECRAN, "micro": CABLE_MICRO}
        self.s.pendant = retire
        self.assertEqual((c.retirer(), self.s.par_defaut, self.s.remises, (self.d / "cable.json").exists()), ("retire", TOUS, 1, False))
        self.assertEqual((c.retirer(), len(self.s.lances), c.installer()), ("retire", 1, "redemarrer"))  # déjà fait : reste le redémarrage

    def test_retirer_refuse_ou_absent(self):
        for effet in ("accepte", "refuse"):  # fenêtre fermée sans « Remove Driver », ou accord de Windows refusé
            c = self.cable(present=True, effet=effet); self.assertEqual((c.retirer(), self.s.choisis), ("refuse", []))
        self.assertEqual(self.cable().retirer(), "absent")

    def test_refuse_ferme_ou_en_panne(self):
        for effet, r in (("refuse", "refuse"), ("ferme", "refuse"), ("erreur", "echec")):
            self.assertEqual((self.cable(effet=effet).installer(), (self.d / "cable.json").exists()), (r, False), effet)

    def test_paquet_absent_ou_modifie_jamais_lance(self):
        c = self.cable(); vbcable.EMPREINTE = "0" * 64
        self.assertEqual((c.installer(), self.s.lances), ("echec", []))
        self.zip.unlink()
        self.assertEqual((c.installer(), self.s.lances), ("echec", []))

    def test_fiche_abimee(self):
        for t in ("{", "[]", '{"avant": 3}', '{"avant": {}, "demarrage": "x"}'):
            (self.d / "cable.json").write_text(t); self.assertEqual(self.cable().etat()["changes"], [])

    def test_mentions_demandees_par_vb_audio(self):
        r = Path(__file__).parents[1]
        for f in ("onde/web/index.html", "installeur/onde.iss", "installeur/Lis-moi - bêta.txt", "licences/vbcable.txt"):
            t = (r / f).read_text("utf-8-sig")
            for mot in ("VB-Audio", "www.vb-cable.com", "donationware", "don est bienvenu"):
                self.assertIn(mot, t, f)
        for f in r.rglob("*.py"):
            if not {"build", ".venv"} & set(f.parts) and f.name != Path(__file__).name:
                self.assertNotRegex(f.read_text("utf-8"), r"VBCable_(AB|CD)_", f.name)

    def test_paquet_absent_du_depot(self):
        import subprocess
        suivis = subprocess.run(["git", "ls-files"], cwd=Path(__file__).parents[1], capture_output=True, text=True, encoding="utf-8").stdout
        self.assertNotRegex(suivis, r"(?i)vbcable.*\.(zip|exe|sys)")


if __name__ == "__main__":
    unittest.main()
