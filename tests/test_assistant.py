import json
import re
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import comtypes
from comtypes import persist, shelllink

from onde import __version__, activation, assistant, fenetre, programme_apo, reglages, son
from onde import installation_apo as apo
from onde.assistant import Assistant, Systeme

G1, G2 = "{11111111-1111-1111-1111-111111111111}", "{22222222-2222-2222-2222-222222222222}"


class FauxEssai:
    """La musique, sans son ni fichier."""
    def __init__(self, noter):
        self.noter, self.d, self.publier = noter, {"joue": False, "avec": False, "volume": 50, "erreur": "", "bandes": [
            {"t": b.type, "f": b.f, "g": b.g, "q": b.q} for b in son.EFFET]}, None

    def etat(self):
        return dict(self.d)

    def jouer(self, comparer):
        self.noter("jouer", comparer)
        self.d |= {"joue": True, "avec": False}

    def choisir(self, avec):
        self.d |= {"joue": True, "avec": avec}

    def regler(self, volume):
        self.d["volume"] = volume

    def arreter(self):
        if self.d["joue"]:
            self.noter("silence")
        self.d["joue"] = False


class FauxPC:
    """Windows et Equalizer APO en mémoire. sourd : le son ne sort pas tant que le mode n'est pas SFX/MFX."""
    def __init__(self, installe=False, casque=False, micro=False, sourd=False, config=(), redemarrer=False, usine=False):
        self.usine = usine
        self.installe, self.sourd, self.config, self.veut_redemarrer = installe, sourd, list(config), redemarrer
        self.a = {"Render": {"famille": "Render", "guid": G1, "nom": "casque", "carte": "Razer", "apo": casque, "effets": "SFX/EFX"},
                  "Capture": {"famille": "Capture", "guid": G2, "nom": "Microphone", "carte": "Razer", "apo": micro, "effets": "SFX"}}
        self.selecteur, self.imprevus, self.reste = False, [], False
        self.journal, self.inclus, self.demarre, self.panne = [], False, 1000, None
        self.micro_inclus, self.essai = False, FauxEssai(self.noter)

    def noter(self, *x):
        self.journal.append(x)
        if self.panne:
            e, self.panne = self.panne, None
            raise e
    apo_present = lambda self: self.installe
    appareils = lambda self: {k: v and dict(v) for k, v in self.a.items()}
    sortie = lambda self: self.a["Render"] and dict(self.a["Render"], vol=50, muet=False)
    lignes = lambda self: list(self.config)
    branche = lambda self, micro=False: self.micro_inclus if micro else self.inclus
    config_d_usine = lambda self: self.usine
    demarre_a = lambda self: self.demarre
    a_effacer = lambda self: self.reste
    modes = lambda self: {a["guid"]: {"famille": k, "nom": a["nom"], "carte": a["carte"], "mode": a["effets"]} for k, a in self.a.items() if a and a["apo"]}
    selecteur_ouvert = lambda self: self.selecteur
    cables, actives = (), None
    sorties = lambda self: [dict(x) for x in self.actives] if self.actives is not None else [{**self.a["Render"], "ecran": False}] if self.a["Render"] else []
    cables_actifs = lambda self: [dict(x) for x in self.cables]
    micros = lambda self: [dict(self.a["Capture"])] if self.a["Capture"] else []
    egares = lambda self: set()

    def choisir_sortie(self, guid):
        self.noter("choisir_sortie", guid)
        self.a["Render"] = {k: v for k, v in next(s for s in self.actives if s["guid"] == guid).items() if k != "ecran"}

    def telecharger(self, avancer):
        avancer(0.5)
        self.noter("telecharger")

    def choisir(self):
        self.noter("choisir")
        return "x"

    def sauver(self, appareils):
        self.noter("sauver", len(appareils))

    def activer(self, demandes, installer):
        self.noter("activer", [(d["nom"], d["actif"], d["mode"]) for d in demandes], installer)
        self.installe |= installer
        for d in demandes:
            self.a[d["famille"]]["apo"] = d["actif"]
        return self.veut_redemarrer, self.imprevus

    def brancher(self, pause, micro):
        self.noter("brancher", pause)
        self.inclus, self.micro_inclus = True, self.micro_inclus or micro
    ouvrir_selecteur = lambda self: self.noter("selecteur")
    reprendre_apres_redemarrage = lambda self: self.noter("reprendre")
    redemarrer = lambda self: self.noter("redemarrer")


