import json
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import comtypes

from onde.melangeur import Melangeur

logging.getLogger("onde.melangeur").setLevel(logging.ERROR)


class Fausse:
    def __init__(self, exe, volume=1.0, muet=False, cle=None, ident=None):
        self.ident = ident or "id:" + exe
        self.exe, self.nom, self.cle = exe, exe.removesuffix(".exe"), cle or exe
        self.volume, self.muet, self.ecrits, self.son = volume, muet, 0, True

    def joue(self):
        return self.son

    def regler(self, volume, muet):
        self.volume = self.volume if volume is None else volume
        self.muet = self.muet if muet is None else muet
        self.ecrits += 1


class MelangeurTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.fichier = Path(t.name) / "Onde" / "volumes.json"
        self.general = Fausse("", 0.73)
        self.sessions = []
        self.m = self.creer()
        self.m.tour()  # Onde est lancé ; les applis s'ouvrent ensuite

    def creer(self):
        return Melangeur(self.fichier, lambda: (self.general, self.sessions), periode=0.02)

    def ouvrir(self, *args, **kw):
        s = Fausse(*args, **kw)
        self.sessions.append(s)
        self.m.tour()
        return s

    def appli(self, exe):
        return next(a for a in self.m.etat()["applis"] if a["id"] == exe)

    def test_premier_lancement_ne_change_rien(self):
        for exe, v in (("wow.exe", 0.4), ("discord.exe", 1), ("inconnu.exe", 0.333)):
            self.ouvrir(exe, v)
        self.m.tour()
        self.assertEqual([s.ecrits for s in (*self.sessions, self.general)], [0] * 4)
        self.assertEqual([self.appli(e)["canal"] for e in ("wow.exe", "discord.exe", "inconnu.exe")],
                         ["jeu", "chat", None])
        self.assertEqual(self.m.etat()["general"], {"vol": 73, "muet": False})

    def test_canal_et_appli_se_multiplient(self):
        wow, discord = self.ouvrir("wow.exe"), self.ouvrir("discord.exe")
        self.m.regler_canal("jeu", {"vol": 50, "muet": False})
        self.m.regler_appli("wow.exe", {"canal": "jeu", "vol": 60, "muet": False})
        self.m.tour()
        self.assertAlmostEqual(wow.volume, 0.3)
        self.assertEqual(discord.ecrits, 0)

    def test_muet_du_canal_ou_de_l_appli(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 100, "muet": True})
        self.m.tour()
        self.assertTrue(wow.muet)
        self.assertFalse(self.appli("wow.exe")["muet"])
        self.m.regler_canal("jeu", {"vol": 100, "muet": False})
        self.m.tour()
        self.assertFalse(wow.muet)

    def test_appli_rouverte_retrouve_le_volume_de_son_canal(self):
        self.ouvrir("spotify.exe")
        self.m.regler_canal("media", {"vol": 40, "muet": False})
        self.m.tour()
        self.sessions.clear()
        self.m.tour()
        self.assertEqual(self.m.etat()["applis"], [])
        self.assertAlmostEqual(self.ouvrir("spotify.exe", cle="autre").volume, 0.4)

    def test_toutes_les_sessions_d_une_appli(self):
        a, b = self.ouvrir("discord.exe", cle="1"), self.ouvrir("discord.exe", cle="2")
        self.assertEqual(len(self.m.etat()["applis"]), 1)
        self.m.regler_appli("discord.exe", {"canal": "chat", "vol": 20, "muet": False})
        self.m.tour()
        self.assertEqual((a.volume, b.volume), (0.2, 0.2))

    def test_changement_fait_dans_windows_est_repris(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 50, "muet": False})
        self.m.tour()
        wow.volume, wow.muet, n = 0.25, True, wow.ecrits
        self.m.tour()
        self.assertEqual((self.appli("wow.exe")["vol"], self.appli("wow.exe")["muet"]), (50, True))
        self.assertEqual(wow.ecrits, n)

    def test_windows_ne_depasse_pas_le_canal(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 50, "muet": False})
        self.m.tour()
        wow.volume = 0.9
        self.m.tour()
        self.assertEqual((wow.volume, self.appli("wow.exe")["vol"]), (0.5, 100))

    def test_reactiver_dans_windows_garde_le_volume_de_l_appli(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 0, "muet": False})
        self.m.regler_appli("wow.exe", {"canal": "jeu", "vol": 80, "muet": True})
        self.m.tour()
        wow.muet = False
        self.m.tour()
        self.assertEqual((self.appli("wow.exe")["vol"], self.appli("wow.exe")["muet"]), (80, False))

    def test_pas_de_derive_a_petit_volume(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 7, "muet": False})
        self.m.regler_appli("wow.exe", {"canal": "jeu", "vol": 33, "muet": False})
        self.m.tour()
        for _ in range(20):
            wow.muet = not wow.muet
            self.m.tour()
        self.assertEqual(self.appli("wow.exe")["vol"], 33)

    def test_sans_canal_windows_a_le_dernier_mot(self):
        self.ouvrir("jeu-inconnu.exe", 0.5)
        self.sessions.clear()
        self.m.tour()
        s = self.ouvrir("jeu-inconnu.exe", 0.8, cle="autre")
        self.assertEqual((s.ecrits, self.appli("jeu-inconnu.exe")["vol"]), (0, 80))

    def test_general_suit_windows_et_onde(self):
        self.m.tour()
        self.general.volume = 0.2
        self.m.tour()
        self.assertEqual(self.m.etat()["general"]["vol"], 20)
        self.m.regler_general({"vol": 35, "muet": True})
        self.m.tour()
        self.assertEqual((self.general.volume, self.general.muet), (0.35, True))
        self.general = None  # casque débranché
        self.m.tour()
        self.assertIsNone(self.m.etat()["general"])

    def test_appli_fermee_pendant_l_ecriture(self):
        s, autre = self.ouvrir("wow.exe"), self.ouvrir("wowt.exe")

        def regler(*_):
            raise comtypes.COMError(-1, "", None)
        s.regler = regler
        self.m.regler_canal("jeu", {"vol": 10, "muet": False})
        self.m.tour()
        self.assertAlmostEqual(autre.volume, 0.1)

    def test_ecriture_refusee_un_instant(self):
        wow = self.ouvrir("wow.exe")
        vrai, refus = Fausse.regler, comtypes.COMError(-1, "", None)
        with mock.patch.object(Fausse, "regler", side_effect=refus):
            self.m.regler_appli("wow.exe", {"vol": 40})
            self.m.regler_general({"vol": 10})
            self.m.tour()
        self.assertIs(Fausse.regler, vrai)
        self.m.tour()
        self.assertEqual((wow.volume, self.general.volume, self.appli("wow.exe")["vol"]), (0.4, 0.1, 40))

    def test_appli_sans_canal_reglee_puis_changement_de_sortie(self):
        self.ouvrir("jeu-inconnu.exe", cle="casque")
        self.m.regler_appli("jeu-inconnu.exe", {"vol": 30, "muet": True})
        self.m.tour()
        self.sessions.clear()
        self.m.tour()
        s = self.ouvrir("jeu-inconnu.exe", cle="enceintes")
        self.assertEqual((s.volume, s.muet), (0.3, True))

    def test_pas_de_geste_avant_la_premiere_lecture_de_windows(self):
        self.m = Melangeur(self.fichier, mock.Mock(side_effect=OSError("service arrêté")))
        self.assertRaises(OSError, self.m.tour)
        self.assertFalse(self.m.etat()["pret"])
        self.assertRaises(ValueError, self.m.regler_canal, "jeu", {"vol": 90})

    def test_alerte_d_enregistrement_ne_clignote_pas(self):
        with mock.patch("onde.reglages.ecrire", side_effect=OSError("plein")), mock.patch("onde.melangeur.REPOS", 0):
            self.m.regler_canal("jeu", {"vol": 90})
            self.m.demarrer()
            self.addCleanup(self.m.arreter)
            self.attendre(lambda: self.m.etat()["alerte"])
            for _ in range(40):
                self.assertTrue(self.m.etat()["alerte"])
                time.sleep(0.005)

    def niveaux(self):
        return [(round(s.volume, 4), s.muet) for s in self.sessions]

    def test_rendre_les_volumes_d_origine(self):
        self.ouvrir("wow.exe", 0.373)
        self.ouvrir("discord.exe", 1.0, True)
        self.ouvrir("spotify.exe", 0.2)
        self.m.regler_canal("jeu", {"vol": 50})
        self.m.regler_appli("discord.exe", {"muet": False, "vol": 60})
        self.m.tour()
        self.m.regler_appli("wow.exe", {"vol": 10})
        self.m.tour()
        a = self.m.apercu_rendre()
        self.assertTrue(a["canaux"])
        self.assertEqual([(x["nom"], x["plus_fort"]) for x in a["applis"]], [("discord", False), ("wow", True)])
        self.assertEqual((a["applis"][1]["de"]["vol"], a["applis"][1]["vers"]["vol"]), (5, 37))
        self.m.rendre()
        for _ in range(3):
            self.m.tour()
        self.assertEqual(self.niveaux(), [(0.373, False), (1.0, True), (0.2, False)])
        self.assertEqual(self.sessions[2].ecrits, 0)
        self.assertEqual(self.m.etat()["canaux"]["jeu"]["vol"], 100)
        self.assertEqual(self.m.apercu_rendre(), {"canaux": False, "applis": []})

    def test_origine_apres_un_changement_dans_windows(self):
        wow = self.ouvrir("wow.exe", 1.0)
        wow.volume = 0.6  # réglé dans Windows avant qu'Onde y touche
        self.m.tour()
        self.m.regler_appli("wow.exe", {"vol": 30})
        self.m.tour()
        self.m.rendre()
        self.m.tour()
        self.assertEqual(wow.volume, 0.6)

    def test_rendre_une_appli_fermee_apres_relance_d_onde(self):
        for exe in ("wow.exe", "jeu-inconnu.exe"):
            self.ouvrir(exe, 0.8)
            self.m.regler_appli(exe, {"vol": 10})
        self.m.tour()
        self.sessions.clear()
        self.m.tour()
        self.assertFalse(self.m.apercu_rendre()["applis"][0]["ouverte"])
        self.m.rendre()
        self.m.tour()
        self.m.arreter()
        self.m = self.creer()
        self.sessions += [Fausse("wow.exe", 0.1, cle="b"), Fausse("jeu-inconnu.exe", 0.1, cle="c")]
        self.m.tour()
        self.m.tour()
        self.assertEqual(self.niveaux(), [(0.8, False)] * 2)
        self.assertEqual(self.appli("jeu-inconnu.exe")["vol"], 80)

    def test_rendre_garde_les_niveaux_propres_a_chaque_sortie(self):
        self.ouvrir("discord.exe", 1.0, cle="1", ident="casque")
        self.sessions.clear()
        self.m = self.creer()
        self.sessions += [Fausse("discord.exe", 1.0, cle="1", ident="casque"),
                          Fausse("discord.exe", 0.3, cle="2", ident="ecran")]
        self.m.tour()
        self.m.regler_appli("discord.exe", {"vol": 20})
        self.m.tour()
        self.assertEqual(self.niveaux(), [(0.2, False)] * 2)
        self.m.rendre()
        self.m.tour()
        self.m.tour()
        self.assertEqual(self.niveaux(), [(1.0, False), (0.3, False)])

    def test_rendre_ne_monte_pas_une_appli_fermee_sans_origine(self):
        self.m.regler_canal("jeu", {"vol": 50})
        self.m.arreter()
        self.m = self.creer()
        self.sessions.append(Fausse("wow.exe", 0.5))
        self.m.tour()  # reprise telle quelle : aucune écriture, aucune origine
        self.sessions.clear()
        self.m.tour()
        self.m.rendre()
        self.assertEqual(self.ouvrir("wow.exe", 0.5, cle="b").volume, 0.5)

    def test_apercu_montre_la_plus_forte_hausse(self):
        self.m = self.creer()
        self.sessions += [Fausse("discord.exe", 0.3, cle="1", ident="ecran"),
                          Fausse("discord.exe", 1.0, cle="2", ident="casque")]
        self.m.tour()
        self.m.regler_appli("discord.exe", {"vol": 50})
        self.m.tour()
        a, = self.m.apercu_rendre()["applis"]
        self.assertEqual((a["de"]["vol"], a["vers"]["vol"], a["plus_fort"]), (50, 100, True))
        # casque débranché : annoncé à part, puis plus proposé une fois demandé
        casque = self.sessions.pop()
        self.m.tour()
        self.assertEqual([x["ouverte"] for x in self.m.apercu_rendre()["applis"]], [True, False])
        self.m.rendre()
        self.m.tour()
        self.assertEqual(self.m.apercu_rendre()["applis"], [])
        casque.cle = "3"
        self.sessions.append(casque)
        self.m.tour()
        self.m.tour()
        self.assertEqual(self.niveaux(), [(0.3, False), (1.0, False)])
        # Discord relancé : les niveaux rendus tiennent
        self.sessions.clear()
        self.m.tour()
        self.assertEqual(self.ouvrir("discord.exe", 1.0, cle="4", ident="casque").volume, 1.0)

    def test_geste_juste_apres_la_remise(self):
        wow, spo = self.ouvrir("wow.exe"), self.ouvrir("spotify.exe")
        self.m.regler_appli("wow.exe", {"vol": 50})
        self.m.regler_canal("media", {"vol": 50})
        self.m.tour()
        self.m.rendre()
        self.m.regler_canal("jeu", {"vol": 20})
        self.m.regler_appli("spotify.exe", {"vol": 10})
        self.m.tour()
        self.m.tour()
        self.assertEqual((wow.volume, spo.volume), (0.2, 0.1))

    def test_remise_puis_fermeture_immediate_d_onde(self):
        wow = self.ouvrir("wow.exe", 0.8)
        self.m.regler_canal("jeu", {"vol": 50})
        self.m.tour()
        self.m.rendre()
        self.m.arreter()
        self.assertEqual(wow.volume, 0.4)
        self.m = self.creer()
        self.m.tour()
        self.assertEqual((wow.volume, self.m.etat()["canaux"]["jeu"]["vol"]), (0.8, 100))

    def test_origine_abimee_ignoree(self):
        self.fichier.parent.mkdir(exist_ok=True)
        applis = {"wow.exe": {"canal": "jeu", "vol": 50, "muet": False}}
        base = {"exe": "wow.exe", "vol": 0.5, "muet": False}
        self.fichier.write_text(json.dumps({"applis": applis, "origines": {
            "a": {**base, "vol": "x"}, "b": {**base, "exe": []}, "c": {**base, "vol": 7}, "d": base, "e": 3}}))
        self.m = self.creer()
        self.m.tour()
        self.assertEqual(list(self.m._origines), ["d"])

    def test_un_geste_apres_la_remise_passe_avant(self):
        self.ouvrir("wow.exe", 0.8)
        self.m.regler_appli("wow.exe", {"vol": 10})
        self.m.tour()
        self.sessions.clear()
        self.m.rendre()
        self.m.tour()
        self.m.regler_appli("wow.exe", {"vol": 25})
        self.assertEqual(self.ouvrir("wow.exe", 0.1, cle="b").volume, 0.25)
        self.assertEqual(self.m.apercu_rendre()["applis"][0]["vers"]["vol"], 80)

    def test_rendre_malgre_un_refus_passager(self):
        wow = self.ouvrir("wow.exe", 0.8)
        self.m.regler_appli("wow.exe", {"vol": 10})
        self.m.tour()
        with mock.patch.object(Fausse, "regler", side_effect=comtypes.COMError(-1, "", None)):
            self.m.rendre()
            self.m.tour()
        self.m.tour()
        self.assertEqual(wow.volume, 0.8)

    def test_canal_propose_une_seule_fois(self):
        for exe in ("wow.exe", "sons-systeme", "nouveau.exe", "autre.exe"):
            self.ouvrir(exe)
        proposees = [a["id"] for a in self.m.etat()["applis"] if a["proposer"]]
        self.assertEqual(proposees, ["autre.exe", "nouveau.exe"])
        self.m.proposee("nouveau.exe")
        self.assertTrue(self.appli("nouveau.exe")["proposer"])  # reste à l'écran jusqu'à la réponse
        self.m.regler_appli("nouveau.exe", {"canal": None})
        self.assertFalse(self.appli("nouveau.exe")["proposer"])
        self.m.arreter()
        self.m = self.creer()
        self.m.tour()
        self.assertFalse(self.appli("nouveau.exe")["proposer"])
        self.assertTrue(self.appli("autre.exe")["proposer"])  # jamais affichée : encore à poser

    def test_appli_muette_jamais_proposee(self):
        """Flow Launcher ouvre une session dès son lancement, sans rien jouer."""
        s = Fausse("flow.launcher.exe")
        s.son = False
        self.sessions.append(s)
        for _ in range(2):  # au lancement suivant non plus
            self.m.tour()
            self.assertFalse(self.appli(s.exe)["proposer"])
            self.m._enregistrer()
            self.m = self.creer()
        self.m.tour()
        s.son = True
        self.m.tour()
        s.son = False  # la question ne disparaît pas entre deux sons
        self.m.tour()
        self.assertTrue(self.appli(s.exe)["proposer"])

    def test_valeurs_refusees(self):
        self.ouvrir("wow.exe")
        for appel in (lambda: self.m.regler_canal("micro", {"vol": 5, "muet": False}),
                      lambda: self.m.regler_appli("wow.exe", {"canal": "micro", "vol": 5, "muet": False}),
                      lambda: self.m.regler_appli("absent.exe", {"canal": "jeu", "vol": 5, "muet": False}),
                      lambda: self.m.regler_general({"vol": float("nan"), "muet": False})):
            self.assertRaises((ValueError, KeyError), appel)

    def test_conserve_et_repare(self):
        self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 30, "muet": True})
        self.m.arreter()
        m = self.creer()
        self.assertFalse(m.etat()["pret"])
        m.tour()
        self.assertEqual(m.etat()["canaux"]["jeu"], {"vol": 30, "muet": True})
        self.fichier.write_text(json.dumps({"canaux": {"jeu": {"vol": "x"}, "chat": {"vol": 999, "muet": 0}},
                                            "applis": {"a.exe": 3, "wow.exe": {"vol": 5, "muet": False, "canal": "?"}}}))
        m = self.creer()
        self.sessions.clear()
        m.tour()
        self.assertEqual([c["vol"] for c in m.etat()["canaux"].values()], [100, 100, 100])
        self.assertEqual(m._applis, {"wow.exe": {"canal": None, "vol": 5, "muet": False}})

    def test_nouvelle_session_d_une_appli_reglee_sans_canal(self):
        a = self.ouvrir("sons-systeme", cle="casque")
        self.m.regler_appli("sons-systeme", {"vol": 30, "muet": True})
        self.m.tour()
        b = self.ouvrir("sons-systeme", cle="hdmi")
        self.m.tour()
        self.assertEqual([(s.volume, s.muet) for s in (a, b)], [(0.3, True)] * 2)

    def test_sessions_de_niveaux_differents_laissees_telles_quelles(self):
        for exe in ("discord.exe", "sons-systeme"):
            self.sessions += [Fausse(exe, 1.0, cle=exe + "1"), Fausse(exe, 0.3, True, cle=exe + "2")]
        for m in (self.m, self.creer()):
            m.tour()
            m.tour()
        self.assertEqual([s.ecrits for s in self.sessions], [0] * 4)
        self.assertEqual((self.appli("discord.exe")["vol"], self.appli("discord.exe")["muet"]), (30, False))

    def test_canal_bas_chaque_cran_compte(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 10})
        for vol in (5, 4, 1, 0):
            self.m.regler_appli("wow.exe", {"vol": vol})
            self.m.tour()
            self.assertAlmostEqual(wow.volume, vol / 1000)

    def test_relancer_onde_garde_ce_que_windows_a_change(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 50})
        self.m.tour()
        self.m.arreter()
        wow.volume, wow.muet, wow.ecrits = 0.2, True, 0
        self.m = self.creer()
        self.m.tour()
        self.assertEqual((wow.ecrits, self.appli("wow.exe")["vol"], self.appli("wow.exe")["muet"]), (0, 40, True))

    def test_relancer_onde_garde_le_plafond_du_canal(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_canal("jeu", {"vol": 50})
        self.m.arreter()
        wow.volume = 1.0
        self.creer().tour()
        self.assertEqual(wow.volume, 0.5)

    def test_le_geste_passe_avant_un_changement_simultane(self):
        wow = self.ouvrir("wow.exe")
        self.m.regler_appli("wow.exe", {"vol": 20})
        self.m.tour()
        wow.volume, wow.muet = 0.9, True
        self.m.regler_appli("wow.exe", {"vol": 20})
        self.m.tour()
        self.assertEqual((wow.volume, wow.muet), (0.2, True))  # le muet, non touché, vient de Windows

    def test_geste_sur_le_canal_pendant_un_changement_dans_windows(self):
        wow = self.ouvrir("wow.exe")
        wow.volume = 0.8
        self.m.regler_canal("jeu", {"vol": 50})
        self.m.tour()
        self.assertEqual((wow.volume, self.appli("wow.exe")["vol"]), (0.4, 80))

    def test_volume_general_ne_remet_pas_le_son(self):
        self.general.muet = True  # touche Muet du clavier, pas encore lue
        self.m.regler_general({"vol": 40})
        self.m.tour()
        self.assertEqual((self.general.volume, self.general.muet), (0.4, True))
        self.assertEqual(self.m.etat()["general"], {"vol": 40, "muet": True})

    def attendre(self, condition):
        fin = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), fin, self.m.etat())
            time.sleep(0.01)

    def test_fichier_verrouille_au_lancement(self):
        self.fichier.parent.mkdir(exist_ok=True)
        self.fichier.write_text('{"canaux": {"jeu": {"vol": 25, "muet": false}}}')
        self.m = self.creer()
        with mock.patch("onde.reglages.lire", side_effect=PermissionError("verrouillé")):
            self.m.demarrer()
            self.addCleanup(self.m.arreter)
            self.attendre(lambda: self.m.etat()["alerte"])
            self.assertRaises(ValueError, self.m.regler_canal, "jeu", {"vol": 90})
        self.attendre(lambda: self.m.etat()["pret"] and not self.m.etat()["alerte"])
        self.assertEqual(self.m.etat()["canaux"]["jeu"]["vol"], 25)

    def test_enregistrement_impossible_signale_sans_bloquer(self):
        libre = threading.Event()

        def ecrire(*_):
            libre.wait(5)
            raise OSError("disque plein")
        with mock.patch("onde.reglages.ecrire", ecrire), mock.patch("onde.melangeur.REPOS", 0):
            self.m.demarrer()
            self.m.regler_canal("jeu", {"vol": 90})
            time.sleep(0.1)
            debut = time.monotonic()
            self.m.regler_canal("jeu", {"vol": 80})
            self.m.etat()
            self.assertLess(time.monotonic() - debut, 0.05)
            libre.set()
            self.attendre(lambda: "non enregistrés" in self.m.etat()["alerte"])
        self.attendre(lambda: not self.m.etat()["alerte"] and self.fichier.exists())
        self.m.arreter()
        self.assertEqual(json.loads(self.fichier.read_text())["canaux"]["jeu"]["vol"], 80)

    def test_le_fil_applique_et_enregistre_puis_survit_a_une_panne(self):
        pannes = [OSError("service audio arrêté")]
        s = Fausse("wow.exe")

        def lire():
            if pannes:
                raise pannes.pop()
            return self.general, [s]
        self.m = Melangeur(self.fichier, lire, periode=0.02)
        self.m.demarrer()
        self.addCleanup(self.m.arreter)
        fin = time.monotonic() + 5
        while not self.m.etat()["applis"] and time.monotonic() < fin:
            time.sleep(0.01)
        self.m.regler_canal("jeu", {"vol": 60, "muet": False})
        while (s.volume != 0.6 or not self.fichier.exists()) and time.monotonic() < fin:
            time.sleep(0.01)
        self.assertEqual(s.volume, 0.6)


if __name__ == "__main__":
    unittest.main()
