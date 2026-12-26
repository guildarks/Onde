import json
import tempfile
import unittest
from pathlib import Path

from onde import surround
from onde.config_apo import Effets
from onde.surround import CHUTES, Sortie, Surround
from tests.vraie_page import NAVIGATEUR, jouer

CABLE, CASQUE, ECRAN = Sortie("{cable}", "CABLE Input", 8), Sortie("{casque}", "Casque", 0, 1), Sortie("{ecran}", "Écran", 0, 9)


class FausseLiaison:
    def __init__(self, pid, sortie, effet):
        self.pid, self.sortie, self.effets, self.mort, self.fini, self.lu = pid, sortie, [effet], None, False, {"recu": 2, "retard": 51.2}

    def effet(self, oui): self.effets.append(oui)
    def code(self): return self.mort
    def finir(self): self.fini = True
    def laisser(self): self.fini = "laissée"


class FauxCable:
    installe, resultat, changes, attend, regle, vus = False, "fait", [], False, False, ()
    def suivre(self): pass
    def vu(self, quoi): self.vus += (quoi,)
    def regler_71(self): return self.regle
    def installer(self): self.installe = self.resultat == "fait"; return self.resultat
    def etat(self): return {"a_redemarrer": self.installe, "remis": "", "attendus": [], "changes": self.changes, "canaux": "", "reprise": False}
    def remettre(self): self.changes = []
    def laisser(self): self.changes = []


class Faux:
    """Windows : jeux ouverts {exe: pid}, leur sortie, et ceux qui ont déjà du son."""
    disponible, demarre = True, 1000

    def __init__(self):
        self.cable, self.sorties, self.defaut, self.jeux, self.routes, self.sons, self.liaisons, self.refus = CABLE, [ECRAN, CASQUE], "{casque}", {}, {}, set(), [], False
        self.traces, self.memoire, self.inscrit, self.veilles, self.tetus, self.effaces = {}, {}, None, 0, set(), []  # traces : le registre ; tetus : jeux qui ne suivent pas Windows

    def age(self): return self.demarre
    def relire(self): pass
    def appareils(self): return self.cable, self.sorties, self.defaut
    def ouverts(self, exes): return {e: p for e, p in self.jeux.items() if e in exes}
    def parmi(self, pid, pids): return pid in pids
    def sonnent(self, sortie): return {p for p in self.sons if sortie is None or self.routes.get(p, "") == sortie or p in self.tetus and sortie == "{cable}"}
    def chemin(self, pid): return f"nt{pid % 10}"
    def chemin_connu(self, exe): return "nt7"
    def inscrire(self, fichier, oui): self.inscrit = oui
    def veiller(self, fichier): self.veilles += 1; assert fichier.is_file()
    def pause(self, s): pass
    def poser_trace(self, nt, cable): avant = self.traces.get(nt, ""); self.traces[nt] = cable; return avant
    def effacer_trace(self, nt, cable, avant=""): self.effaces.append(nt); self.traces.update({nt: avant}) if self.traces.get(nt) == cable else None

    def ouvrir_son(self, pid):
        """Comme Windows : premier son depuis le démarrage, il lit le registre ; ensuite, seulement sa mémoire."""
        nt = self.chemin(pid)
        self.routes[pid] = self.memoire.setdefault(nt, self.traces.get(nt, "")); self.sons.add(pid)
    def route(self, pid): return self.routes.get(pid, "")

    def router(self, pid, sortie):
        if self.refus or pid not in self.sons:
            raise OSError("refus")
        self.routes[pid] = self.memoire[self.chemin(pid)] = sortie
        self.traces[self.chemin(pid)] = sortie  # Windows l'écrit aussi dans le registre

    def lancer(self, *a):
        self.liaisons.append(FausseLiaison(*a))
        return self.liaisons[-1]


class SurroundTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.f, self.w, self.t, self.avis = Path(d.name) / "surround.json", Faux(), 0, []
        self.vb = FauxCable()
        self.s = self.nouveau()

    def nouveau(self):
        return Surround(self.f, prevenir=lambda *a: self.avis.append(a), systeme=self.w, horloge=lambda: self.t, cable=self.vb)

    def tour(self, n=1):
        for _ in range(n):
            self.t += .5
            self.s.tour()
        return self.s.etat()

    def jouer(self, pid=7):
        self.s.ajouter("Jeu.exe", "Mon jeu"); self.s.activer(True)
        self.w.jeux, self.w.sons = {"jeu.exe": pid}, {pid}
        return self.tour()

    def test_eteint_par_defaut_ne_touche_a_rien(self):
        self.w.jeux, self.w.sons = {"jeu.exe": 7}, {7}
        self.s.ajouter("jeu.exe", "Mon jeu")
        e = self.tour(3)
        self.assertEqual((e["actif"], e["marche"], self.w.routes, self.w.liaisons), (False, False, {}, []))

    def test_seul_le_jeu_de_la_liste_est_envoye(self):
        self.w.jeux["wow.exe"] = 9
        e = self.jouer(); self.w.jeux["wow.exe"] = 9; self.w.sons.add(9); e = self.tour()
        self.assertEqual(self.w.routes, {7: "{cable}"})
        self.assertEqual((e["marche"], e["recu"], e["retard"], e["jeu"], e["sortie"]), (True, "7.1", 50, "Mon jeu", "Casque"))
        self.assertEqual((self.w.liaisons[0].pid, self.w.liaisons[0].sortie), (7, "{casque}"))

    def test_attend_le_premier_son_du_jeu(self):
        self.s.ajouter("jeu.exe", ""); self.s.activer(True); self.w.jeux = {"jeu.exe": 7}
        self.assertEqual((self.tour(3)["probleme"], self.w.routes), ("", {}))
        self.w.sons = {7}
        self.assertTrue(self.tour()["marche"])

    def test_eteindre_rend_la_sortie_d_avant(self):
        self.w.routes[7] = "{ecran}"
        self.jouer(); self.s.activer(False); e = self.tour()
        self.assertEqual((self.w.routes[7], e["marche"], self.w.liaisons[0].fini, e["a_rendre"]), ("{ecran}", False, True, []))

    def test_deja_regle_a_la_main_sur_le_cable(self):
        self.w.routes[7] = "{cable}"
        self.jouer(); self.s.activer(False); self.tour()
        self.assertEqual(self.w.routes[7], "")

    def fiche(self):
        f = self.f.with_name("surround-jeux.txt")
        return f.read_text("utf-8") if f.is_file() else ""

    def test_jeu_ferme_rendu_a_sa_prochaine_ouverture_meme_apres_un_plantage(self):
        self.jouer(); self.w.jeux = {}; self.s.activer(False)
        self.assertEqual(self.tour()["a_rendre"], ["Mon jeu"])
        self.s = self.nouveau()  # aucun arrêt propre
        self.w.jeux, self.w.sons, self.w.routes = {"jeu.exe": 17}, set(), {17: "{cable}"}
        self.assertEqual(self.tour()["a_rendre"], ["Mon jeu"])
        self.w.sons = {17}
        self.assertEqual((self.tour()["a_rendre"], self.w.routes[17]), ([], ""))
        self.tour(6)
        self.assertEqual((self.fiche(), self.w.inscrit), ("", False))

    def test_fiche_relance_et_veille_avant_de_changer_windows(self):
        vu, vrai, pose = [], self.w.router, self.w.poser_trace
        noter = lambda: vu.append(("jeu\tjeu.exe\tMon jeu\t\t0\tnt7" in self.fiche(), self.w.inscrit, self.w.veilles > 0))
        self.w.router = lambda p, s: (noter(), vrai(p, s))
        self.w.poser_trace = lambda n, c: (noter(), pose(n, c))[1]
        self.jouer()
        self.assertEqual(vu, [(True, True, True)])
        self.setUp(); vu.clear(); self.w.poser_trace = lambda n, c: (noter(), pose(n, c))[1]; pose = Faux.poser_trace.__get__(self.w)
        self.s.ajouter("Jeu.exe", "Mon jeu"); self.s.activer(True); self.w.jeux = {"jeu.exe": 7}; self.tour()
        self.assertEqual(vu, [(True, True, True)])

    def test_registre_efface_des_que_le_jeu_a_du_son(self):
        self.jouer()
        self.assertEqual((self.w.routes[7], self.w.traces), ("{cable}", {"nt7": ""}))

    def test_71_des_le_premier_lancement(self):
        self.s.ajouter("Jeu.exe", "Mon jeu"); self.s.activer(True); self.w.jeux = {"jeu.exe": 7}; self.tour()
        self.assertEqual(self.w.traces["nt7"], "{cable}")
        self.w.ouvrir_son(7); e = self.tour()
        self.assertEqual((e["marche"], e["relancer"], self.w.traces["nt7"]), (True, False, ""))

    def test_jeu_deja_entendu_relance_conseillee_seulement_en_stereo(self):
        e = self.jouer(); self.assertFalse(e["relancer"])
        self.w.liaisons[0].lu = {"recu": 1}
        self.assertTrue(self.tour()["relancer"])
        self.w.jeux, self.w.routes[17], self.w.sons = {"jeu.exe": 17}, "{cable}", {17}; self.tour(); self.w.liaisons[-1].lu = {"recu": 1}
        self.assertFalse(self.tour()["relancer"])  # jeu stéréo pour de bon

    def test_jeu_ferme_sans_avoir_eu_de_son(self):
        self.s.ajouter("Jeu.exe", "Mon jeu"); self.s.activer(True); self.w.jeux = {"jeu.exe": 7}; self.tour(); self.w.jeux = {}; self.tour()
        self.assertEqual(self.w.traces, {"nt7": ""})

    def test_sortie_d_avant_remise_dans_le_registre(self):
        self.w.traces["nt7"] = "{ecran}"; self.s.ajouter("Jeu.exe", ""); self.s.activer(True); self.w.jeux = {"jeu.exe": 7}; self.tour()
        self.w.ouvrir_son(7); self.tour()
        self.assertEqual(self.w.traces["nt7"], "{ecran}")
        self.s.activer(False); self.tour()
        self.assertEqual(self.w.routes[7], "{ecran}")

    def test_jeu_qui_ne_suit_pas_garde_la_liaison_jusqu_a_sa_fermeture(self):
        self.jouer(); self.w.tetus = {7}; self.s.activer(False); e = self.tour(20)
        self.assertEqual((self.w.routes[7], e["reste"], e["marche"], self.w.liaisons[-1].fini, self.w.liaisons[-1].effets[-1]), ("", ["Mon jeu"], False, False, False))
        self.w.liaisons[-1].mort = 5; self.tour()
        self.assertEqual(len(self.w.liaisons), 2)  # relancée, même surround éteint
        self.w.jeux, self.w.sons = {}, set(); e = self.tour()
        self.assertEqual((e["reste"], self.w.liaisons[-1].fini, self.fiche()), ([], True, ""))

    def test_rallume_pendant_que_le_jeu_ne_suivait_pas(self):
        self.jouer(); self.w.tetus = {7}; self.s.activer(False); self.tour(3); self.s.activer(True); e = self.tour(2)
        self.assertEqual((e["marche"], e["reste"], self.w.liaisons[-1].effets[-1], self.w.routes[7]), (True, [], True, "{cable}"))

    def test_retirer_le_jeu_rend_sa_sortie(self):
        self.jouer(); self.s.retirer("jeu.exe"); self.tour(8)
        self.assertEqual((self.w.routes[7], self.fiche(), self.w.liaisons[0].fini), ("", "", True))

    def test_windows_redemarre(self):
        self.jouer(); self.w.traces["nt7"] = "{cable}"  # coupure de courant avant l'effacement
        self.w.demarre = 60; self.w.jeux, self.w.sons, self.w.routes, self.w.memoire = {}, set(), {}, {}
        e = self.nouveau().etat()
        self.assertEqual((e["a_rendre"], self.w.traces["nt7"], self.fiche(), self.w.inscrit), ([], "", "", False))

    def test_onde_rouvert_sans_redemarrage_garde_la_fiche(self):
        self.jouer(); self.w.jeux = {}; self.w.demarre += 9000
        self.s = self.nouveau(); self.s.activer(False)
        self.assertEqual(self.tour()["a_rendre"], ["Mon jeu"])

    def test_eteint_pendant_le_lancement_du_jeu(self):
        self.s.ajouter("Jeu.exe", "Mon jeu"); self.s.activer(True); self.w.jeux = {"jeu.exe": 7}; self.tour(); self.s.activer(False); self.tour()
        self.assertEqual(self.w.traces["nt7"], "")
        self.w.ouvrir_son(7); self.tour(6)
        self.assertEqual((self.w.routes[7], self.fiche()), ("", ""))

    def test_ancien_format_repris_une_fois(self):
        self.f.write_text(json.dumps({"actif": False, "jeux": [{"exe": "jeu.exe", "nom": "Mon jeu"}], "routes": {"jeu.exe": ""}, "oublie": None}), "utf-8")
        self.s = self.nouveau(); self.assertEqual(self.tour()["a_rendre"], ["Mon jeu"])
        self.assertNotIn("routes", json.loads(self.f.read_text("utf-8")))
        self.assertIn("nt7", self.fiche())

    def test_changement_fait_dans_windows_respecte(self):
        self.jouer(); self.w.routes[7] = "{ecran}"; e = self.tour(3)
        self.assertEqual((self.w.routes[7], e["marche"]), ("{ecran}", False))
        self.s.activer(False); self.tour()
        self.assertEqual(self.w.routes[7], "{ecran}")

    def test_liaison_arretee_relancee_et_annoncee(self):
        self.jouer(); self.w.liaisons[0].mort = 5; e = self.tour()
        self.assertEqual((e["marche"], len(self.w.liaisons), self.avis), (True, 2, [("Surround interrompu", "Onde le relance")]))

    def test_trop_d_arrets_rend_le_jeu_au_casque(self):
        self.jouer()
        for _ in range(4 * CHUTES):
            if self.w.liaisons[-1].mort is None:
                self.w.liaisons[-1].mort = 5
            e = self.tour()
        self.assertEqual((len(self.w.liaisons), e["probleme"], self.w.routes[7], e["marche"]), (CHUTES, "abandon", "", False))
        self.assertEqual(len(self.avis), 2)
        self.w.jeux = {}; self.tour(); self.w.jeux, self.w.sons = {"jeu.exe": 8}, {8}  # relancé : nouvel essai
        self.assertTrue(self.tour()["marche"])

    def test_casque_debranche_puis_revenu(self):
        self.jouer(); self.w.sorties, self.w.defaut = [ECRAN], "{ecran}"; self.w.liaisons[0].mort = 5; e = self.tour()
        self.assertEqual((e["marche"], e["probleme"], e["sortie"], [a[0] for a in self.avis]), (False, "sans_sortie", "Casque", ["Casque débranché"]))
        self.assertEqual([l.sortie for l in self.w.liaisons], ["{casque}"])  # jamais l'écran
        self.w.sorties = [ECRAN, CASQUE]
        self.assertTrue(self.tour()["marche"])

    def test_reste_sur_le_casque_quand_windows_passe_a_l_ecran(self):
        self.jouer(); self.w.defaut = "{ecran}"; e = self.tour(3)
        self.assertEqual((len(self.w.liaisons), e["sortie"], self.avis), (1, "Casque", []))
        self.s = self.nouveau(); self.tour()
        self.assertEqual(self.w.liaisons[-1].sortie, "{casque}")

    def test_l_ecran_n_est_pas_choisi_d_office(self):
        self.w.defaut = "{ecran}"; self.jouer()
        self.assertEqual(self.w.liaisons[0].sortie, "{casque}")

    def test_autre_sortie_choisie(self):
        self.jouer(); self.s.choisir_sortie("{ecran}"); self.tour()
        self.assertEqual((self.w.liaisons[-1].sortie, self.avis), ("{ecran}", [("Surround : la sortie a changé", "Le son du jeu passe par Écran")]))
        with self.assertRaises(ValueError):
            self.s.choisir_sortie("{cable}")

    def test_casque_reinstalle_sous_un_autre_identifiant(self):
        nom = lambda i, n: Sortie(i, f"Casque ({n}Razer)", 0, 1)
        self.w.sorties, self.w.defaut = [nom("{a}", "")], "{a}"; self.jouer()
        self.w.sorties = [ECRAN, nom("{b}", "2- ")]; self.tour()
        self.assertEqual(self.w.liaisons[-1].sortie, "{b}")

    def test_cable_absent_ou_mal_regle(self):
        self.jouer()
        for cable, p in ((None, "cable_absent"), (CABLE._replace(canaux=2), "cable_stereo")):
            self.w.cable = cable; e = self.tour()
            self.assertEqual((e["marche"], e["probleme"]), (False, p))
            self.w.cable = CABLE; self.assertTrue(self.tour()["marche"])
        self.assertEqual(len(self.avis), 2)

    def test_cable_stereo_regle_tout_seul(self):
        self.jouer(); self.w.cable = CABLE._replace(canaux=2)
        self.vb.regler_71 = lambda: setattr(self.w, "cable", CABLE) or True
        self.tour(2)
        self.assertEqual((self.s.etat()["probleme"], self.s.etat()["marche"], self.avis), ("", True, []))

    def test_suivi_du_cable_tant_qu_il_reste_a_faire(self):
        suivis, relus = [], []
        self.vb.suivre, self.vb.attend, self.w.relire = lambda: suivis.append(1), True, lambda: relus.append(1)
        self.s._relire_cable(); self.vb.attend = False; self.s._relire_cable()
        self.assertEqual((len(suivis), len(relus)), (1, 1))
        self.s.vu("remis"); self.assertEqual(self.vb.vus, ("remis",))

    def lancer_connu(self, pid=9, exe="eldenring.exe"):
        self.w.jeux = {exe: pid}; self.t += 5
        return self.tour()["proposition"]

    def test_jeu_7_1_connu_propose_puis_accepte(self):
        self.assertEqual(self.lancer_connu(), {"exe": "eldenring.exe", "nom": "Elden Ring"})
        self.lancer_connu(); self.assertEqual(self.avis, [("Elden Ring peut envoyer du 7.1", "Clique pour choisir le surround dans Onde")])  # une fois par lancement
        self.assertEqual((self.w.routes, self.w.traces), ({}, {}))  # rien ne change avant la réponse
        self.s.repondre("oui"); e = self.s.etat()
        self.assertEqual((e["actif"], [j["exe"] for j in e["jeux"]], e["proposition"]), (True, ["eldenring.exe"], None))
        self.assertIsNone(self.lancer_connu(10))

    def test_proposition_refusee(self):
        self.lancer_connu(); self.s.repondre("non"); self.assertIsNone(self.lancer_connu()); self.assertTrue(self.lancer_connu(10))  # prochain lancement
        self.s.repondre("jamais"); self.assertIsNone(self.lancer_connu(11)); self.s = self.nouveau(); self.assertIsNone(self.lancer_connu(12))
        self.s.regler_proposer(False); self.assertIsNone(self.lancer_connu(13, "witcher3.exe")); self.s.regler_proposer(True); self.assertTrue(self.lancer_connu(14))
        self.assertFalse(self.s.etat()["actif"])

    def test_jamais_propose(self):
        self.assertIsNone(self.lancer_connu(exe="wow.exe"))  # stéréo ou inconnu
        self.w.cable = None; self.assertIsNone(self.lancer_connu()); self.assertFalse(self.s._guette()); self.w.cable = CABLE  # sans VB-CABLE
        self.s.ajouter("eldenring.exe", "x"); self.assertIsNone(self.lancer_connu(10)); self.s.retirer("eldenring.exe"); self.assertIsNone(self.lancer_connu(11))  # retiré exprès

    def test_retient_ce_que_le_jeu_envoie(self):
        self.jouer(); self.assertEqual(self.s.etat()["jeux"][0]["constat"], "7.1")
        self.w.liaisons[0].lu["recu"] = 1; self.t += 999; self.tour(2); self.assertEqual(self.s.etat()["jeux"][0]["constat"], "7.1")

    def test_stereo_retenue_seulement_si_elle_dure(self):
        self.s.ajouter("eldenring.exe", ""); self.s.activer(True); self.w.jeux = {"eldenring.exe": 9}; self.tour()  # la trace d'abord : 7.1 dès le premier son
        self.w.ouvrir_son(9); lancer = self.w.lancer
        def stereo(*a): l = lancer(*a); l.lu["recu"] = 1; return l
        self.w.lancer = stereo; self.tour(2); constat = lambda: self.s.etat()["jeux"][0]["constat"]
        self.assertEqual(constat(), ""); self.t += 300; self.tour(); self.assertEqual(constat(), "stereo")
        self.s = self.nouveau(); self.s.retirer("eldenring.exe"); self.s._refus.clear(); self.assertIsNone(self.lancer_connu(20))  # plus jamais proposé
        self.assertEqual(json.loads(self.f.read_text("utf-8"))["constats"], {"eldenring.exe": "stereo"})

    def test_liste_des_jeux_7_1(self):
        from onde import jeux71
        for nom, programmes, source in jeux71._LISTE:
            self.assertTrue(source.startswith("https://") or "7.1 reçu" in source, nom)
            for exe in programmes: self.assertEqual((exe, exe.endswith(".exe")), (exe.lower(), True))
        self.assertEqual(len(jeux71.JEUX), sum(len(p) for _, p, _ in jeux71._LISTE)); self.assertNotIn("wow.exe", jeux71.JEUX)

    def test_cable_en_sortie_principale(self):
        self.jouer(); self.w.defaut = "{cable}"; e = self.tour()
        self.assertEqual((e["marche"], e["cable_principal"]), (True, True))

    def test_sortie_de_veille_du_pc(self):
        self.jouer(); self.w.sorties, self.w.cable, self.w.liaisons[0].mort = [], None, 5; self.tour(4)
        self.w.sorties, self.w.cable = [ECRAN, CASQUE], CABLE; e = self.tour(2)
        self.assertEqual((e["marche"], self.w.liaisons[-1].sortie, len(self.w.liaisons)), (True, "{casque}", 2))

    def test_windows_refuse(self):
        self.w.refus = True
        self.assertEqual(self.jouer()["probleme"], "manuel")
        self.w.routes[7] = "{cable}"  # fait à la main
        e = self.tour()
        self.assertEqual((e["probleme"], e["marche"]), ("", True))

    def test_comparer(self):
        self.jouer(); self.s.comparer(False)
        self.assertEqual((self.w.liaisons[0].effets, self.s.etat()["effet"]), ([True, False], False))

    def test_quitter(self):
        self.jouer(); self.s.demarrer()
        self.assertEqual((self.s.arreter(), self.w.routes[7], self.w.liaisons[0].fini, self.fiche(), self.w.inscrit), ([], "", True, "", False))
        self.assertTrue(json.loads(self.f.read_text("utf-8"))["actif"])

    def test_quitter_jeu_ferme_laisse_la_veille(self):
        self.jouer(); self.w.jeux = {}; self.s.demarrer()
        self.assertEqual((self.s.arreter(), self.w.inscrit, self.w.traces), (["Mon jeu"], True, {"nt7": ""}))
        self.assertIn("jeu.exe", self.fiche())

    def test_quitter_avec_un_jeu_qui_ne_suit_pas(self):
        self.jouer(); self.w.tetus = {7}; self.s.demarrer()
        self.assertEqual((self.s.arreter(), self.w.liaisons[-1].fini), (["Mon jeu"], "laissée"))
        self.assertIn("\t7\tnt7", self.fiche())

    def test_windows_s_arrete(self):
        self.jouer(); self.w.pause = lambda s: self.fail("attente"); self.w.tetus = {7}; self.s.demarrer(); self.s.arreter(vite=True)
        self.assertEqual(self.w.traces, {"nt7": ""})

    def test_fichier_abime(self):
        for t in ("{", "[]", '{"actif": 1, "jeux": 3, "routes": []}', '{"jeux": [1, {"exe": 2}], "routes": {"a.exe": 4}}'):
            self.f.write_text(t, "utf-8"); e = self.nouveau().etat()
            self.assertEqual((e["actif"], e["jeux"], e["a_rendre"]), (False, [], []))

    def test_installer_le_cable_depuis_la_page(self):
        import time
        self.s.installer_cable(); fin = time.monotonic() + 5
        while self.s.etat()["vb"]["occupe"] and time.monotonic() < fin:
            time.sleep(.01)
        self.assertEqual(self.s.etat()["vb"], {"installe": True, "occupe": False, "resultat": "fait", "a_redemarrer": True, "remis": "", "attendus": [], "changes": [], "moitie": False, "canaux": "", "reprise": False, "lu": True})
        self.vb.changes = [1]; self.s.regler_defauts(True)
        self.assertEqual(self.s.etat()["vb"]["changes"], [])

    def test_programmes_refuses(self):
        for exe in ("onde.exe", "onde-surround.exe", "jeu.txt"):
            with self.assertRaises(ValueError):
                self.s.ajouter(exe, "")

    def test_elargissement_coupe_puis_rendu(self):
        from onde.api import Api
        from tests.test_api import ETAT
        api = Api(self.f.with_name("r.json"), surround=self.s, trouver_apo=lambda: Path("absent"))
        vus, r = [], {**ETAT, "fx": [[False, 0], [False, 0], [True, 50]]}
        import onde.api as m
        vrai = m.preampli
        self.addCleanup(setattr, m, "preampli", vrai)
        m.preampli = lambda b, e=Effets(), *a: (vus.append(e.largeur), vrai(b, e, *a))[1]
        api.appliquer(r); avant = vus[-1]; self.jouer(); api.appliquer(r); pendant = vus[-1]; self.s.activer(False); self.tour(); api.appliquer(r)
        self.assertTrue(avant > 0 and pendant == 0 and vus[-1] == avant, (avant, pendant, vus[-1]))


