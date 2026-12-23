import base64
import contextlib
import hashlib
import http.server
import json
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

from nacl.signing import SigningKey

from onde import maj
from onde.maj import MisesAJour, Refuse, lire, numero

CLE = SigningKey.generate()
PUBLIQUE = base64.b64encode(bytes(CLE.verify_key)).decode()
SETUP = b"MZ installeur" * 1000


def enveloppe(cle=CLE, entete=maj.ENTETE, **champs):
    m = {"version": "9.1", "adresse": "https://exemple.invalid/Onde-Setup.exe", "taille": len(SETUP), "sha256": hashlib.sha256(SETUP).hexdigest(),
         "nouveautes": "Tout va mieux.", **champs}
    texte = json.dumps(m)
    return json.dumps({"manifeste": texte, "signature": base64.b64encode(cle.sign(entete + texte.encode()).signature).decode()})


class Signature(unittest.TestCase):
    def test_valable(self):
        self.assertEqual(lire(enveloppe(), PUBLIQUE, "9.0.5")["version"], "9.1")

    def test_refusees(self):
        bon = json.loads(enveloppe())
        for nom, brut in {"autre clé": enveloppe(SigningKey.generate()), "autre usage": enveloppe(entete=b""),
                          "texte changé": json.dumps({**bon, "manifeste": bon["manifeste"].replace("9.1", "9.2")}),
                          "sans signature": json.dumps({"manifeste": bon["manifeste"]}), "signature vide": json.dumps({**bon, "signature": ""}),
                          "page d'erreur": "<html>404</html>", "liste": "[]", "octets": b"\xff\xfe"}.items():
            with self.subTest(nom), self.assertRaisesRegex(Refuse, "signature"):
                lire(brut, PUBLIQUE, "0.1")

    def test_signees_mais_fausses(self):
        for champs in ({"adresse": "http://exemple.invalid/a.exe"}, {"adresse": "file:///c:/a.exe"}, {"taille": "12"}, {"taille": -1}, {"taille": True},
                       {"sha256": "AB"}, {"sha256": None}, {"version": "9.1-beta"}, {"version": None}, {"version": "9"}):
            with self.subTest(champs), self.assertRaises(Refuse):
                lire(enveloppe(**champs), PUBLIQUE, "0.1")

    def test_egale_ou_plus_ancienne(self):
        for v in ("0.9", "0.26", "0.26.0", "0.25.9"):
            with self.subTest(v), self.assertRaisesRegex(Refuse, "pas plus récente"):
                lire(enveloppe(version=v), PUBLIQUE, "0.26")
        self.assertGreater(numero("0.100"), numero("0.26"))


