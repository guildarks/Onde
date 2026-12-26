import contextlib
import hashlib
import http.client
import io
import json
import subprocess
import tempfile
import unittest
import unittest.mock
import urllib.error
from pathlib import Path

from onde.batterie import bluetooth, casques, catalogue, headsetcontrol, hid, razer
from onde.batterie.casques import Casque
from onde.batterie.catalogue import Modele
from onde.batterie.modele import Mesure
from onde.batterie.surveillance import SEUILS, Alertes, Surveillance, phrase, verifier

RAZER = Casque("usb:1532:0555", "Razer", ids=(0x1532, 0x0555))
AUTRE = Casque("usb:1234:5678", "Autre", ids=(0x1234, 0x5678))


def reponse(commande, valeur, ack=1):
    return bytes([2, 0x0E, 0x50, 0x49, 8, 0xCC, 0xE9, 0xCD, 0x7A, 1, 4, 0, commande, ack, 1, valeur]).ljust(64, b"\0")


BRUIT = bytes.fromhex("020d5049010000000000030021010000060b").ljust(64, b"\0")


class AnnonceTest(unittest.TestCase):
    """Même forme que les messages du casque, octets variables à zéro, au branchement et au débranchement du câble."""
    BRANCHE = bytes.fromhex("020e504908000000000004002a020101504908000000000004002a020100").ljust(64, b"\0")
    DEBRANCHE = bytes.fromhex("020e504908000000000004002a020100504908000000000004002a020100").ljust(64, b"\0")
    NIVEAU = bytes.fromhex("020e5049080000000000040021020142504908000000000004002a020100").ljust(64, b"\0")

    def test_vrais_messages(self):
        lus = [razer.annonce(m) for m in (self.BRANCHE, self.DEBRANCHE, self.NIVEAU, BRUIT, reponse(0x2A, 1), b"", bytes(64))]
        self.assertEqual(lus, [(0x2A, 1), (0x2A, 0), (0x21, 66), None, None, None, None])

    def test_ecoute_sans_rien_envoyer(self):
        messages, dits, demandes = [self.BRANCHE, None, BRUIT, self.NIVEAU, self.DEBRANCHE], [], []

        class Canal:  # sans « envoyer » : tout envoi planterait
            def recevoir(self, delai):
                return messages.pop(0)

        @contextlib.contextmanager
        def ouvrir(*a, **k):
            demandes.append(k)
            yield Canal()
        razer.ecouter((0x1532, 0x0555), lambda **a: dits.append(a), lambda: bool(messages), ouvrir)
        self.assertEqual(dits, [{"charge": True}, {"niveau": 66}, {"charge": False}])
        self.assertEqual(demandes, [{"ecoute": True}])
        with self.assertRaises(ValueError):
            razer.ecouter((1, 2), None, None, ouvrir)
        self.assertFalse(casques.ecoutable(AUTRE))
        self.assertFalse(casques.ecoutable(None))


class CanalFaux:
    def __init__(self, reponses):
        self.envoyes, self.reponses, self.file = [], reponses, []

    def envoyer(self, m):
        self.envoyes.append(m)
        self.file += self.reponses.get(m[10], [])

    def recevoir(self, delai):
        return self.file.pop(0) if self.file else None


class RazerTest(unittest.TestCase):
    def lire(self, reponses, ids=(0x1532, 0x0555)):
        self.canal = CanalFaux(reponses)
        horloge = iter(range(10000))
        ancien, hid.time = hid.time, type("T", (), {"sleep": lambda s: None, "monotonic": lambda: next(horloge) / 10})
        self.addCleanup(setattr, hid, "time", ancien)
        return razer.lire(ids, lambda *a: contextlib.nullcontext(self.canal))

    def test_seuls_les_deux_messages_autorises(self):
        self.assertEqual({m.rstrip(b"\0").hex(" ") for m in razer.MESSAGES.values()},
                         {"02 80 08 00 00 50 41 08 00 03 21", "02 80 08 00 00 50 41 08 00 03 2a"})
        self.assertEqual({len(m) for m in razer.MESSAGES.values()}, {64})

    def test_lecture(self):
        m = self.lire({0x21: [BRUIT, reponse(0x2A, 1), reponse(0x21, 15)], 0x2A: [reponse(0x2A, 1)]})
        self.assertEqual(m, Mesure(15, True))
        self.assertEqual(self.canal.envoyes, [razer.MESSAGES[0x21], razer.MESSAGES[0x2A]])

    def test_sans_charge_et_charge_inconnue(self):
        self.assertEqual(self.lire({0x21: [reponse(0x21, 0)], 0x2A: [reponse(0x2A, 0)]}), Mesure(0, False))
        self.assertEqual(self.lire({0x21: [reponse(0x21, 50)]}), Mesure(50, None, charge_ratee=True))

    def test_jamais_de_faux_chiffre(self):
        for r in ([], [BRUIT], [reponse(0x21, 101)], [reponse(0x21, 40, ack=0)], [reponse(0x21, 40)[:14]]):
            with contextlib.suppress(OSError):  # une réponse absurde n'est pas un silence
                self.assertIsNone(self.lire({0x21: r}))
            self.assertLessEqual(len(self.canal.envoyes), 4)

    def test_seul_un_vrai_silence_rend_none(self):
        self.assertIsNone(self.lire({}))
        for r in ({0x21: [reponse(0x21, 101)]}, {0x2A: [reponse(0x2A, 0)]}):
            with self.assertRaises(OSError):
                self.lire(r)

    ON = "02 80 07 00 00 50 41 0e 00 02 e1 01"

    def activer(self, engager, muet=True, ids=(0x1532, 0x0555)):
        """Faux casque : muet tant que le mode distant n'est pas arrivé deux fois."""
        self.lire({})
        canal, vrai = self.canal, CanalFaux.envoyer
        canal.envoyes = []

        def envoyer(m):
            if not muet or sum(x[10] == 0xE1 for x in canal.envoyes) == 2:
                canal.reponses = {0x21: [reponse(0x21, 50)], 0x2A: [reponse(0x2A, 0)]}
            vrai(canal, m)
        canal.envoyer = envoyer
        m = razer.activer(ids, engager, lambda *a: contextlib.nullcontext(canal))
        self.assertLessEqual({x.rstrip(b"\0").hex(" ") for x in canal.envoyes},
                             {self.ON, "02 80 08 00 00 50 41 08 00 03 21", "02 80 08 00 00 50 41 08 00 03 2a"})
        self.assertEqual({len(x) for x in canal.envoyes}, {64})
        return m, [x[10] for x in canal.envoyes]

    def test_activation_apres_les_deux_lectures(self):
        m, envoyes = self.activer(lambda: True)
        self.assertEqual((m, envoyes), (Mesure(50, False), [0x21, 0x21, 0x21, 0x2A, 0xE1, 0xE1, 0x21, 0x2A]))

    def test_pas_d_activation_sans_accord_ni_si_le_casque_repond(self):
        self.assertEqual(self.activer(lambda: False), (None, [0x21, 0x21, 0x21, 0x2A]))
        self.assertEqual(self.activer(lambda: self.fail("demandé pour rien"), muet=False), (Mesure(50, False), [0x21, 0x2A]))

    def test_activation_de_ce_modele_seulement(self):
        self.assertEqual(razer.ACTIVABLES, {(0x1532, 0x0555)})
        for ids in ((0x1532, 0x0556), (0x1532, 0x0528), (0x1234, 0x5678)):
            with self.assertRaises(ValueError):
                razer.activer(ids, lambda: self.fail("jamais"), lambda *a: self.fail("canal ouvert"))
        self.assertTrue(casques.activable(RAZER))
        self.assertFalse(casques.activable(AUTRE) or casques.activable(None))
        with avec_modele(AUTRE.ids, methode="razer")[0]:
            self.assertFalse(casques.activable(AUTRE))

    def test_synapse(self):
        for nom in ("RazerAppEngine.exe", "Razer Synapse 3.exe", "Razer Synapse Service.exe", "Razer Central.exe"):
            self.assertTrue(razer.synapse_ouvert(lambda: ["a.exe", None, nom]), nom)
        self.assertFalse(razer.synapse_ouvert(lambda: ["Onde.exe", None, "explorer.exe"]))

        def refuse():
            raise OSError("refusé")
        self.assertTrue(razer.synapse_ouvert(refuse))

    def test_signe_du_casque(self):
        self.assertTrue(razer.signe(reponse(0x55, 1, ack=2)))
        for m in (reponse(0x21, 50), BRUIT, b"", bytes(64)):
            self.assertFalse(razer.signe(m))

    def test_autre_modele_refuse(self):
        with self.assertRaises(ValueError):
            self.lire({}, (0x1532, 0x0528))
        self.assertEqual(self.canal.envoyes, [])