@unittest.skipUnless(NAVIGATEUR, "ni Chrome ni Edge")
@unittest.skipUnless(surround.PROGRAMME, "liaison non fabriquée")
class SessionTest(unittest.TestCase):
    """Le vrai programme et le vrai registre, avec un jeu et un câble inventés : clé créée puis retirée ici."""

    def test_ouverture_de_session_apres_un_redemarrage(self):
        import subprocess
        import tempfile
        import uuid
        import winreg
        from onde import aiguillage as a
        for avant in ("", "{0.0.0.00000000}.{casque-d-essai}"):
            nt, cable = f"\\Device\\Essai\\{uuid.uuid4()}.exe", "{0.0.0.00000000}.{cable-d-essai}"
            self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, a.nom_cle(nt))
            a.poser_trace(nt, cable)
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / "jeux.txt"
                f.write_text(f"demarrage\t1e12\ncable\t{cable}\njeu\tx.exe\tX\t{avant}\t0\t{nt}\n", "utf-8")
                subprocess.run([str(surround.PROGRAMME), "--session", str(f)], timeout=20, check=True)
                self.assertFalse(f.exists())
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, a.nom_cle(nt)) as c:
                self.assertEqual(a._identifiant(a._valeur(c, "000_000")), avant)


class PageTest(unittest.TestCase):
    AVANT = """let SX={possible:true,actif:false,effet:true,marche:false,cable:true,sortie:'Casque',jeux:[],jeu:null,recu:null,retard:null,probleme:'',a_rendre:[]};
    F.casques=()=>({modeles:[]});F.chercher_casque=()=>({trouves:[],resultats:[],modeles:[],casques:[],liste:[]});F.surround=(o,a,b)=>{if(o=='activer')Object.assign(SX,{actif:a});if(o=='comparer')SX.effet=a;if(o=='ajouter')SX.jeux.push({exe:a,nom:b,ouvert:false});if(o=='retirer')SX.jeux=SX.jeux.filter(j=>j.exe!=a);return structuredClone(SX)};F.applis_ouvertes=()=>({applis:[{exe:'jeu.exe',nom:'Mon <jeu>'}]});"""

    def test_page(self):
        r = jouer("""await page('casque');const o=[texte('suo')];$$('suj').click();await pause(50);document.querySelector('#la button').click();await pause(50);o.push(texte('sul'));
        $$('sua').click();await pause(50);o.push(texte('suo'));
        const avant=appels.filter(a=>a[0]=='appliquer').length;Object.assign(SX,{marche:true,recu:'7.1',jeu:'Mon <jeu>',retard:50});recevoirSurround(SX);await pause(200);o.push(texte('sur'),texte('suo'),$$('suv').hidden,appels.filter(a=>a[0]=='appliquer').length>avant);
        recevoirMacro({ctrl:false,alt:false,maj:false,vk:120});await pause(150);o.push(dernier('surround'),texte('mcd'));
        Object.assign(SX,{recu:'stereo'});recevoirSurround(SX);o.push(texte('sur').slice(0,18),$$('suv').hidden);Object.assign(SX,{recu:'aucun'});recevoirSurround(SX);o.push(texte('sur'));
        Object.assign(SX,{marche:false,probleme:'cable_absent'});recevoirSurround(SX);o.push(texte('sux'),$$('sue').children.length,$$('suc').hidden,$$('sud').hidden);
        $$('sub').click();await pause(50);o.push(dernier('surround'));Object.assign(SX,{vb:{installe:true,changes:[{titre:'Sortie',avant:'Casque <x>',maintenant:'CABLE'}]}});recevoirSurround(SX);o.push(texte('sux').slice(0,20),$$('suc').hidden,texte('sudt'));
        document.querySelector('[data-sud="1"]').click();await pause(50);o.push(dernier('surround'));Object.assign(SX,{probleme:'cable_stereo'});recevoirSurround(SX);o.push($$('sus').hidden);
        Object.assign(SX,{probleme:'',marche:true,recu:'stereo',relancer:true,sorties:[{id:'a',nom:'Casque',choisie:true},{id:'b',nom:'Écran',choisie:false}]});recevoirSurround(SX);o.push(texte('sur'));
        $$('sup').value='b';$$('sup').onchange({target:$$('sup')});await pause(50);o.push(dernier('surround'));
        Object.assign(SX,{actif:false,marche:false,reste:['Mon <jeu>']});recevoirSurround(SX);o.push(texte('sux'));return o""", avant=self.AVANT, reglages={"macros": {"on": True, "l": [{"t": {"ctrl": False, "alt": False, "maj": False, "vk": 120}, "n": "F9", "a": ["sur", ""]}]}})
        self.assertEqual(r[0], "Éteint. Rien ne change dans ton son.")
        self.assertIn("Mon <jeu>", r[1])
        self.assertEqual(r[2], "Lance un jeu de la liste.")
        self.assertTrue(r[3].startswith("7.1 reçu."))
        self.assertIn("environ 50 ms", r[4])
        self.assertEqual(r[5:8], [False, True, ["comparer", False]])
        self.assertIn("Surround coupé", r[8])
        self.assertEqual(r[9:11], ["Stéréo seulement. ", True])
        self.assertIn("Aucun son", r[11])
        self.assertEqual(r[12:], ["VB-CABLE n'est pas installé.", 3, False, True, ["cable"], "VB-CABLE est install", True,
                                 "Depuis l'installation de VB-CABLE, Windows a changé : Sortie, « CABLE » au lieu de « Casque <x> ».", ["defauts", True], False,
                                 "Stéréo seulement. Relance le jeu pour avoir le 7.1.", ["sortie", "b"],
                                 "Mon <jeu> n'a pas suivi le changement de sortie. Onde garde la liaison, sans effet, jusqu'à ce que tu le fermes."])

    def test_sortie_changee_dite_sur_toutes_les_pages(self):
        r = jouer("""await page('accueil');Object.assign(SX,{vb:{installe:true,changes:[{titre:'Sortie',avant:'A',maintenant:'B'}]}});recevoirSurround(SX);const o=[document.body.innerText.includes('Windows a changé ta sortie')];
        SX.vb.changes=[];Object.assign(SX,{actif:true,cable_principal:true});recevoirSurround(SX);o.push(document.body.innerText.includes('est le câble du surround'));SX.cable_principal=false;recevoirSurround(SX);o.push(document.body.innerText.includes('câble du surround'));return o""", avant=self.AVANT)
        self.assertEqual(r, [True, True, False])

    VB = "Object.assign(SX,{vb:{installe:true,occupe:false,resultat:'',a_redemarrer:false,remis:'Ta sortie et ton micro ont été remis',attendus:[],changes:[],canaux:'ok',reprise:false}});F.surround=(o,a)=>{if(o=='vu')SX.vb.remis='';return structuredClone(SX)};"
    REPRISE = "SX.vb.reprise=true;let AE={etape:'fin',resultat:'ok',attente:false,branche:true,branche_micro:true,reprise:true,changements:[]};F.assistant_etat=()=>AE;F.assistant_faire=()=>(AE={...AE,reprise:false});"

    def test_remis_dit_doucement_puis_lu(self):
        r = jouer("""await page('volumes');const b=$$('bar'),o=[texte('src'),b.hidden,b.classList.contains('doux'),$$('hvu').hidden];$$('hvu').click();await pause(50);o.push(dernier('surround'),b.hidden);
        return o""", avant=self.AVANT + self.VB)
        self.assertEqual(r, ["Ta sortie et ton micro ont été remis.", False, True, False, ["vu", "remis"], True])

    def test_page_apres_le_redemarrage(self):
        lire = "const o=[texte('ah'),$$('as').innerText.replaceAll('\u00a0',' '),$$('as').querySelectorAll('.alerte').length];"
        r = jouer(lire + "document.querySelector('[data-as=reprise]').click();await pause(100);o.push(document.querySelector('#pg [aria-current]')?.dataset.page,!!$$('su').offsetHeight);return o", avant=self.AVANT + self.VB + self.REPRISE)
        self.assertEqual((r[0], r[2], r[3], r[4]), ("Le surround est prêt", 0, "casque", True))
        for t in ("Ta sortie et ton micro ont été remis.", "réglé en 7.1"): self.assertIn(t, r[1])
        r = jouer(lire + "return o", avant=self.AVANT + self.VB + self.REPRISE + "SX.vb.remis='';SX.vb.attendus=['Casque <x>'];")
        self.assertIn("En attente de Casque <x>.", r[1]); self.assertEqual(r[2], 0)
        r = jouer(lire + "return o", avant=self.AVANT + self.VB + self.REPRISE + "SX.cable=false;SX.vb.canaux='echec';")
        self.assertEqual((r[0], r[2]), ("VB-CABLE est installé", 1)); self.assertIn("Configurer", r[1])

    def test_reprise_avec_l_assistant_pas_fini(self):
        r = jouer("const o=[texte('ah')];document.querySelector('[data-as=reprise]').click();await pause(100);return [...o,texte('ah'),texte('pas')]", avant=self.AVANT + self.VB + self.REPRISE + "Object.assign(AE,{etape:'apo',attente:true,pas:[1,4],apo:false,infos:{version:'1',mo:1,site:'x'}});")
        self.assertEqual(r[0], "Le surround est prêt"); self.assertNotEqual(r[1], r[0]); self.assertEqual(r[2], "Étape 1 sur 4")

    def test_jamais_equalizer_apo_sur_le_cable(self):
        r = jouer("await page('parametres');return document.body.innerText.replaceAll('\u00a0',' ')", avant=self.AVANT + """Object.assign(sortie,{cable:true,apo:false,nom:'CABLE Input (VB-Audio Virtual Cable)',communication:{meme:false,cable:true,nom:'CABLE Input (VB-Audio Virtual Cable)',apo:false}});
        Object.assign(micro,{cable:true,apo:false,nom:'CABLE Output (VB-Audio Virtual Cable)',appels:{cable:true,apo:false,nom:'CABLE Output (VB-Audio Virtual Cable)'}});""")
        self.assertIn("La sortie de Windows est CABLE Input, le câble virtuel du surround", r); self.assertIn("Le micro de Windows est CABLE Output", r)
        for t in ("DeviceSelector", "Equalizer APO n'est pas activé", "n'y agit pas"): self.assertNotIn(t, r)

    def test_chaque_etape_commence_en_haut(self):
        r = jouer("""const v=$$('vues'),haut=()=>v.scrollTop+document.documentElement.scrollTop+document.body.scrollTop,o=[];AE={...AE,reprise:false,attente:true};
        for(const [e,p] of [['discord',[4,4]],['guide',[4,4]]]){AE={...AE,etape:e,pas:p};window.recevoirAssistant(AE);await pause(60);o.push(haut(),$$('ah')?$$('ah').getBoundingClientRect().top>=0:true);v.scrollTop=9999}
        for(let i=0;i<3;i++){v.scrollTop=9999;document.querySelector('#as [data-dc=suiv2]').click();await pause(60);o.push(haut())}return o""",
                  avant=self.AVANT + self.VB + self.REPRISE, taille=(700, 420))
        self.assertGreater(len(r), 4); self.assertEqual({x for x in r if x is not True}, {0})

    def test_chercher_mes_jeux(self):
        r = jouer("""await page('casque');$$('suh').click();await pause(50);const o=[$$('dl').open];$$('hl').click();await pause(1200);o.push(texte('hje').slice(0,22),document.querySelectorAll('[data-hx]').length,$$('hk').hidden,texte('hj').includes('<b>'));
        document.querySelector('[data-hx="1"]').click();$$('hk').click();await pause(100);o.push(appels.filter(a=>a[0]=='scanner'&&a[1]=='ajouter')[0][2],$$('dl').open);
        $$('suh').click();await pause(50);n=0;boucle=true;$$('hl').click();await pause(700);o.push($$('ha').hidden,$$('hl').disabled);$$('dn').click();await pause(700);o.push(dernier('scanner')[0]);const nb=appels.length;await pause(900);o.push(appels.length-nb<3);return o""",
                  avant=self.AVANT + self.VB + """SX.jeux=[{exe:'c.exe',nom:'C',constat:''}];let n=0,boucle=false;F.surround=()=>structuredClone(SX);
        F.scanner=(o)=>{if(o=='arreter')boucle=false;const c=boucle||n++<2;return{en_cours:c&&o!='arreter',vus:n*1000,refuses:0,fin:c?'':'fini',jeux:['a','b','c'].map(x=>({exe:x+'.exe',nom:'<b>'+x,dossier:'D:/'+x}))}};""")
        self.assertEqual(r, [True, "3 jeux trouvés. Les au", 2, False, True, ["a.exe"], False, False, True, "arreter", True])

    def test_proposition_dans_la_bande(self):
        r = jouer("""await page('accueil');SX.proposition={exe:'eldenring.exe',nom:'Elden <Ring>'};recevoirSurround(SX);const o=[texte('src'),$$('hsp').hidden,$$('hvu').hidden,$$('bar').classList.contains('doux')];
        document.querySelector('[data-sp=oui]').click();await pause(100);o.push(dernier('surround'),$$('bar').hidden,!!$$('su').offsetHeight);$$('sug').click();await pause(50);o.push(dernier('surround'));return o""",
                  avant=self.AVANT + self.VB + "SX.vb.remis='';F.surround=(o,a)=>{if(o=='repondre')SX.proposition=null;return structuredClone(SX)};")
        self.assertTrue(r[0].startswith("Elden <Ring> peut envoyer du 7.1.")); self.assertEqual(r[1:], [False, True, True, ["repondre", "oui"], True, True, ["proposer", False]])

    def test_choix_de_la_sortie_dans_l_assistant(self):
        r = jouer("const s=$$('aso'),o=[s.value,s.innerText.replaceAll('\u00a0',' ')];document.querySelector('[data-as=activer]').click();await pause(50);return [...o,dernier('assistant_faire')]", avant=self.AVANT + self.VB + self.REPRISE + """
        Object.assign(AE,{reprise:false,etape:'activer',attente:true,pas:[1,3],cables:[],demandes:[],appareils:{Render:{nom:'Écran',carte:'NVIDIA'},Capture:{nom:'Micro',carte:'Razer'}},
        sorties:[{guid:'{e}',nom:'Écran',carte:'NVIDIA',ecran:true,defaut:true},{guid:'{r}',nom:'casque',carte:'Razer',proposee:true}]});""")
        self.assertEqual((r[0], r[2]), ("{r}", ["activer", {"micro": False, "sortie": "{r}", "choix_micro": None}])); self.assertIn("Écran (NVIDIA), écran", r[1])

    def test_elargissement_rendu_si_le_surround_tournait_au_lancement(self):
        self.assertTrue(jouer("const n=()=>appels.filter(a=>a[0]=='appliquer').length,a=n();Object.assign(SX,{marche:false});recevoirSurround(SX);await pause(200);return n()>a",
                              avant=self.AVANT + "Object.assign(SX,{marche:true,actif:true,recu:'7.1'});"))

    def test_sans_la_liaison_rien_n_est_montre(self):
        self.assertEqual(jouer("await page('casque');const h=$$('su').hidden;await page('macros');return [h,$$('mcl').innerHTML.includes('surround')]", avant="F.casques=()=>({modeles:[]});F.chercher_casque=()=>({trouves:[],resultats:[],modeles:[],casques:[],liste:[]});"), [True, False])


if __name__ == "__main__":
    unittest.main()