class FauxGitHub(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        s = self.server
        s.demandes.append((self.path, dict(self.headers)))
        corps = s.fichiers.get(self.path)
        self.send_response(200 if corps is not None else 404)
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(corps or b"")

    def log_message(self, *a):
        pass


class Parcours(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name)
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FauxGitHub)
        self.s.demandes, self.s.fichiers = [], {}
        threading.Thread(target=self.s.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)
        self.adresse = f"http://127.0.0.1:{self.s.server_port}"
        self.jeu, self.heure, self.lances, self.code = False, 1e9, [], 0
        self.publier()
        (self.t / "reglages.json").write_text('{"a": 1}')

    def publier(self, setup=SETUP, **champs):
        self.s.fichiers = {"/maj.json": enveloppe(adresse=self.adresse + "/setup.exe", **champs).encode(), "/setup.exe": setup}

    def ouvrir(self, **options):
        def installer(f):
            self.lances.append(f.read_bytes())
            with self.assertRaises(OSError):
                f.write_bytes(b"remplace")  # verrouillé entre le contrôle et la fin
            return self.code
        return MisesAJour(self.t / "maj.json", **{"en_jeu": lambda: self.jeu, "adresse": self.adresse + "/maj.json", "cle": PUBLIQUE, "installer": installer,
                                                  "horloge": lambda: self.heure, "installe": True, "https": False, **options})

    def finir(self, m, geste):
        geste()
        fin = time.monotonic() + 10
        while m.etat()["occupe"]:
            self.assertLess(time.monotonic(), fin)
            time.sleep(.005)
        return m.etat()

    def test_une_fois_par_jour_et_rien_de_personnel(self):
        m = self.ouvrir()
        for avance in (0, 60, 80000, 86400 - 60 - 80000 - 1):
            self.heure += avance
            m.tour()
        self.ouvrir().tour()  # rouvrir Onde ne compte pas pour un nouveau jour
        self.assertEqual(len(self.s.demandes), 1)
        self.heure += 2
        m.tour()
        self.assertEqual(len(self.s.demandes), 2)
        chemin, entetes = self.s.demandes[0]
        self.assertEqual((chemin, entetes["User-Agent"], set(entetes) - {"Host", "User-Agent", "Accept-Encoding", "Connection"}), ("/maj.json", "Onde", set()))
        self.heure -= 10 * 86400  # horloge reculée : pas de blocage
        m.tour()
        self.assertEqual(len(self.s.demandes), 3)

    def test_desactivee(self):
        m = self.ouvrir()
        m.regler(False)
        self.ouvrir().tour()
        self.assertEqual(self.s.demandes, [])

    def test_sans_adresse_ni_cle(self):
        for o in ({"adresse": ""}, {"cle": ""}, {"installe": False}):
            m = self.ouvrir(**o)
            m.tour()
            m.chercher()
            self.assertEqual((m.etat()["possible"], self.s.demandes), (False, []))

    def test_jamais_pendant_un_jeu(self):
        m = self.ouvrir()
        self.jeu = True
        m.tour()
        self.assertEqual(self.s.demandes, [])
        self.jeu = False
        m.tour()
        self.assertTrue(m.etat()["avertir"])
        self.jeu = True
        self.assertFalse(m.etat()["avertir"])
        self.assertIn("jeu", self.finir(m, m.installer)["message"])
        self.assertEqual((len(self.s.demandes), self.lances), (1, []))

    def test_plus_tard_et_reouverture(self):
        m = self.ouvrir()
        m.tour()
        self.assertFalse(m.plus_tard()["avertir"])
        m = self.ouvrir()
        self.assertEqual((m.etat()["avertir"], m.etat()["trouvee"]["version"]), (False, "9.1"))
        self.heure += 86401
        self.assertTrue(m.etat()["avertir"])

    def test_installer(self):
        m = self.ouvrir()
        m.tour()
        e = self.finir(m, m.installer)
        self.assertEqual((e["message"], self.lances), (None, [SETUP]))
        self.assertEqual((self.t / "avant-maj" / "reglages.json").read_text(), '{"a": 1}')

    def test_echecs_rien_n_est_lance_ou_l_ancienne_reste(self):
        m = self.ouvrir()
        m.tour()
        for nom, fichier in (("autre fichier", b"virus"), ("coupé", SETUP[:500]), ("trop long", SETUP + b"x"), ("absent", None)):
            self.s.fichiers["/setup.exe"] = fichier
            with self.subTest(nom):
                self.assertTrue(self.finir(m, m.installer)["message"])
                self.assertEqual((self.lances, list((self.t / "maj").glob("*.exe"))), ([], []))
        self.s.fichiers["/setup.exe"], self.code = SETUP, 4
        self.assertIn("intacts", self.finir(m, m.installer)["message"])
        self.assertEqual((self.t / "reglages.json").read_text(), '{"a": 1}')

    def test_retour_en_arriere_refuse(self):
        m = self.ouvrir()
        m.tour()
        self.publier(version="9.0")  # vieille annonce, bien signée
        self.assertIn("plus récente", self.finir(m, m.chercher)["message"])
        self.assertEqual(m.etat()["trouvee"]["version"], "9.1")

    def test_fichier_local_trafique(self):
        m = self.ouvrir()
        m.tour()
        d = json.loads((self.t / "maj.json").read_text("utf-8"))
        d["recu"] = enveloppe(SigningKey.generate())
        (self.t / "maj.json").write_text(json.dumps(d))
        self.assertIsNone(self.ouvrir().etat()["trouvee"])

    def test_sans_internet(self):
        self.s.fichiers = {}
        m = self.ouvrir()
        m.tour()
        self.assertEqual((m.etat()["message"], m.etat()["trouvee"]), (None, None))
        self.assertIn("connexion", self.finir(m, m.chercher)["message"])
        self.publier(version="0.1")
        self.assertEqual(self.finir(m, m.chercher)["message"], "Tu as la dernière version.")


class Outil(unittest.TestCase):
    def test_creer_signer_lire(self):
        from outils import signer
        from nacl import pwhash
        with tempfile.TemporaryDirectory() as t, unittest.mock.patch.multiple(pwhash.argon2id, OPSLIMIT_MODERATE=1, MEMLIMIT_MODERATE=8192):
            t = Path(t)
            f, passe = t / "cle.json", "une longue phrase"
            publique = signer.creer(f, passe)
            self.assertNotIn(passe, f.read_text())
            with self.assertRaises(FileExistsError):
                signer.creer(f, passe)
            with self.assertRaisesRegex(ValueError, "court"):
                signer.creer(t / "b.json", "court")
            with self.assertRaisesRegex(ValueError, "git"):
                signer.creer(Path(__file__).parent / "cle.json", passe)
            setup = t / "Onde-Setup-9.1.exe"
            setup.write_bytes(SETUP)
            m = lire(signer.signer(f, passe, setup, "https://exemple.invalid/x.exe", "é").read_text("utf-8"), publique, "0.26")
            self.assertEqual((m["version"], m["taille"], m["nouveautes"]), ("9.1", len(SETUP), "é"))
            with self.assertRaisesRegex(ValueError, "mot de passe"):
                signer.signer(f, "x" * 12, setup, "https://exemple.invalid/x.exe")
            with self.assertRaisesRegex(ValueError, "essai"):
                signer.signer(f, passe, t / "Onde-Setup-9.1-essai.exe", "https://exemple.invalid/x.exe")


if __name__ == "__main__":
    unittest.main()