class Parcours(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.f = Path(t.name) / "assistant.json"

    def ouvrir(self, pc):
        self.pc, self.a = pc, Assistant(self.f, pc)
        return self.a

    def suivre(self, *actions):
        """Joue ces réponses et rend les étapes traversées."""
        etapes = []
        for x in actions:
            self.a.faire(*(x if isinstance(x, tuple) else (x,)))
            fin = time.monotonic() + 5
            while self.a.etat()["occupe"]:
                self.assertLess(time.monotonic(), fin)
                time.sleep(0.005)
            etapes.append(self.a.etat()["etape"])
        return etapes

    def gestes(self):
        return [j[0] for j in self.pc.journal]

    def test_pc_neuf(self):
        self.ouvrir(FauxPC(config=["Preamp: -6 dB"]))
        self.assertEqual(self.suivre("commencer", "telecharger", ("activer", True), "pause", "oui", "oui", "plus_tard"),
                         ["apo", "activer", "config", "ecoute", "difference", "discord", "fin"])
        self.assertEqual(self.pc.journal, [("telecharger",), ("sauver", 2), ("activer", [("casque", True, None), ("Microphone", True, None)], True),
                                           ("brancher", True)])
        self.assertTrue(self.a.etat()["branche_micro"])  # activé dans l'assistant : branché sans autre question
        self.assertEqual((self.a.etat()["resultat"], json.loads(self.f.read_text("utf-8"))["par_onde"]), ("ok", True))

    def test_quand_ouvrir_l_assistant(self):
        def lancer(pc, premiere=False):
            a = self.ouvrir(pc)
            a.accueillir(premiere)
            return a
        pc = FauxPC()
        self.assertTrue(lancer(pc, True).ouvert_au_lancement())  # à neuf, même si l'installeur a été fermé autrement
        self.assertTrue(lancer(pc, True).ouvert_au_lancement())  # sans réponse, la question revient
        a = lancer(pc, True)
        a.faire("plus_tard")
        self.assertFalse(a.etat()["montrer"])
        self.assertFalse(lancer(pc).ouvert_au_lancement())  # « Plus tard » est une réponse
        f = self.f
        reglages.ecrire(f, {"etape": "fin", "resultat": "ok", "version": "0.1", "par_onde": True})
        self.assertTrue(lancer(pc).ouvert_au_lancement())  # mise à jour, mais Equalizer APO a disparu
        self.assertTrue(lancer(pc).ouvert_au_lancement())
        pc.installe = pc.inclus = pc.a["Render"]["apo"] = True
        self.assertFalse(lancer(pc).ouvert_au_lancement())  # tout est réglé
        self.assertEqual(reglages.lire(f), {"etape": "fin", "resultat": "ok", "version": __version__, "par_onde": True})
        for resultat in ("non_branche", "sans_apo", "desactive"):  # un choix fait n'est pas redemandé
            pc.inclus = False
            reglages.ecrire(f, {"etape": "fin", "resultat": resultat, "version": "0.1"})
            self.assertFalse(lancer(pc).ouvert_au_lancement(), resultat)
        reglages.ecrire(f, {"etape": "activer", "version": "0.1"})
        self.assertTrue(lancer(pc).ouvert_au_lancement())  # commencé et pas fini

    def test_config_d_usine_en_pause_sans_question(self):
        self.ouvrir(FauxPC(config=["Preamp: -6 dB"], usine=True))
        self.assertEqual(self.suivre("commencer", "telecharger", ("activer", False)), ["apo", "activer", "ecoute"])
        self.assertEqual(self.pc.journal[-1], ("brancher", True))
        self.assertEqual(self.suivre("oui", "oui"), ["difference", "fin"])
        e = self.a.etat()
        self.assertEqual((e["resultat"], e["branche"], e["branche_micro"], e["pause_auto"]), ("ok", True, False, True))

    def test_config_personnelle_ou_apo_deja_la_question(self):
        self.ouvrir(FauxPC(config=["Preamp: -3 dB"]))  # installé par Onde, mais fichier modifié
        self.assertEqual(self.suivre("commencer", "telecharger", ("activer", False))[-1], "config")
        self.f.unlink()
        self.ouvrir(FauxPC(installe=True, casque=True, config=["Preamp: -6 dB"], usine=True))  # pas installé par Onde
        self.assertEqual(self.suivre("commencer", ("activer", False))[-1], "config")
        self.assertEqual(self.pc.journal, [])

    def test_question_restee_de_la_0_31(self):
        """État laissé sur le PC de l'essai : « Des réglages sont déjà là », jamais répondu."""
        self.f.write_text(json.dumps({"etape": "config", "installer": True, "par_onde": True, "redemarrage": False,
                                      "demandes": [{"famille": "Render"}]}), "utf-8")
        a = self.ouvrir(FauxPC(installe=True, casque=True, usine=True))
        e = a.etat()
        self.assertEqual((e["etape"], e["attente"], e["pas"], self.pc.journal), ("ecoute", True, [3, 4], [("brancher", True)]))

    def test_pause_impossible_la_question_reste(self):
        self.ouvrir(FauxPC(usine=True))
        self.suivre("commencer", "telecharger")
        self.pc.brancher = unittest.mock.Mock(side_effect=apo.ApoIntrouvable("disparu"))
        self.assertEqual((self.suivre(("activer", False)), self.a.etat()["message"]), (["config"], "disparu"))
        self.assertEqual(Assistant(self.f, self.pc).etat()["etape"], "config")

    def test_numero_d_etape(self):
        def pas(*actions):
            self.suivre(*actions)
            return self.a.etat()["pas"]
        self.ouvrir(FauxPC(usine=True))
        self.assertEqual([pas(), pas("commencer"), pas("telecharger"), pas(("activer", False)), pas("oui"), pas("oui")],
                         [None, [1, 4], [2, 4], [3, 4], [4, 4], None])
        self.assertEqual(pas("tester"), None)  # un test n'est pas une installation
        self.f.unlink()
        self.ouvrir(FauxPC(installe=True))
        self.assertEqual([pas("commencer"), pas(("activer", False)), pas("garder"), pas("oui")], [[1, 3], [1, 3], [2, 3], [3, 3]])

    def test_total_annonce_jamais_change(self):
        """Micro choisi en route, Discord, redémarrage : toujours « sur 4 », ou « sur 3 » avec Equalizer APO déjà là."""
        for pc, debut, total in ((FauxPC(), ["commencer", "telecharger"], 4), (FauxPC(installe=True), ["commencer"], 3), (FauxPC(installe=True, casque=True, micro=True), ["commencer"], 3)):
            self.f.unlink(missing_ok=True); self.ouvrir(pc); lus = []
            for x in (*debut, ("activer", True), "garder", "oui", "oui"):
                if self.a.etat()["etape"] != "config" and x == "garder": continue
                self.suivre(x); lus.append(self.a.etat()["pas"])
                self.a = Assistant(self.f, pc)  # fermé puis rouvert à chaque étape
            self.assertEqual(self.a.etat()["etape"], "discord")
            self.assertEqual({p[1] for p in lus}, {total}, lus)
            self.assertEqual([p[0] for p in lus], sorted(p[0] for p in lus)); self.assertEqual(lus[-1], [total, total])

    def ecran_par_defaut(self, **o):
        """Vu en vrai : Windows revenu sur l'écran après une désinstallation."""
        pc = FauxPC(**o); casque = pc.a["Render"]; casque["carte"] = pc.a["Capture"]["carte"] = "Razer BlackShark V2 Pro 2.4"
        ecran = {**casque, "guid": "{e}", "nom": "Écran 27", "carte": "NVIDIA", "apo": False}
        pc.actives = [{**ecran, "ecran": True}, {**casque, "ecran": False}]; pc.a["Render"] = ecran
        return pc

    def test_casque_propose_plutot_que_l_ecran(self):
        self.ouvrir(self.ecran_par_defaut(installe=True)); self.suivre("commencer")
        self.assertEqual([(s["nom"], s["defaut"], s["proposee"]) for s in self.a.etat()["sorties"]], [("Écran 27", True, False), ("casque", False, True)])
        self.suivre(("activer", {"micro": True, "sortie": G1}))
        self.assertEqual(self.pc.journal[:3], [("choisir_sortie", G1), ("sauver", 2), ("activer", [("casque", True, "SFX/MFX"), ("Microphone", True, None)], False)])

    def test_ecran_choisi_expres_et_choix_inconnu(self):
        for guid in ("{e}", "{inconnu}", None):
            self.f.unlink(missing_ok=True); self.ouvrir(self.ecran_par_defaut(installe=True)); self.suivre("commencer", ("activer", {"micro": False, "sortie": guid}))
            self.assertEqual(self.pc.journal[1], ("activer", [("Écran 27", True, None)], False))

    def test_sortie_deja_bonne_ou_cable_en_sortie(self):
        pc = self.ecran_par_defaut(installe=True); pc.a["Render"] = {**pc.actives[1]}
        self.assertEqual([s["proposee"] for s in self.ouvrir(pc)._choix(pc.appareils())[0]], [False, True])
        pc.a["Render"] = None  # le câble du surround
        self.assertEqual([s["proposee"] for s in self.a._choix(pc.appareils())[0]], [False, True])
        pc.a["Capture"], pc.a["Render"] = None, {**pc.actives[0]}  # aucun indice : l'écran reste, au choix
        self.assertEqual([s["proposee"] for s in self.a._choix(pc.appareils())[0]], [True, False])

    def test_windows_refuse_la_sortie_rien_n_est_active(self):
        pc = self.ecran_par_defaut(installe=True); self.ouvrir(pc); self.suivre("commencer")
        for refus in (lambda guid: None, unittest.mock.Mock(side_effect=OSError)):
            pc.choisir_sortie = refus; self.suivre(("activer", {"micro": True, "sortie": G1}))
            self.assertIn("Windows n'a pas changé la sortie", self.a.etat()["message"]); self.assertEqual((self.a.etat()["etape"], pc.journal), ("activer", []))

    def test_equalizer_apo_retire_du_cable(self):
        """La 0.48 prenait CABLE Output pour le micro : la mise à jour rouvre l'assistant, qui l'en retire et propose le vrai micro."""
        pc = FauxPC(installe=True, casque=True); pc.inclus = True
        pc.cables = [{"famille": "Capture", "guid": "{x}", "nom": "CABLE Output", "carte": "VB-Audio Virtual Cable", "apo": True, "effets": "SFX"}]
        reglages.ecrire(self.f, {"etape": "fin", "resultat": "ok", "version": "0.48", "par_onde": True})
        self.ouvrir(pc).accueillir(False)
        self.assertTrue(self.a.ouvert_au_lancement()); self.assertEqual(self.a.etat()["cables"][0]["nom"], "CABLE Output")
        self.suivre("commencer", ("activer", True))
        self.assertIn(("activer", [("Microphone", True, None), ("CABLE Output", False, None)], False), pc.journal)

    def test_reprise_apres_le_redemarrage_du_cable(self):
        class Cable:
            reprise, attend_redemarrage = True, False
            def vu(self, quoi): self.reprise = quoi != "reprise"
        reglages.ecrire(self.f, {"etape": "fin", "resultat": "ok", "version": __version__})
        pc = FauxPC(installe=True, casque=True); pc.inclus = True
        self.a = Assistant(self.f, pc, cable=Cable())
        self.assertEqual((self.a.ouvert_au_lancement(), self.a.etat()["reprise"], self.a.en_attente()), (True, True, False))
        e = self.a.faire("reprise")
        self.assertEqual((e["reprise"], e["etape"], self.a.ouvert_au_lancement()), (False, "fin", False))
        self.f.unlink(); self.a = Assistant(self.f, FauxPC(), cable=Cable()); self.a.accueillir(True); self.a.faire("commencer")  # l'assistant n'était pas fini
        e = self.a.faire("reprise"); self.assertEqual((e["reprise"], e["etape"], e["attente"]), (False, "apo", True))

    def test_pas_de_fin_sans_tu_entends(self):
        """Aucune action ne saute la question ; seul un test demandé à la main s'arrête."""
        self.ouvrir(FauxPC(usine=True))
        self.suivre("commencer", "telecharger", ("activer", False))
        self.assertEqual(self.suivre("arreter", "finir", "plus_tard", "sans", "egaliseur"), ["ecoute"] * 5)
        self.suivre("oui", "oui")
        self.assertEqual(self.suivre("tester", "arreter"), ["ecoute", "fin"])
        self.assertEqual((self.a.etat()["resultat"], self.a.etat()["test"]), ("ok", False))

    def test_discord_seulement_avec_le_micro(self):
        self.ouvrir(FauxPC(usine=True))
        self.suivre("commencer", "telecharger", ("activer", True), "oui")
        self.assertEqual(self.a.etat()["pas"], [4, 4])
        self.assertEqual(self.suivre("oui"), ["discord"])
        self.assertEqual((self.a.etat()["pas"], self.a.etat()["attente"]), ([4, 4], True))
        self.assertEqual(self.suivre("oui"), ["guide"])
        self.a = Assistant(self.f, self.pc)  # Onde fermé pendant le guide
        self.assertEqual(self.a.etat()["etape"], "guide")
        self.assertEqual(self.suivre("finir"), ["fin"])
        self.assertEqual((self.a.etat()["resultat"], self.a.etat()["branche_micro"]), ("ok", True))
        self.assertEqual(self.suivre("tester", "oui", "oui"), ["ecoute", "difference", "fin"])  # un simple test ne le repropose pas

    def test_fichiers_a_effacer_redemarrer_avant_d_installer(self):
        self.ouvrir(FauxPC())
        self.pc.reste = True
        self.assertEqual(self.suivre("commencer"), ["nettoyer"])
        self.assertEqual((self.a.etat()["pas"], self.a.etat()["attente"], self.pc.journal), ([1, 4], True, []))
        self.a = Assistant(self.f, self.pc)  # rouvert sans redémarrer : toujours la même demande
        self.assertEqual((self.a.etat()["etape"], self.a.etat()["message"]), ("nettoyer", None))
        self.suivre("redemarrer")
        self.assertEqual(self.gestes(), ["reprendre", "redemarrer"])
        self.pc.demarre += 500
        self.a = Assistant(self.f, self.pc)  # démarrage rapide : Windows n'a rien effacé
        self.assertEqual(self.a.etat()["etape"], "nettoyer")
        self.assertIn("Redémarrer", self.a.etat()["message"])
        self.pc.reste = False
        self.a = Assistant(self.f, self.pc)
        self.assertEqual((self.a.etat()["etape"], self.a.etat()["message"]), ("apo", None))

    def test_fichiers_a_effacer_vus_juste_avant_d_installer(self):
        self.ouvrir(FauxPC(usine=True))
        self.suivre("commencer")
        self.pc.reste = True
        self.assertEqual(self.suivre("telecharger"), ["nettoyer"])
        self.pc.reste = False
        self.a = Assistant(self.f, self.pc)
        self.assertEqual(self.suivre("telecharger"), ["activer"])
        self.pc.reste = True
        self.assertEqual(self.suivre(("activer", True)), ["nettoyer"])
        self.assertNotIn("activer", self.gestes())
        self.pc.reste = False
        self.a = Assistant(self.f, self.pc)
        self.assertEqual(self.a.etat()["etape"], "activer")  # déjà téléchargé : rien à refaire
        self.assertEqual(self.suivre(("activer", True)), ["ecoute"])

    def test_reprise_a_chaque_etape(self):
        self.ouvrir(FauxPC())
        self.suivre("commencer")
        self.assertEqual((Assistant(self.f, self.pc).etat()["etape"], Assistant(self.f, self.pc).en_attente()), ("apo", True))

    def test_jamais_enferme_sans_son(self):
        self.ouvrir(FauxPC(installe=True))
        self.assertEqual(self.suivre("tester", "non", "non", "finir"), ["ecoute", "verifier", "verifier", "fin"])
        self.assertEqual(self.a.etat()["resultat"], "sans_son")
        self.ouvrir(FauxPC(installe=True, casque=True))
        self.assertEqual(self.suivre("tester", "non", "finir", "non", "refuser", "finir"), ["ecoute", "verifier", "verifier", "mode", "desactiver", "fin"])
        self.assertEqual(self.a.etat()["resultat"], "sans_son")

    def test_micro_seulement_avec_accord(self):
        for reponse in (False, None, "oui", 1):
            with self.subTest(reponse):
                self.ouvrir(FauxPC(installe=True))
                self.a.faire("recommencer")
                self.suivre("commencer", ("activer", reponse))
                self.assertIn(("activer", [("casque", True, None)], False), self.pc.journal)

    def test_deja_installe_et_actif_rien_ne_change(self):
        self.ouvrir(FauxPC(installe=True, casque=True, micro=True, config=["Include: a_moi.txt"]))
        self.assertEqual(self.suivre("commencer", ("activer", True)), ["activer", "config"])
        self.assertEqual((self.pc.journal, self.a.etat()["lignes"]), ([], ["Include: a_moi.txt"]))
        self.assertEqual(self.suivre("rien", "oui"), ["ecoute", "fin"])
        self.assertEqual(self.a.etat()["resultat"], "non_branche")  # jamais « Tout est prêt » sans égaliseur
        self.assertEqual(self.pc.journal, [])
        self.assertNotIn("par_onde", json.loads(self.f.read_text("utf-8")))

    def test_telechargement_rate_puis_reessaye(self):
        self.ouvrir(FauxPC())
        self.suivre("commencer")
        self.pc.panne = programme_apo.Refuse("Le téléchargement a échoué.")
        self.assertEqual((self.suivre("telecharger"), self.a.etat()["message"]), (["apo"], "Le téléchargement a échoué."))
        self.assertEqual(self.suivre("choisir"), ["activer"])
        self.ouvrir(FauxPC())
        self.assertEqual(self.suivre("recommencer", "commencer", "sans"), ["accueil", "apo", "fin"])
        self.assertEqual((self.a.etat()["resultat"], self.pc.journal), ("sans_apo", []))

    def test_accord_refuse_ou_pilote_perdu(self):
        self.ouvrir(FauxPC(installe=True))
        self.suivre("commencer")
        activer = self.pc.activer
        self.pc.activer = unittest.mock.Mock(side_effect=activation.Echec("Tu as refusé."))
        self.assertEqual((self.suivre(("activer", False)), self.a.etat()["message"]), (["manuel"], "Tu as refusé."))
        self.assertEqual(self.suivre("verifier"), ["manuel"])
        self.assertIn("casque", self.a.etat()["message"])
        activer([{"famille": "Render", "nom": "casque", "actif": True, "mode": None}], False)  # l'utilisateur l'a fait à la main
        self.assertEqual(self.suivre("verifier"), ["config"])

    def test_installeur_en_echec_revient_au_telechargement(self):
        self.ouvrir(FauxPC())
        self.suivre("commencer", "telecharger")
        self.pc.activer = unittest.mock.Mock(side_effect=activation.Echec("arrêté"))
        self.assertEqual(self.suivre(("activer", False)), ["apo"])

    def test_pas_de_son_puis_sfx_mfx(self):
        self.ouvrir(FauxPC(installe=True))
        self.assertEqual(self.suivre("commencer", ("activer", False), "garder", "non", "non", "accepter", "oui"),
                         ["activer", "config", "ecoute", "verifier", "mode", "ecoute", "difference"])
        self.assertIn(("activer", [("casque", True, "SFX/MFX")], False), self.pc.journal)

    def test_toujours_pas_de_son_desactive(self):
        self.ouvrir(FauxPC(installe=True))
        self.suivre("commencer", ("activer", False), "garder", "non", "non", "accepter")
        self.assertEqual(self.suivre("non", "non", "accepter"), ["verifier", "desactiver", "fin"])
        self.assertEqual((self.pc.journal[-1], self.a.etat()["resultat"]), (("activer", [("casque", False, None)], False), "desactive"))

    def test_mode_jamais_sans_accord(self):
        self.ouvrir(FauxPC(installe=True, casque=True))
        self.assertEqual(self.suivre("tester", "non", "non", "refuser", "refuser"), ["ecoute", "verifier", "mode", "desactiver", "ecoute"])
        self.assertEqual(self.pc.journal, [])

    def test_panne_sans_rapport_avec_equalizer_apo(self):
        self.ouvrir(FauxPC(installe=True))
        self.assertEqual(self.suivre("tester", "non", "non"), ["ecoute", "verifier", "verifier"])
        self.assertIn("vient d'ailleurs", self.a.etat()["message"])

    def test_sans_reponse_la_question_revient(self):
        self.ouvrir(FauxPC(installe=True))
        self.suivre("commencer", ("activer", False), "garder")
        self.a.essai("jouer")
        gestes = list(self.pc.journal)
        for _ in range(3):  # autant d'ouvertures sans réponse
            self.a = Assistant(self.f, self.pc)
            self.assertEqual((self.a.etat()["etape"], self.a.etat()["attente"]), ("ecoute", True))
        self.assertEqual(self.pc.journal, gestes)  # ni mode changé, ni désactivation

    def test_musique_seulement_pendant_les_questions(self):
        self.ouvrir(FauxPC(installe=True))
        self.assertFalse(self.a.essai("jouer")["joue"])  # rien à l'accueil
        self.suivre("commencer", ("activer", False), "garder")
        self.assertTrue(self.a.essai("jouer")["joue"])
        self.assertFalse(self.a.essai("avec", True)["avec"])  # rien à comparer pendant « Tu entends ? »
        self.assertEqual(self.a.essai("volume", 30)["volume"], 30)
        self.assertEqual(self.suivre("oui"), ["difference"])
        self.assertFalse(self.a.etat()["essai"]["joue"])  # l'étape change : silence
        self.a.essai("jouer")
        self.assertTrue(self.a.essai("avec", True)["avec"])
        self.a.silence()  # fenêtre cachée
        self.assertFalse(self.a.etat()["essai"]["joue"])
        self.a.essai("jouer")
        self.suivre("oui")
        self.assertEqual([j for j in self.pc.journal if j[0] in ("jouer", "silence")],
                         [("jouer", False), ("silence",), ("jouer", True), ("silence",), ("jouer", True), ("silence",)])

    def test_redemarrage(self):
        self.ouvrir(FauxPC(installe=True, redemarrer=True))
        self.assertEqual(self.suivre("commencer", ("activer", False), "garder"), ["activer", "config", "redemarrer"])
        self.assertNotIn("redemarrer", self.gestes())  # jamais sans un clic
        self.assertEqual(Assistant(self.f, self.pc).etat()["etape"], "redemarrer")  # Onde rouvert sans redémarrer
        self.suivre("redemarrer")
        self.assertEqual(self.gestes()[-2:], ["reprendre", "redemarrer"])
        self.pc.demarre += 500
        self.a = Assistant(self.f, self.pc)
        self.assertEqual((self.a.etat()["etape"], self.a.etat()["attente"]), ("ecoute", True))
        self.assertEqual(self.suivre("oui"), ["difference"])

    def test_actions_deplacees_ignorees(self):
        self.ouvrir(FauxPC(installe=True))
        self.assertEqual(self.suivre("accepter", "redemarrer", "activer", "__init__", None, "aller"), ["accueil"] * 6)
        self.assertEqual(self.pc.journal, [])

    CHANGE = [{"famille": "Render", "nom": "casque", "carte": "Razer", "avant": "SFX/EFX", "apres": "SFX/MFX"}]

    def test_mode_change_par_deviceselector(self):
        self.ouvrir(FauxPC(installe=True, casque=True, micro=True))
        self.a.surveiller()  # premier regard : rien à comparer
        self.assertEqual((self.a.etat()["etape"], self.a.etat()["changements"]), ("accueil", []))
        self.pc.a["Render"]["effets"], self.pc.selecteur = "SFX/MFX", True
        self.a.surveiller()  # DeviceSelector essaie encore
        self.assertEqual(self.a.etat()["changements"], [])
        self.pc.selecteur = False
        self.a = Assistant(self.f, self.pc)  # Onde rouvert entre-temps : vu quand même
        self.a.surveiller()
        self.a.surveiller()
        e = self.a.etat()
        self.assertEqual((e["etape"], e["attente"], e["changements"]), ("ecoute", True, self.CHANGE))
        self.assertEqual(self.suivre("oui"), ["fin"])
        self.a.surveiller()
        self.assertEqual((self.a.etat()["etape"], self.a.etat()["changements"], self.pc.journal), ("fin", [], []))

    def test_mode_change_et_plus_de_son(self):
        """Déjà en SFX/MFX : ne pas proposer d'y passer."""
        self.ouvrir(FauxPC(installe=True, casque=True))
        self.a.surveiller()
        self.pc.a["Render"]["effets"] = "SFX/MFX"
        self.a.surveiller()
        self.assertEqual(self.suivre("non", "non"), ["verifier", "desactiver"])
        self.assertEqual(self.pc.journal, [])

    def test_changement_pendant_l_activation(self):
        self.ouvrir(FauxPC(installe=True, casque=True))
        self.suivre("commencer")
        self.pc.imprevus = self.CHANGE
        self.pc.a["Render"]["effets"] = "SFX/MFX"
        self.assertEqual(self.suivre(("activer", True), "garder"), ["config", "ecoute"])
        self.a.surveiller()  # déjà signalé : pas une seconde fois
        self.assertEqual((self.a.etat()["etape"], self.a.etat()["changements"]), ("ecoute", self.CHANGE))
        self.assertEqual((self.suivre("oui"), self.a.etat()["changements"]), (["difference"], []))

    def test_prevenu_de_la_ligne_rouge_seulement_pendant_deviceselector(self):
        self.ouvrir(FauxPC())
        vus, etat = {}, self.a.etat
        self.pc.telecharger = lambda avancer: vus.update(telecharger=etat()["controle"])
        vrai = self.pc.activer
        self.pc.activer = lambda *a: (vus.update(activer=etat()["controle"]), vrai(*a))[1]
        self.suivre("commencer", "telecharger", ("activer", False))
        self.assertEqual(vus, {"telecharger": False, "activer": True})

    def test_fichier_abime(self):
        self.f.write_text('{"etape": 3}')
        self.assertEqual(self.ouvrir(FauxPC()).etat()["etape"], "accueil")

    def test_sans_casque(self):
        self.ouvrir(FauxPC(installe=True))
        self.pc.a["Render"] = None
        self.assertEqual(self.suivre("commencer", ("activer", True)), ["activer", "activer"])
        self.assertEqual(self.pc.journal, [])


def cible(lien):
    """Ce que Windows ouvrira."""
    comtypes.CoInitialize()
    l = comtypes.CoCreateInstance(shelllink.ShellLink._reg_clsid_, interface=shelllink.IShellLinkW)
    l.QueryInterface(persist.IPersistFile).Load(str(lien), 0)
    return Path(l.GetPath(0))


class VraiSysteme(unittest.TestCase):
    """La partie fichiers du vrai Systeme, sur un faux dossier de configuration."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name)
        p = unittest.mock.patch.object(apo, "dossier_config", lambda: self.t)
        p.start()
        self.addCleanup(p.stop)
        self.config = self.t / "config.txt"

    def test_micro_branche_avec_l_assistant(self):
        """onde-micro.txt neutre et sa ligne, seulement si le micro est demandé et qu'Equalizer APO y est actif."""
        for demande, actif, attendu in ((False, True, False), (True, False, False), (True, True, True)):
            self.config.write_bytes(b"Preamp: -3 dB\r\n")
            s = Systeme(self.t / "Onde")
            s.appareils = lambda: {"Render": None, "Capture": {"guid": G2, "apo": actif}}
            s.brancher(False, demande)
            self.assertEqual((s.branche(), s.branche(True)), (True, attendu))
            self.assertIn(b"Preamp: -3 dB", self.config.read_bytes())
        self.assertNotRegex((self.t / "onde-micro.txt").read_text(), "Preamp|Filter")
        self.assertTrue(list(self.t.glob("config.txt.onde-sauvegarde-*")))

    def test_comparaison_rend_onde_txt(self):
        f = self.t / "onde.txt"
        f.write_bytes(b"mon reglage")
        lecteur = FauxLecteur()
        e = son.Essai(lambda: self.t, lecteur)
        e.jouer(False)
        self.assertEqual(f.read_bytes(), b"mon reglage")  # « Tu entends ? » n'y touche pas
        vus = []
        e.jouer(True)
        for avec in (False, True, False, True):
            e.choisir(avec)
            vus.append("Filter: ON HSC" in f.read_text())
        self.assertEqual((vus, lecteur.departs), ([False, True, False, True], 2))  # la musique ne repart jamais
        f.write_bytes(b"profil change")  # Onde écrit pendant l'essai : c'est ce réglage-là qui revient
        e.choisir(False)
        e.arreter()
        self.assertEqual(f.read_bytes(), b"profil change")
        e.jouer(True)
        f.write_bytes(b"neutre")  # Onde quitté pendant l'essai
        e.arreter()
        self.assertEqual(f.read_bytes(), b"neutre")
        e.jouer(True)
        lecteur.casser("panne")
        self.assertEqual((f.read_bytes(), e.etat()["joue"], e.etat()["erreur"]), (b"neutre", False, "panne"))

    def premiere(self, apo_present=True, render=True):
        """Une ouverture d'Onde. Rend les sauvegardes faites."""
        s, faites = Systeme(self.t / "Onde", menu=self.t / "menu"), []
        s.apo_present = lambda: apo_present
        s.appareils = lambda: {"Render": {"guid": G1, "famille": "Render"} if render else None, "Capture": {"guid": G2, "famille": "Capture"}}

        def sauver(dossier, *guids):
            dossier.mkdir(parents=True)
            (dossier / "sauvegarde.json").write_text(json.dumps({"appareils": [{"guid": g} for g in guids if g]}))
            faites.append(guids[:2])
        with unittest.mock.patch.object(assistant.secours, "sauver", sauver):
            s.premiere_sauvegarde()
        return faites

    def test_premiere_ouverture_prepare_rendre_le_son(self):
        lien = self.t / "menu" / "Rendre le son.lnk"
        self.assertEqual(self.premiere(apo_present=False), [])  # l'assistant sauvegardera avant de l'installer
        self.assertEqual(self.premiere(render=False), [])  # casque absent : prochaine ouverture
        self.assertFalse(lien.exists() or (self.t / "Onde").exists())
        (self.t / "menu").mkdir()
        (self.t / "menu" / "Rendre le son.cmd").touch()  # d'avant la 0.29
        self.assertEqual(self.premiere(), [(G1, G2)])
        self.assertTrue(lien.exists() and not lien.with_suffix(".cmd").exists())
        cmd, = (self.t / "Onde" / "sauvegarde-du-son").glob("*/Rendre le son.cmd")
        self.assertIn("-SansReglages", cmd.read_text("utf-8"))
        self.assertEqual(cible(lien).resolve(), cmd.resolve())
        self.assertEqual(self.premiere(), [])  # une seule fois : la première est la bonne
        lien.unlink()
        self.assertEqual(self.premiere(), [])
        self.assertTrue(lien.exists())

    def test_secours_impossible_onde_s_ouvre_quand_meme(self):
        class Casse:
            def premiere_sauvegarde(self):
                raise OSError("disque plein")
        with self.assertLogs("onde.fenetre", "ERROR"):
            fenetre.preparer_secours(Casse())

    def test_effacements_prevus_par_windows(self):
        d = r"C:\Program Files\EqualizerAPO"
        voir = lambda *l: programme_apo.effacements(lambda: list(l), d)
        self.assertEqual(voir("*1\\??\\" + d + r"\config\autre-1.dll", "", "\\??\\" + d.upper() + r"\EqualizerAPO.dll", "", "\\??\\" + d, ""),
                         {"autre-1.dll", "equalizerapo.dll", "equalizerapo"})
        self.assertEqual(voir(r"\??\C:\Program Files\EqualizerAPO 2\a.dll", "", r"\??\C:\Windows\Temp\x.tmp", ""), set())
        self.assertEqual(voir(r"\??\C:\Temp\neuf.dll", "!" + r"\??\C:\Program Files\EqualizerAPO\EqualizerAPO.dll"), {"equalizerapo.dll"})
        self.assertIsInstance(programme_apo.effacements(), set)  # le vrai registre se lit sans droits particuliers

    def test_a_effacer(self):
        s = Systeme(self.t)
        for present, noms, attendu in ((False, set(), False), (False, {"sndfile.dll"}, True), (True, {"ancien.tmp"}, False), (True, {"equalizerapo.dll"}, True)):
            with self.subTest(present=present, noms=noms), unittest.mock.patch.object(programme_apo, "effacements", lambda: noms):
                s.apo_present = lambda: present
                self.assertEqual(s.a_effacer(), attendu)
        with unittest.mock.patch.object(programme_apo, "effacements", side_effect=PermissionError):
            self.assertFalse(s.a_effacer())

    def test_activer_lit_la_reponse_et_ne_laisse_rien(self):
        def elever(arguments):
            d = json.loads(Path(arguments[1]).read_text("utf-8"))
            Path(arguments[1]).with_suffix(".resultat").write_text(json.dumps(reponse(d)), "utf-8")
        s = Systeme(self.t, elever=elever)
        demandes = [{"famille": "Render", "guid": G1, "nom": "casque", "carte": "Razer", "actif": True, "mode": None}]
        reponse = lambda d: {"ok": d["appareils"] == demandes and d["installeur"] is None, "redemarrer": True, "changements": []}
        self.assertEqual(s.activer(demandes, False), (True, []))
        reponse = lambda d: {"ok": False, "erreur": "refus"}
        with self.assertRaisesRegex(activation.Echec, "refus"):
            s.activer(demandes, False)
        s._elever = lambda a: None
        with self.assertRaises(activation.Echec):
            s.activer(demandes, False)
        self.assertEqual([f.name for f in self.t.iterdir()], [])


class ReglagesPresents(unittest.TestCase):
    CONFIG = ("# mes notes\r\nPreamp: -6 dB\r\nInclude: example.txt\r\nGraphicEQ: 25 0; 40 0; 63 0\r\n\r\n"
              "  Device: Casque\r\nFilter: ON PK Fc 100 Hz Gain 3 dB Q 1\r\nInclude: à moi.txt").encode("cp1252")

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.config = self.d / "config.txt"
        self.config.write_bytes(self.CONFIG)

    def test_lignes(self):
        self.assertEqual(len(apo.lignes_actives(self.d)), 5)
        apo.ajouter_include(self.d)
        self.assertEqual(apo.lignes_actives(self.d)[:2], ["Preamp: -6 dB", "Include: example.txt"])

    def test_pause_et_retour_a_l_identique(self):
        apo.ajouter_include(self.d)
        avant = self.config.read_bytes()
        self.assertTrue(apo.mettre_en_pause(self.d))
        self.assertEqual((apo.lignes_actives(self.d), apo.include_present(self.d), apo.en_pause(self.d)), ([], True, True))
        self.assertFalse(apo.mettre_en_pause(self.d))  # une seule fois
        self.assertTrue(apo.remettre_en_service(self.d))
        self.assertEqual((self.config.read_bytes(), apo.en_pause(self.d)), (avant, False))
        self.assertTrue(list(self.d.glob("config.txt.onde-sauvegarde-*")))

    def test_vide(self):
        for contenu in (b"", b"# rien\r\n", b"GraphicEQ: 25 0; 40 0\r\n"):
            self.config.write_bytes(contenu)
            self.assertEqual((apo.lignes_actives(self.d), apo.mettre_en_pause(self.d), self.config.read_bytes()), ([], False, contenu))


class FauxLecteur:
    departs, en_cours = 0, False

    def joue(self):
        return self.en_cours

    def regler(self, volume):
        self.volume = volume

    def demarrer(self, fini):
        self.departs, self.en_cours, self.fini = self.departs + 1, True, fini

    def arreter(self):
        self.en_cours = False

    def casser(self, erreur):
        self.en_cours = False
        self.fini(erreur)


class Musique(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.np, self.x = np, son.musique()
        self.p = np.abs(np.fft.rfft(self.x)) ** 2
        self.f = np.fft.rfftfreq(len(self.x), 1 / son.FE)

    def test_douce(self):
        np = self.np
        self.assertLessEqual(np.abs(self.x).max(), son.CRETE + 1e-6)
        self.assertLess(10 * np.log10((self.x ** 2).mean()), -28)
        self.assertLess(self.p[self.f > 3000].sum() / self.p.sum(), 0.002)  # l'ancien son avait des notes à 5 280 Hz
        self.assertLess(abs(self.x[0] - self.x[-1]), 0.01)  # la boucle ne claque pas

    def test_sans_et_avec_au_meme_niveau_jamais_plus_fort(self):
        from onde.config_apo import Bande, gain_db
        from onde.micro import filtrer
        from onde.config_apo import Effets, preampli_voix
        np, niveaux, timbres = self.np, [], []
        pre = [float(re.search(r"Preamp: (\S+) dB", t)[1]) for t in son.textes()]
        for bandes, p in zip(([], son.EFFET), pre):
            y = filtrer(np.tile(self.x, 2), son.FE, bandes, Effets())[len(self.x):] * 10 ** ((p - preampli_voix(bandes, fe=son.FE)) / 20)
            self.assertLessEqual(np.abs(y).max(), son.CRETE)
            e = np.abs(np.fft.rfft(y)) ** 2
            i = np.arange(320, 80000, 16)  # 20 Hz à 5 kHz
            k = np.array([10 ** (gain_db(Bande("highshelf", 1682, 4), self.f[j]) / 10) for j in i])
            bloc = np.add.reduceat(e[320:80000], np.arange(0, 79680, 16))
            niveaux.append(10 * np.log10((bloc * k).sum()))
            timbres.append(10 * np.log10(e[(self.f > 500) & (self.f < 3000)].sum() / e.sum()))
        self.assertLess(abs(niveaux[0] - niveaux[1]), 0.5)
        self.assertGreater(timbres[0] - timbres[1], 7)  # différence nette

    def test_lecteur(self):
        """Montée progressive, volume suivi, boucle sans trou, arrêt en douceur, puis panne."""
        np, ici = self.np, self

        class Sortie:
            def __init__(self, frequence):
                self.recu, self.ferme = [], False
                ici.sorties.append(self)
            avance = lambda self: 0
            perimee = lambda self: False
            ecrire = lambda self, x: self.recu.append(np.array(x))

            def fermer(self):
                self.ferme = True
        self.sorties, finis = [], []
        l = son.Lecteur(Sortie)
        l.regler(100)
        l.demarrer(finis.append)
        fin = time.monotonic() + 5
        while not self.sorties or len(self.sorties[0].recu) < 40:
            self.assertLess(time.monotonic(), fin)
            time.sleep(0.005)
        self.assertTrue(l.joue())
        l.arreter()
        y = np.concatenate(self.sorties[0].recu)
        self.assertEqual((l.joue(), self.sorties[0].ferme, finis), (False, True, []))
        self.assertLess(np.abs(y[:4800]).max(), 0.01)  # le premier dixième de seconde est presque muet
        self.assertLess(np.abs(np.diff(y)).max(), 0.03)
        self.assertLess(abs(y[-1]), 0.001)
        self.assertLessEqual(np.abs(y).max(), son.CRETE + 1e-6)

        def absente(frequence):
            raise OSError("aucune sortie")
        l = son.Lecteur(absente)
        l.demarrer(finis.append)
        l._fil.join(5)
        self.assertEqual((l.joue(), len(finis)), (False, 1))
        self.assertIn("sortie audio", finis[0])
        l = son.Lecteur(Sortie, limite=0.05)  # oubliée : s'arrête seule
        l.demarrer(finis.append)
        l._fil.join(5)
        self.assertEqual(finis[1:], [""])


if __name__ == "__main__":
    unittest.main()