class WindowsFaux:
    CONTENEUR, CONNECTE, BATTERIE, MATERIEL, NOM, NOM_USB = "conteneur", "connecte", "batterie", "materiel", "nom", "nom_usb"

    def __init__(self, arbre):
        self.arbre = arbre  # {identifiant: {propriété: valeur, "parent": identifiant}}

    def propriete(self, i, cle):
        return self.arbre.get(i, {}).get(cle)

    def parent(self, i):
        return self.arbre.get(i, {}).get("parent")

    def appareils(self, famille):
        return [i for i in self.arbre if i.startswith(famille + "\\")]


ARBRE = {
    "SWD\\MMDEVAPI\\ecran": {"conteneur": "e", "parent": "HDAUDIO\\X"}, "HDAUDIO\\X": {},
    "SWD\\MMDEVAPI\\razer": {"conteneur": "r", "parent": "USB\\VID_1532&PID_0555&MI_00\\7"},
    "USB\\VID_1532&PID_0555&MI_00\\7": {"nom_usb": "Razer 2.4"},
    "SWD\\MMDEVAPI\\autre": {"conteneur": "a", "parent": "USB\\VID_1234&PID_5678&MI_00\\7"},
    "USB\\VID_1234&PID_5678&MI_00\\7": {"nom_usb": "Autre casque"},
    "SWD\\MMDEVAPI\\bt": {"conteneur": "b", "parent": "BTHENUM\\{A2DP}\\1"},
    "BTHENUM\\{A2DP}\\1": {"conteneur": "b", "parent": "BTH\\RADIO\\1", "nom": "Casque de Camille", "materiel": ["BTHENUM\\{x}_VID&0002054c_PID&0d58"]},
    "BTH\\RADIO\\1": {"parent": "USB\\VID_0A12&PID_0001\\9"},  # clé Bluetooth USB : jamais prise pour un casque
    "USB\\VID_0A12&PID_0001\\9": {"nom_usb": "Clé Bluetooth"},
    "SWD\\MMDEVAPI\\micro-autre": {"conteneur": "a"}, "SWD\\MMDEVAPI\\micro-razer": {"conteneur": "r"},
    "BTHENUM\\{HFP}\\1": {"conteneur": "b", "batterie": 70, "connecte": True},
    "BTHENUM\\{HFP}\\2": {"conteneur": "z", "batterie": 5, "connecte": True},
}


class CasquesTest(unittest.TestCase):
    def trouver(self, *sorties, defaut=True, micros=()):
        return casques.trouver(lambda: (defaut, sorties), WindowsFaux(ARBRE), lambda: micros)

    def test_plusieurs_casques_celui_de_la_sortie(self):
        micros = ("micro-razer", "micro-autre")
        self.assertEqual(self.trouver("autre", "razer", micros=micros).ids, (0x1234, 0x5678))  # inconnu, mais utilisé
        self.assertEqual(self.trouver("razer", "autre", micros=micros).ids, (0x1532, 0x0555))
        self.assertEqual(self.trouver("autre", "razer", micros=("micro-razer",)).ids, (0x1532, 0x0555))  # enceinte
        self.assertEqual(self.trouver("bt", "razer", "autre", micros=micros).conteneur, "b")

    def test_cle_bluetooth_jamais_prise_pour_un_casque(self):
        c = self.trouver("bt")
        self.assertEqual((c.ids, c.conteneur, c.nom), (None, "b", "Casque de Camille"))

    def test_sortie_par_defaut_d_abord(self):
        self.assertEqual(self.trouver("razer", "bt").ids, (0x1532, 0x0555))
        self.assertEqual(self.trouver("bt", "razer").conteneur, "b")
        self.assertEqual(self.trouver("autre", "razer").ids, (0x1532, 0x0555))  # enceintes USB par défaut
        inconnu = self.trouver("autre", "ecran")
        self.assertEqual((inconnu.nom, inconnu.connu), ("Autre casque", False))

    def test_casque_branche_a_cote_d_un_ecran(self):
        self.assertEqual(self.trouver("ecran", "autre", "razer").ids, (0x1532, 0x0555))
        self.assertIsNone(self.trouver("ecran", "autre"))
        self.assertIsNone(self.trouver(defaut=False))

    def test_modele_absent_rien_n_est_lu(self):
        self.assertIsNone(casques.lire(AUTRE))

    def test_bluetooth(self):
        w = WindowsFaux(ARBRE)
        self.assertEqual(bluetooth.lire("b", w), Mesure(70, None))
        self.assertIsNone(bluetooth.lire("rien", w))
        eteint = WindowsFaux({**ARBRE, "BTHENUM\\{HFP}\\1": {"conteneur": "b", "batterie": 70, "connecte": False}})
        self.assertIsNone(bluetooth.lire("b", eteint))
        double = WindowsFaux({**ARBRE, "BTHLE\\DEV\\1": {"conteneur": "b", "batterie": 12, "connecte": False}})
        self.assertEqual(bluetooth.lire("b", double), Mesure(70, None))

    def test_rapport_sans_donnee_personnelle(self):
        w = WindowsFaux(ARBRE)
        self.assertEqual(casques.rapport(self.trouver("autre"), w), "Casque : Autre casque\nIdentifiant USB : 1234:5678")
        self.assertEqual(casques.rapport(self.trouver("bt"), w), "Casque Bluetooth\nIdentifiant : 054C:0D58")
        self.assertIn("1234:5678", casques.rapports([RAZER, AUTRE], w))
        self.assertEqual(casques.rapports([]), "Aucun casque USB ou Bluetooth trouvé")


