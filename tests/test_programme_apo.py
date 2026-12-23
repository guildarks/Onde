import hashlib
import http.client
import io
import tempfile
import unittest
import unittest.mock
import urllib.error
from pathlib import Path

from onde import programme_apo as apo
from onde import telechargement
from onde.telechargement import Refuse

BON = b"faux installeur" * 9000


class Telechargement(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name)
        for nom, v in {"FICHIER": self.t / "apo" / apo.NOM, "TAILLE": len(BON), "EMPREINTE": hashlib.sha256(BON).hexdigest()}.items():
            p = unittest.mock.patch.object(apo, nom, v)
            p.start()
            self.addCleanup(p.stop)
        self.demandes = []

    def ouvrir(self, contenu):
        def f(adresse, timeout):
            self.demandes.append(adresse)
            if isinstance(contenu, Exception):
                raise contenu
            return io.BytesIO(contenu)
        return f

    def restes(self):
        return [f.name for f in self.t.rglob("*") if f.is_file()]

    def test_version_fixee(self):
        self.assertEqual(apo.ADRESSE, "https://sourceforge.net/projects/equalizerapo/files/1.4.2/EqualizerAPO-x64-1.4.2.exe/download")

    def test_bon_fichier(self):
        parts = []
        self.assertEqual(apo.telecharger(ouvrir=self.ouvrir(BON), avancer=parts.append).read_bytes(), BON)
        self.assertEqual((parts[-1], parts == sorted(parts), self.demandes), (1, True, [apo.ADRESSE]))
        apo.telecharger(ouvrir=self.ouvrir(OSError()))  # déjà là et bon : pas de second téléchargement
        self.assertEqual(len(self.demandes), 1)
        apo.supprimer()
        self.assertFalse(apo.FICHIER.parent.exists())

    def test_mauvais_fichier_supprime(self):
        for mauvais in (b"", BON[:-1], BON + b"x", BON[:-1] + b"X"):
            with self.subTest(len(mauvais)), self.assertRaisesRegex(Refuse, "pas celui attendu"):
                apo.telecharger(ouvrir=self.ouvrir(mauvais))
            self.assertEqual(self.restes(), [])

    def test_sans_internet(self):
        for e in (urllib.error.URLError("x"), TimeoutError(), http.client.IncompleteRead(b""), ConnectionResetError()):
            with self.subTest(e), self.assertRaisesRegex(Refuse, "connexion"):
                apo.telecharger(ouvrir=self.ouvrir(e))
            self.assertEqual(self.restes(), [])

    def test_fichier_choisi_a_la_main(self):
        mien = self.t / "Téléchargements.exe"
        mien.write_bytes(BON[:-1] + b"X")
        with self.assertRaisesRegex(Refuse, "version prévue"):
            apo.choisir(mien)
        with self.assertRaisesRegex(Refuse, "illisible"):
            apo.choisir(self.t / "absent.exe")
        self.assertFalse(apo.pret())
        mien.write_bytes(BON)
        apo.choisir(mien)
        self.assertTrue(apo.pret() and mien.is_file())

    def test_autre_processeur(self):
        self.assertEqual([apo.compatible(lambda m=m: m) for m in ("AMD64", "ARM64", "x86")], [True, False, False])

    def test_verrou_pendant_le_lancement(self):
        f = self.t / "x.exe"
        f.write_bytes(BON)
        with telechargement.verrouille(f, apo.EMPREINTE):
            for geste in (lambda: f.write_bytes(b"autre"), f.unlink, lambda: f.rename(self.t / "y")):
                with self.assertRaises(OSError):
                    geste()
        f.write_bytes(b"autre")
        with self.assertRaises(Refuse), telechargement.verrouille(f, apo.EMPREINTE):
            self.fail("ne doit pas arriver ici")


if __name__ == "__main__":
    unittest.main()