def avec_modele(ids, teste=False, methode="essai", modeles=None):
    """Ajoute un modèle à la liste, avec une fausse méthode de lecture."""
    faux = type("Methode", (), {"MODELES": {ids} if modeles is None else modeles, "lire": staticmethod(lambda i: Mesure(42))})
    return (unittest.mock.patch.object(catalogue, "liste", lambda: {**LISTE, ids: Modele("Autre", methode, teste)}),
            unittest.mock.patch.dict(casques.METHODES, {"essai": faux}))


LISTE = catalogue.lire(catalogue.FICHIER, sur=True)


class CatalogueTest(unittest.TestCase):
    def ecrire(self, texte):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        f = Path(t.name) / "casques.json"
        f.write_text(texte, "utf-8")
        return f

    def test_liste_livree(self):
        brut = json.loads(catalogue.FICHIER.read_text("utf-8"))
        self.assertEqual(len(LISTE), len(brut["casques"]))  # ni doublon, ni entrée refusée
        for x in brut["casques"]:
            self.assertTrue(x["source"] and set(x["source"]) <= set(brut["sources"]), x)
            self.assertIn(x["methode"], ("razer", "headsetcontrol", "aucune"))
        self.assertEqual([ids for ids, m in LISTE.items() if m.teste], [(0x1532, 0x0555)])
        self.assertEqual({ids for ids, m in LISTE.items() if m.methode == "razer"}, razer.MODELES)
        self.assertEqual(LISTE[0x1532, 0x1014].methode, "aucune")  # sa lecture change le mode de la clé USB

    def test_ajout_sans_modifier_onde(self):
        f = self.ecrire('{"casques": [{"usb": "1234:5678", "nom": "Mon casque", "methode": "headsetcontrol", "teste": true},'
                        '{"usb": "12:5678", "nom": "x"}, {"nom": "x"}, 3, {"usb": "1234:9999", "nom": ""},'
                        '{"usb": "1532:0555", "nom": "Remplacé", "methode": "aucune"}]}')
        with self.assertLogs(level="WARNING"):
            ajout = catalogue.lire(f)
        tout = catalogue.assembler(LISTE, ajout)
        self.assertEqual(tout[0x1234, 0x5678], Modele("Mon casque", "headsetcontrol", False))  # jamais « testé »
        self.assertEqual(tout[0x1532, 0x0555], LISTE[0x1532, 0x0555])
        self.assertEqual(len(tout), len(LISTE) + 1)

    def test_fichier_absent_ou_abime(self):
        self.assertEqual(catalogue.lire(Path("nulle-part.json")), {})
        for texte in ("{", "[]", '{"casques": 3}', '{"casques": null}'):
            with contextlib.suppress(AssertionError), self.assertLogs():
                self.assertEqual(catalogue.lire(self.ecrire(texte)), {})

    def test_la_liste_ne_peut_pas_etendre_une_methode(self):
        with avec_modele(AUTRE.ids, methode="razer")[0]:  # commandes du BlackShark demandées pour un autre modèle
            self.assertEqual((AUTRE.connu, AUTRE.lisible), (True, False))
            self.assertIsNone(casques.lire(AUTRE))

    def test_page(self):
        lus = [m["nom"] for m in casques.pris_en_charge() if m["lisible"]]
        self.assertEqual(lus[0], "Casques Bluetooth qui donnent leur batterie à Windows")
        self.assertIn("Razer BlackShark V2 Pro (2023)", lus)
        self.assertIn("SteelSeries Arctis 9", lus)
        for m in casques.pris_en_charge():
            if "Jabra" in m["nom"] or "Poly" in m["nom"] or m["nom"] == "Corsair HS80 Max Wireless":
                self.assertFalse(m["lisible"])
                self.assertIn("Désactivé", m["note"])


ARCTIS = Casque("USB:1038:12AD", "SteelSeries Arctis 7 (2019)", ids=(0x1038, 0x12AD))
SORTIE_HC = ("Found 1 supported device(s):\r\n SteelSeries Arctis (7/Pro) (Nom) [0x1038:0x12ad]\r\nBattery:\r\n"
             "\tStatus: {}\r\n\tLevel: {}%\r\n")  # d'après outputStandard, output.cpp


class HeadsetControlTest(unittest.TestCase):
    """Rien n'est téléchargé ici, et le vrai programme n'est jamais lancé."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.programme, self.lances = b"faux programme" * 100, []
        for nom, valeur in {"FICHIER": Path(t.name) / "headsetcontrol" / "h.exe", "TAILLE": len(self.programme),
                            "EMPREINTE": hashlib.sha256(self.programme).hexdigest()}.items():
            p = unittest.mock.patch.object(headsetcontrol, nom, valeur)
            p.start()
            self.addCleanup(p.stop)
        self.dossier = headsetcontrol.FICHIER.parent

    def telecharger(self, contenu=None, **k):
        def ouvrir(adresse, timeout):
            self.assertEqual(adresse, "https://github.com/Sapd/HeadsetControl/releases/download/4.4.0/"
                                      "headsetcontrol-windows-x86_64.exe")
            return io.BytesIO(self.programme if contenu is None else contenu)
        headsetcontrol.telecharger(ouvrir, **k)

    def lancer(self, args, **k):
        self.lances.append(args[1:])
        return subprocess.CompletedProcess(args, 0, SORTIE_HC.format("BATTERY_AVAILABLE", 64).encode(), b"")

    def test_bon_fichier(self):
        self.telecharger()
        self.assertTrue(headsetcontrol.installe())
        self.assertEqual(headsetcontrol.lire(ARCTIS.ids, self.lancer), Mesure(64))
        self.assertEqual(self.lances, [["-d", "1038:12ad", "-b"]])  # la batterie de ce modèle, rien d'autre
        headsetcontrol.supprimer()
        self.assertFalse(self.dossier.exists())
        headsetcontrol.supprimer()

    def test_mauvais_fichier_supprime(self):
        for contenu in (b"", b"x" * len(self.programme), self.programme[:-1], self.programme + b"x"):
            with self.assertRaises(headsetcontrol.ProgrammeRefuse):
                self.telecharger(contenu)
            self.assertEqual(list(self.dossier.iterdir()), [])

    def test_modifie_apres_coup(self):
        self.telecharger()
        headsetcontrol.FICHIER.write_bytes(b"autre")
        with self.assertRaises(headsetcontrol.ProgrammeRefuse):
            headsetcontrol.lire(ARCTIS.ids, self.lancer)
        self.assertEqual((self.lances, headsetcontrol.installe()), ([], False))

    def test_sans_internet(self):
        for e in (urllib.error.URLError("pas de réseau"), TimeoutError(), http.client.IncompleteRead(b"")):
            with self.assertRaises(headsetcontrol.ProgrammeRefuse) as r:
                headsetcontrol.telecharger(unittest.mock.Mock(side_effect=e))
            self.assertIn("connexion", str(r.exception))
        with self.assertRaises(headsetcontrol.ProgrammeRefuse):
            self.telecharger(duree=-1)
        self.assertEqual(list(self.dossier.iterdir()), [])

    def test_jamais_le_razer_ni_les_exclus(self):
        self.telecharger()
        ids = [(0x1532, 0x0555), (0x1532, 0x1014), (0x1B1C, 0x2A08), (0x1B1C, 0x2A02), (0x1B1C, 0x0A97), (0x0B0E, 0x2E50), (0x047F, 0x02EE), AUTRE.ids]
        for i in ids:
            with self.assertRaises(ValueError):
                headsetcontrol.lire(i, self.lancer)
        # Même si la liste le demandait :
        with unittest.mock.patch.object(catalogue, "liste", lambda: {i: Modele("x", "headsetcontrol") for i in ids}):
            self.assertEqual([casques.methode(i) for i in ids], [None] * len(ids))
        self.assertIs(casques.methode((0x1532, 0x0555)), razer)
        self.assertFalse([i for i in headsetcontrol.MODELES if i[0] == 0x1532])
        self.assertEqual(self.lances, [])

    def test_comprendre(self):
        def lire(etat, niveau):
            return headsetcontrol.comprendre(SORTIE_HC.format(etat, niveau), ARCTIS.ids)
        self.assertEqual(lire("BATTERY_CHARGING", 100), Mesure(100, True))
        self.assertIsNone(lire("BATTERY_UNAVAILABLE", 50))
        self.assertIsNone(lire("BATTERY_AVAILABLE", 101))
        self.assertIsNone(lire("BATTERY_AVAILABLE", -1))
        self.assertIsNone(headsetcontrol.comprendre(SORTIE_HC.format("BATTERY_AVAILABLE", 50), (0x1038, 0x1260)))  # autre casque
        self.assertIsNone(headsetcontrol.comprendre("No supported device found", ARCTIS.ids))


class AlertesTest(unittest.TestCase):
    def suite(self, a, *niveaux):
        return [a.examiner(n if isinstance(n, Mesure) else Mesure(n, False))[0] for n in niveaux]

    def test_deux_lectures_et_une_seule_fois(self):
        a = Alertes(SEUILS)
        self.assertEqual(self.suite(a, 21, 20, 20, 19, 11, 10, 9, 5, 5, 4),
                         [None, None, 20, None, None, None, 10, None, 5, None])

    def test_une_lecture_basse_isolee_n_alerte_pas(self):
        self.assertEqual(self.suite(Alertes(SEUILS), 60, 3, 60, 60), [None] * 4)

    def test_plusieurs_seuils_d_un_coup(self):
        a = Alertes(SEUILS)
        self.assertEqual(self.suite(a, 4, 4, 4), [None, 5, None])
        self.assertEqual(a.faits, {20, 10, 5})

    def test_pas_pendant_la_charge_ni_juste_apres(self):
        a, c = Alertes(SEUILS), Mesure(4, True)
        self.assertEqual(self.suite(a, c, c, c, 4, 4), [None, None, None, None, 5])

    def test_rearme_apres_recharge(self):
        a = Alertes(SEUILS)
        self.suite(a, 20, 20)
        self.assertEqual(self.suite(a, Mesure(21, True), Mesure(22, True), 21, 20, 20), [None] * 4 + [20])

    def test_recharge_casque_eteint(self):
        a = Alertes(SEUILS)
        self.suite(a, 20, 20, 10, 10, 8, 8)
        a = Alertes(SEUILS, a.memoire())
        self.assertEqual(self.suite(a, 14, 14, 12, 10, 10, 9), [None] * 4 + [10, None])

    def test_une_seule_alerte_apres_recharge_partielle(self):
        a = Alertes(SEUILS)
        self.suite(a, 20, 20, 10, 10, Mesure(13, True), Mesure(15, True))
        self.assertEqual(self.suite(a, 15, 10, 10, 11, 11, 10, 10, 12, 11, 10), [None, None, 10] + [None] * 7)

    def test_petit_ecart_de_mesure_ne_rearme_pas(self):
        a = Alertes(SEUILS)
        self.suite(a, 20, 20)
        self.assertEqual(self.suite(a, 22, 22, 20, 20), [None] * 4)
        self.assertEqual(self.suite(a, 80, 20, 20, 20), [None] * 4)  # une lecture haute isolée non plus

    def test_bluetooth_qui_remonte(self):
        b = lambda n: Mesure(n, None)
        self.assertEqual(self.suite(Alertes(SEUILS), b(8), b(9), b(10), b(10)), [None, None, None, 10])

    def test_seuil_coupe(self):
        s = [{"v": 20, "actif": False}, *SEUILS[1:]]
        self.assertEqual(self.suite(Alertes(s), 15, 15, 10, 10), [None, None, None, 10])

    def test_reglage_controle(self):
        bon = {"seuils": SEUILS, "son": False, "position": "bas-centre", "ecran": "E2", "duree": 5, "duree_grave": 0}
        self.assertEqual(verifier(bon), bon)
        ancien = verifier({"seuils": SEUILS, "son": True})  # fichier de la 0.10
        self.assertEqual((ancien["son"], ancien["position"], ancien["ecran"]), (True, "haut-droite", None))
        self.assertEqual((ancien["duree"], ancien["duree_grave"]), (10, 10))  # fichier d'avant la 0.45
        for faux in ({"position": "milieu"}, {"ecran": 3}, {"duree": 7}, {"duree_grave": None}, {"duree": True}):
            with self.assertRaises(ValueError):
                verifier({**bon, **faux})
        for v in ([20, 20, 5], [5, 10, 20], [96, 10, 5], [20, 10, 0], [20, 10, None], [20, 10.5, 5]):
            with self.assertRaises(ValueError):
                verifier({"seuils": [{"v": x, "actif": True} for x in v], "son": False})


class SurveillanceTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.fichier = Path(t.name) / "batterie.json"
        self.casque, self.mesure = RAZER, Mesure(50, False)
        self.t, self.lectures, self.alertes, self.textes = 1000, [], [], []
        self.pendant = lambda: None  # ce qui arrive pendant une lecture
        self.branche, self.synapse, self.activations, self.reveille = True, False, [], True
        self.s = self.creer()

    def creer(self):
        def lire(c):
            self.lectures.append(self.t)
            self.pendant()
            if isinstance(self.mesure, Exception):
                raise self.mesure
            return self.mesure
        return Surveillance(self.fichier, afficher=self.textes.append, alerter=lambda *a: self.alertes.append(a),
                            trouver=lambda: self.casque, lire=lire, activer=self.activer,
                            branche=lambda c: self.branche, synapse=lambda: self.synapse, horloge=lambda: self.t, maintenant=lambda: 1_800_000_000 + self.t)

    def activer(self, casque, engager):
        """Faux casque : comme razer.activer, après deux lectures encore sans réponse."""
        if engager():
            self.activations.append(self.t)
            if self.reveille:
                self.mesure = Mesure(50, False)
        return self.mesure

    def activation(self):
        return self.s.etat()["activation"]

    def muet(self, accord=True, reveille=True):
        self.mesure, self.reveille = None, reveille
        self.passer(20)
        if accord:
            self.s.choisir_activation(RAZER.cle, True)
            self.passer(5)

    def test_activation_proposee_puis_acceptee_et_retenue(self):
        self.mesure = None
        self.passer(10)
        self.assertFalse(self.activation()["proposer"])  # pas avant trois essais
        self.passer(600)
        self.assertEqual((self.activation()["proposer"], self.activations), (True, []))
        e = self.s.choisir_activation(RAZER.cle, True)
        self.assertTrue(e["activation"]["voulue"] and not e["activation"]["proposer"])
        self.passer(5)
        self.assertEqual((len(self.activations), self.s.etat()["niveau"]), (1, 50))
        self.s = self.creer()  # accord retenu
        self.assertEqual(self.s._voulues, {RAZER.cle: True})

    def test_rien_n_est_envoye_si_le_casque_repond(self):
        self.muet()
        self.passer(3600)
        self.assertEqual(len(self.activations), 1)
        self.s = self.creer()
        self.passer(3600)
        self.assertEqual(len(self.activations), 1)

    def test_retrait(self):
        self.muet(reveille=False)
        self.s.choisir_activation(RAZER.cle, False)
        self.s = self.creer()
        self.passer(900)
        self.assertEqual((len(self.activations), self.activation()["proposer"]), (1, True))

    def test_une_seule_fois_par_lancement(self):
        self.muet(reveille=False)
        for _ in range(20):
            self.passer(180)
            self.s.actualiser()  # « Lire maintenant » n'y change rien
            self.s.choisir_activation(RAZER.cle, False)
            self.s.choisir_activation(RAZER.cle, True)  # ni retirer puis accepter
        self.assertEqual(len(self.activations), 1)
        self.assertRegex(self.activation()["sans_reponse"], r"^\d\d:\d\d$")

    def test_cinq_minutes_meme_en_relancant_onde(self):
        self.muet(reveille=False)
        for _ in range(40):
            self.s = self.creer()
            self.passer(30)
        self.assertGreater(len(self.activations), 2)
        self.assertGreaterEqual(min(b - a for a, b in zip(self.activations, self.activations[1:])), 300)

    def test_cle_rebranchee(self):
        self.muet(reveille=False)
        self.passer(400)
        self.casque = None  # autre sortie choisie dans Windows, clé toujours là
        self.passer(10)
        self.casque = RAZER
        self.passer(60)
        self.assertEqual(len(self.activations), 1)
        self.casque, self.branche = None, False
        self.passer(10)
        self.casque, self.branche = RAZER, True
        self.passer(60)
        self.assertEqual(len(self.activations), 2)

    def test_casque_rallume(self):
        self.muet()
        self.passer(600)
        self.mesure, self.reveille = None, True  # éteint : il oublie le mode
        self.passer(900)
        self.assertEqual(len(self.activations), 1)
        self.s.annoncer(RAZER)  # rallumé : il envoie quelque chose de lui-même
        self.passer(10)
        self.assertEqual((len(self.activations), self.s.etat()["niveau"]), (2, 50))

    def test_casque_eteint_et_rallume_entre_deux_lectures(self):
        self.muet()
        self.passer(600)
        self.mesure = None
        self.s.annoncer(RAZER)
        self.passer(300)
        self.assertEqual((len(self.activations), self.s.etat()["niveau"]), (2, 50))

    def test_casque_qui_parle_sans_repondre_jamais_en_boucle(self):
        self.muet(reveille=False)
        for _ in range(720):
            self.s.annoncer(RAZER)
            self.passer(5)
        ecarts = [b - a for a, b in zip(self.activations, self.activations[1:])]
        self.assertTrue(ecarts)
        self.assertGreaterEqual(min(ecarts), 300)

    def test_casque_eteint_pas_active_pour_rien(self):
        self.passer(60)
        self.s.choisir_activation(RAZER.cle, True)
        self.passer(60)
        self.mesure, self.reveille = None, False
        self.passer(900)
        self.assertEqual(self.activations, [])  # éteint, sans doute
        self.s.actualiser()  # « Lire maintenant »
        self.passer(5)
        self.assertEqual(len(self.activations), 1)

    def test_synapse_ouvert(self):
        self.synapse = True
        self.muet()
        self.passer(900)
        a = self.activation()
        self.assertEqual((self.activations, a["synapse"], a["proposer"]), ([], True, False))
        self.synapse = False
        self.passer(35)
        self.assertEqual(len(self.activations), 1)

    def test_synapse_ouvert_ou_accord_retire_au_dernier_moment(self):
        self.muet(accord=False)
        self.s.choisir_activation(RAZER.cle, True)
        self.s._synapse = iter([False, True] + [True] * 99).__next__
        self.passer(60)
        self.assertEqual(self.activations, [])
        self.s._synapse = lambda: False
        self.s.choisir_activation(RAZER.cle, False)
        self.assertFalse(self.s._engager(RAZER))

    def test_pas_d_envoi_sans_trace_ni_avec_une_horloge_reculee(self):
        self.muet(accord=False)
        self.s.choisir_activation(RAZER.cle, True)
        with unittest.mock.patch("onde.batterie.surveillance.reglages.ecrire", side_effect=PermissionError("pris")):
            self.passer(60)
        self.assertEqual(self.activations, [])
        self.s._activee = 9e12
        self.assertFalse(self.s._engager(RAZER))
        self.s._activee = 0
        self.assertTrue(self.s._engager(RAZER))

    def test_activation_autre_modele_ou_panne(self):
        self.essayer_modele(teste=True)
        self.assertIsNone(self.activation())
        with self.assertRaises(ValueError):
            self.s.choisir_activation(AUTRE.cle, True)
        self.casque, self.mesure = RAZER, OSError("clé retirée")
        self.passer(60)
        self.assertFalse(self.activation()["proposer"])  # une panne n'est pas un silence
        for faux in ([], 3, {RAZER.cle: "oui"}, {RAZER.cle: 1}):
            self.fichier.write_text(json.dumps({"activations": faux, "activee": "x"}))
            self.assertEqual((self.creer()._voulues, self.creer()._activee), ({}, 0))

    def test_dernier_niveau_connu_au_lancement(self):
        self.mesure = Mesure(8, True)
        self.passer(60)
        self.mesure, n = None, len(self.lectures)
        self.s = self.creer()
        self.passer(5)
        e = self.s.etat()
        self.assertEqual((e["etat"], e["niveau"], e["charge"], e["ancien"]["niveau"]), ("lecture", None, None, 8))
        self.assertRegex(self.textes[-1], r"^Onde\nRazer : 8 %, lu à \d\d:\d\d$")  # jamais « en charge »
        self.passer(5)
        self.assertEqual(self.s.etat()["etat"], "lecture")
        self.passer(5)  # troisième lecture sans réponse
        self.assertEqual((self.s.etat()["etat"], self.s.etat()["ancien"], len(self.lectures) - n), ("echec", None, 3))
        self.passer(45)  # de nouveaux essais tout seuls, toutes les 5 s pendant la première minute
        self.assertEqual({b - a for a, b in zip(self.lectures[n:], self.lectures[n + 1:])}, {5})
        self.passer(35); n = len(self.lectures) - 4
        self.passer(300)  # puis toutes les 30 s, jusqu'à la réponse
        self.assertEqual(len(self.lectures) - n, 14)
        self.assertEqual({b - a for a, b in zip(self.lectures[n + 2:], self.lectures[n + 3:])}, {30})
        self.mesure = Mesure(50, False)
        self.passer(30)
        self.assertEqual((self.s.etat()["niveau"], self.s.etat()["ancien"], self.alertes), (50, None, []))

    def test_dernier_niveau_ni_vieux_ni_d_un_autre_casque(self):
        self.passer(60)
        self.mesure = None
        for ecart, attendu in ((11 * 3600, True), (13 * 3600, False), (-3600, False)):
            t, self.t = self.t, self.t + ecart
            self.s = self.creer()
            self.s.tour()
            self.assertEqual(bool(self.s.etat()["ancien"]), attendu, ecart)
            self.t = t
        self.assertEqual(self.textes[-1], "Onde\nRazer : lecture en cours…")
        d = json.loads(self.fichier.read_text("utf-8"))
        for faux in ({"autre": {"niveau": 5, "lu": 0}}, {RAZER.cle: {"niveau": 500, "lu": 0}}, {RAZER.cle: 3}, []):
            self.fichier.write_text(json.dumps({**d, "derniers": faux}))
            self.s = self.creer()
            self.s.tour()
            self.assertIsNone(self.s.etat()["ancien"])

    def passer(self, secondes):
        for _ in range(0, secondes, 5):
            self.s.tour()
            self.t += 5

    def test_cadence(self):
        self.passer(1200)
        ecarts = [b - a for a, b in zip(self.lectures, self.lectures[1:])]
        self.assertEqual(ecarts[0], 30)
        self.assertTrue(all(120 <= e <= 300 for e in ecarts[1:]))
        self.assertEqual(self.textes[-1], "Onde\nRazer : 50 %")

    def test_alerte_confirmee_puis_jamais_repetee_meme_apres_redemarrage(self):
        self.mesure = Mesure(9, False)
        self.passer(40)
        self.assertEqual(self.alertes, [])
        self.passer(60)
        self.assertEqual([a[:3] for a in self.alertes], [("Razer", 9, False)])
        self.s = self.creer()
        self.passer(900)
        self.assertEqual(len(self.alertes), 1)

    def test_alerte_renforcee_et_son(self):
        self.s.regler({"seuils": SEUILS, "son": True})
        self.mesure = Mesure(10, False)
        self.passer(120)
        self.mesure = Mesure(5, False)
        self.passer(600)
        self.assertEqual([(a[1], a[2], a[3]["son"]) for a in self.alertes], [(10, False, True), (5, True, True)])

    def test_essai_avec_la_position_choisie(self):
        self.s.regler({"seuils": SEUILS, "son": False, "position": "bas-gauche", "ecran": None})
        self.passer(5)
        self.s.essayer(False)
        self.s.essayer(True)
        self.assertEqual([(a[0], a[1], a[2], a[3]["position"], a[4]) for a in self.alertes],
                         [("Razer", 10, False, "bas-gauche", True), ("Razer", 5, True, "bas-gauche", True)])

    def test_charge_annoncee_affichee_tout_de_suite(self):
        self.mesure = Mesure(72, True)
        self.passer(60)  # après la relecture des 30 s
        self.assertIn("72 %, en charge", self.textes[-1])
        n = len(self.lectures)
        self.s.annoncer(RAZER, charge=False)
        self.assertFalse(self.s.etat()["charge"])
        self.assertNotIn("en charge", self.textes[-1])  # icône
        self.assertEqual(len(self.lectures), n)  # avant toute nouvelle lecture
        self.mesure = Mesure(71, False)
        self.passer(5)
        self.assertEqual((len(self.lectures), self.s.etat()["niveau"]), (n + 1, 71))  # niveau relu aussitôt
        self.s.annoncer(RAZER, charge=False)  # répétée : rien à relire
        self.passer(20)
        self.assertEqual(len(self.lectures), n + 1)

    def test_annonce_pendant_une_lecture_ratee(self):
        self.mesure = None
        self.passer(5)
        self.pendant = lambda: self.s.annoncer(RAZER, niveau=50)  # le casque s'allume pendant cette lecture
        self.s.actualiser()
        self.passer(5)
        self.assertEqual(self.s.etat()["etat"], "lecture")
        self.pendant, self.mesure = lambda: None, Mesure(50, False)
        self.passer(5)
        self.assertEqual(self.s.etat()["niveau"], 50)

    def test_bouton_muet_du_casque_ne_declenche_rien(self):
        """Micro coupé ou remis avec le bouton du casque : aucune lecture ni activation de plus, donc rien n'est envoyé."""
        self.passer(60)
        self.s.choisir_activation(RAZER.cle, True)
        self.passer(5)
        attendu = None
        for bouton in (False, True):
            debut, n = self.t, len(self.lectures)
            for _ in range(8):
                if bouton:
                    self.s.annoncer(RAZER)  # ce que razer.ecouter dit d'un message sans niveau ni charge
                self.passer(5)
            faites = [t - debut for t in self.lectures[n:]]
            attendu = faites if attendu is None else attendu
        self.assertEqual((faites, self.activations), ([], []))

    def test_niveau_annonce(self):
        self.passer(60)
        n = len(self.lectures)
        self.s.annoncer(RAZER, niveau=49)
        self.assertEqual(self.s.etat()["niveau"], 49)
        self.s.annoncer(RAZER, niveau=4)  # faux, pendant le contact du câble
        self.assertEqual(self.s.etat()["niveau"], 49)
        self.passer(5)
        self.assertEqual((len(self.lectures), self.s.etat()["niveau"]), (n + 1, 50))

    def test_annonce_pendant_l_allumage(self):
        self.casque = None
        self.passer(5)
        self.casque = RAZER
        self.passer(5)
        n = len(self.lectures)
        self.s.annoncer(RAZER, niveau=50)
        self.s.tour()
        self.assertEqual(len(self.lectures), n)  # on attend les 10 s
        self.passer(10)
        self.assertEqual(len(self.lectures), n + 1)

    def test_charge_annoncee_gardee_si_la_relecture_ne_la_donne_pas(self):
        self.mesure = Mesure(15, False)
        self.passer(5)
        self.s.annoncer(RAZER, charge=True)
        self.mesure = Mesure(15, charge_ratee=True)
        self.passer(60)
        self.assertIn("en charge", self.textes[-1])
        self.assertEqual(self.alertes, [])

    def test_annonce_d_un_autre_casque_ignoree(self):
        self.passer(5)
        self.s.annoncer(Casque("usb:9:9", "Autre", ids=(9, 9)), charge=True)
        self.assertFalse(self.s.etat()["charge"])

    def test_annonce_pendant_une_lecture(self):
        self.passer(5)
        self.pendant = lambda: self.s.annoncer(RAZER, charge=True)
        self.s.actualiser()
        self.passer(5)
        self.assertTrue(self.s.etat()["charge"])  # l'annonce est plus récente que la réponse

    def test_cable_qui_bouge_sans_fausse_alerte_ni_rafale(self):
        self.mesure = Mesure(25, False)
        self.passer(400)
        n = len(self.lectures)
        for k in range(30):
            self.s.annoncer(RAZER, charge=k % 2 == 0)
            self.s.annoncer(RAZER, niveau=4 if k % 2 else 25)  # niveau faux pendant le contact
            self.s.tour()
            self.t += 1
        self.assertEqual(self.alertes, [])
        self.assertLessEqual(len(self.lectures) - n, 11)

    def test_casque_eteint_puis_rallume(self):
        self.passer(300)
        self.mesure = None
        self.passer(300)
        e = self.s.etat()
        self.assertEqual((e["etat"], e["niveau"]), ("echec", None))
        self.assertEqual(self.textes[-1], "Onde\nRazer : Batterie inconnue")
        self.mesure = Mesure(3, False)  # première valeur fausse à l'allumage
        n = len(self.lectures)
        while len(self.lectures) == n:
            self.passer(5)
        self.mesure = Mesure(60, False)
        self.passer(900)
        self.assertEqual(self.alertes, [])

    def test_panne_de_lecture_et_de_recherche(self):
        self.mesure = OSError("débranché")
        self.passer(60)
        self.assertEqual(self.s.etat()["etat"], "echec")

    def test_charge_sans_reponse_pas_d_alerte(self):
        self.mesure = Mesure(9, True)
        self.passer(300)
        self.mesure = Mesure(9, charge_ratee=True)
        self.passer(300)
        self.assertEqual((self.alertes, self.s.etat()["niveau"]), ([], 9))
        n = len(self.lectures)
        self.passer(900)
        self.assertLessEqual(len(self.lectures) - n, 6)  # pas une demande toutes les 30 s sans fin

    def test_recherche_du_casque_en_panne(self):
        self.passer(60)
        trouver, self.s._trouver = self.s._trouver, lambda: 1 / 0
        for _ in range(4):
            with self.assertRaises(ZeroDivisionError):
                self.s.tour()
        self.assertEqual((self.s.etat()["etat"], self.s.etat()["niveau"]), ("echec", None))
        self.s._trouver = trouver
        self.passer(20)
        self.assertEqual(self.s.etat()["etat"], "ok")
        self.s._trouver = lambda: 1 / 0
        for _ in range(4):
            with self.assertRaises(ZeroDivisionError):
                self.s.tour()
        self.s._trouver = lambda: None
        self.s.tour()
        self.assertEqual(self.s.etat()["etat"], "aucun")

    def test_ecriture_impossible_dite_a_la_page(self):
        with unittest.mock.patch("onde.batterie.surveillance.reglages.ecrire", side_effect=PermissionError("pris")):
            with self.assertRaises(PermissionError):
                self.s.regler({"seuils": SEUILS, "son": True})

    def test_fichier_verrouille_au_lancement(self):
        self.s.regler({"seuils": SEUILS, "son": True})
        with unittest.mock.patch("onde.batterie.surveillance.reglages.lire", side_effect=PermissionError("pris")):
            self.s = self.creer()
            self.mesure = Mesure(9, False)
            self.passer(60)
            with self.assertRaises(OSError):
                self.s.regler({"seuils": SEUILS, "son": False})
        self.passer(5)
        self.assertTrue(self.s.etat()["son"])

    def test_casque_remplace_debranche_inconnu(self):
        self.passer(60)
        self.casque = AUTRE
        n = len(self.lectures)
        self.passer(600)
        self.assertEqual((self.s.etat()["etat"], self.s.etat()["niveau"]), ("inconnu", None))
        self.assertEqual(self.textes[-1], "Onde\nAutre : Batterie inconnue")
        self.casque = None
        self.passer(20)
        self.assertEqual(self.s.etat()["etat"], "aucun")
        self.assertEqual(len(self.lectures), n)
        self.casque, debut = RAZER, self.t
        self.passer(60)
        self.assertGreaterEqual(self.lectures[n] - debut, 10)

    def essayer_modele(self, **k):
        for p in avec_modele(AUTRE.ids, **k):
            p.start()
            self.addCleanup(p.stop)
        self.casque = AUTRE
        self.passer(30)

    def test_modele_non_teste_attend_l_accord(self):
        self.essayer_modele()
        self.s.actualiser()
        self.passer(600)
        self.assertEqual((self.s.etat()["etat"], self.lectures), ("accord", []))
        self.assertEqual(self.textes[-1], "Onde\nAutre : accord demandé pour lire la batterie")
        e = self.s.autoriser(AUTRE.cle, False)
        self.passer(600)
        self.assertEqual((e["etat"], e["refuse"], self.lectures), ("accord", True, []))
        self.s = self.creer()  # refus gardé
        self.passer(60)
        self.assertEqual((self.s.etat()["refuse"], self.lectures), (True, []))
        self.assertEqual(self.s.autoriser(AUTRE.cle, True)["etat"], "lecture")
        self.passer(5)
        self.assertEqual((self.s.etat()["etat"], len(self.lectures)), ("ok", 1))
        self.s = self.creer()  # accord gardé
        self.passer(5)
        self.assertEqual(len(self.lectures), 2)

    def test_accord_pour_ce_casque_seulement(self):
        self.essayer_modele()
        for cle in (RAZER.cle, "usb:9:9", None):
            with self.assertRaises(ValueError):
                self.s.autoriser(cle, True)
        for faux in (1, "oui", None):
            self.assertEqual(self.s.autoriser(AUTRE.cle, faux)["etat"], "accord")
        with unittest.mock.patch("onde.batterie.surveillance.reglages.ecrire", side_effect=PermissionError("pris")):
            with self.assertRaises(PermissionError):
                self.s.autoriser(AUTRE.cle, True)
        self.passer(60)
        self.assertEqual(self.lectures, [])

    def test_accord_illisible_au_lancement(self):
        self.essayer_modele()
        self.s.autoriser(AUTRE.cle, True)
        with unittest.mock.patch("onde.batterie.surveillance.reglages.lire", side_effect=PermissionError("pris")):
            self.s = self.creer()
            self.passer(60)
            self.assertEqual((self.s.etat()["etat"], self.lectures), ("accord", []))
        self.passer(10)
        self.assertEqual(self.s.etat()["etat"], "ok")

    def test_modele_teste_ou_sans_methode(self):
        self.essayer_modele(teste=True)
        self.assertEqual((self.s.etat()["etat"], len(self.lectures)), ("ok", 1))
        self.casque = Casque("usb:0B0E:2E50", "Casque Jabra", ids=(0x0B0E, 0x2E50))
        self.passer(300)
        self.assertEqual((self.s.etat()["etat"], self.s.etat()["usb"], len(self.lectures)), ("illisible", "0B0E:2E50", 1))
        self.assertIn("numéro de série", self.s.etat()["note"])

    def headsetcontrol(self, *echecs):
        """Faux programme : telecharger() échoue avec chaque raison de echecs, puis réussit."""
        self.present, self.telechargements, raisons = False, 0, list(echecs)

        def telecharger():
            self.telechargements += 1
            if raisons:
                raise raisons.pop(0)
            self.present = True

        def supprimer():
            self.present = False
        for nom, f in {"telecharger": telecharger, "installe": lambda: self.present, "supprimer": supprimer}.items():
            p = unittest.mock.patch.object(headsetcontrol, nom, f)
            p.start()
            self.addCleanup(p.stop)
        self.casque = ARCTIS
        self.passer(30)

    def test_headsetcontrol_telecharge_seulement_apres_accord(self):
        self.headsetcontrol()
        self.s.actualiser()
        self.passer(600)
        e = self.s.etat()
        self.assertEqual((e["etat"], self.telechargements, self.lectures), ("accord", 0, []))
        self.assertEqual((e["programme"]["licence"], e["programme"]["version"]), ("GPL-3.0", "4.4.0"))
        self.s.autoriser(ARCTIS.cle, False)
        self.passer(60)
        self.assertEqual(self.telechargements, 0)
        self.assertEqual(self.s.autoriser(ARCTIS.cle, True)["etat"], "telechargement")
        self.passer(10)
        self.assertEqual((self.s.etat()["etat"], self.telechargements, len(self.lectures)), ("ok", 1, 1))
        e = self.s.supprimer_programme()
        self.assertEqual((e["etat"], e["programme_installe"], self.present), ("accord", False, False))
        self.passer(600)
        self.assertEqual((self.telechargements, len(self.lectures)), (1, 1))  # jamais repris tout seul

    def test_headsetcontrol_echec_puis_nouvel_essai(self):
        with self.assertLogs(level="WARNING"):
            self.headsetcontrol(headsetcontrol.ProgrammeRefuse("Pas de connexion."), RuntimeError("imprévu"))
            self.s.autoriser(ARCTIS.cle, True)
            self.passer(600)
            e = self.s.etat()
            self.assertEqual((e["etat"], e["raison"], self.telechargements, self.lectures), ("absent", "Pas de connexion.", 1, []))
            self.assertEqual(self.textes[-1], "Onde\nSteelSeries Arctis 7 (2019) : Batterie inconnue")
            self.s.autoriser(ARCTIS.cle, True)
            self.passer(60)
        self.assertEqual((self.s.etat()["etat"], self.telechargements), ("absent", 2))
        self.s = self.creer()  # relancé : l'accord est gardé, mais rien n'est téléchargé sans clic
        self.passer(60)
        self.assertEqual((self.s.etat()["etat"], self.telechargements), ("absent", 2))
        self.s.autoriser(ARCTIS.cle, True)
        self.passer(10)
        self.assertEqual(self.s.etat()["etat"], "ok")
        self.present = False  # effacé par un antivirus
        self.passer(10)
        self.assertEqual((self.s.etat()["etat"], self.telechargements), ("absent", 3))

    def test_telechargement_ne_bloque_pas_la_page(self):
        self.headsetcontrol()
        vus = []
        with unittest.mock.patch.object(headsetcontrol, "telecharger", lambda: vus.append(self.s.etat()["etat"])):
            self.s.autoriser(ARCTIS.cle, True)
            self.passer(5)
        self.assertEqual(vus, ["telechargement"])

    def test_bluetooth_lu_sans_accord(self):
        self.casque = Casque("bt:b", "Casque de Camille", conteneur="b")
        self.passer(5)
        e = self.s.etat()
        self.assertEqual((e["etat"], e["bluetooth"], e["teste"], e["usb"]), ("ok", True, False, None))

    def test_lire_maintenant_ne_confirme_pas(self):
        self.passer(300)
        self.mesure = Mesure(4, False)
        for _ in range(5):
            self.s.actualiser()
            self.passer(5)
        self.assertEqual((self.s.etat()["niveau"], self.alertes), (4, []))
        self.passer(120)
        self.assertEqual(len(self.alertes), 1)

    def test_sortie_de_veille(self):
        self.passer(300)
        self.t += 8 * 3600
        self.mesure = Mesure(4, False)
        n, debut = len(self.lectures), self.t
        self.passer(15)
        self.assertEqual(self.lectures[n] - debut, 10)
        self.assertEqual(self.alertes, [])

    def test_reglages_gardes_et_fichier_abime(self):
        self.s.regler({"seuils": [{"v": 30, "actif": True}, {"v": 15, "actif": False}, {"v": 7, "actif": True}], "son": True})
        self.assertEqual([s["v"] for s in self.creer().etat()["seuils"]], [30, 15, 7])
        for texte in ("{", "[]", '{"seuils": 3}', '{"alertes": {"usb:1532:0555": {"faits": 4}}}'):
            self.fichier.write_text(texte)
            s = self.s = self.creer()
            self.passer(60)
            self.assertEqual(s.etat()["seuils"], SEUILS)
            self.assertEqual(s.etat()["etat"], "ok")

    def test_etat_en_json(self):
        json.dumps(self.s.etat())
        self.assertEqual(phrase({"etat": "ok", "nom": "R", "niveau": 15, "charge": True}), "Onde\nR : 15 %, en charge")


if __name__ == "__main__":
    unittest.main()
