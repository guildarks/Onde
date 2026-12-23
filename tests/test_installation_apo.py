import tempfile
import threading
import time
import unittest
from pathlib import Path

from onde import installation_apo as apo
from onde.installation_apo import (
    ApoIntrouvable, ajouter_include, commenter_usine, dossier_config, ecrire_atomique,
    ecrire_onde, include_present, lignes_usine, remettre_usine, retirer_include, selecteur,
    usine_commentee,
)


class SelecteurTest(unittest.TestCase):
    def test_chemin_lu_dans_le_registre(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ApoIntrouvable):
                selecteur(lambda v: t)
            (Path(t) / "DeviceSelector.exe").touch()
            self.assertEqual(selecteur({"InstallPath": t}.get), Path(t) / "DeviceSelector.exe")
        with self.assertRaises(ApoIntrouvable):
            selecteur(lambda v: None)


class DossierTemporaire(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dossier = Path(t.name)
        self.config = self.dossier / "config.txt"

    def sauvegardes(self):
        return sorted(self.dossier.glob("config.txt.onde-sauvegarde*"))


class Detection(DossierTemporaire):
    def test_pas_dans_le_registre(self):
        with self.assertRaisesRegex(ApoIntrouvable, "pas installé"):
            dossier_config(lire_registre=lambda: None)

    def test_registre_present_mais_dossier_disparu(self):
        absent = self.dossier / "disparu"
        with self.assertRaisesRegex(ApoIntrouvable, "disparu"):
            dossier_config(lire_registre=lambda: str(absent))

    def test_dossier_trouve(self):
        self.assertEqual(dossier_config(lire_registre=lambda: str(self.dossier)), self.dossier)


class Include(DossierTemporaire):
    def test_ajout_en_tete_sans_toucher_au_reste(self):
        # En fin de fichier, la ligne dépendrait d'un « Device: » ou « Channel: » plus haut.
        avant = "Device: Casque\r\nPreamp: -6 dB\r\n# réglage à moi\r\n".encode("cp1252")
        self.config.write_bytes(avant)
        self.assertTrue(ajouter_include(self.dossier))
        self.assertEqual(self.config.read_bytes(), b"Include: onde.txt\r\n" + avant)

    def test_une_seule_fois(self):
        self.config.write_bytes(b"Preamp: -6 dB\r\n")
        ajouter_include(self.dossier)
        contenu = self.config.read_bytes()
        self.assertFalse(ajouter_include(self.dossier))
        self.assertEqual(self.config.read_bytes(), contenu)

    def test_ligne_en_commentaire_ou_autre_fichier_ne_comptent_pas(self):
        self.config.write_bytes(b"# Include: onde.txt\nInclude: monde.txt\n")
        self.assertFalse(include_present(self.dossier))

    def test_ligne_ecrite_a_la_main_reconnue(self):
        self.config.write_bytes(b"Preamp: -1 dB\n  Include:  Onde.txt ")
        self.assertTrue(include_present(self.dossier))

    def test_sauvegarde_avant_modification(self):
        self.config.write_bytes(b"Preamp: -6 dB\r\n")
        ajouter_include(self.dossier)
        self.assertEqual([p.read_bytes() for p in self.sauvegardes()], [b"Preamp: -6 dB\r\n"])

    def test_une_sauvegarde_n_est_jamais_ecrasee(self):
        for contenu in (b"Preamp: -6 dB\r\n", b"Preamp: -3 dB\r\n", b"Preamp: -3 dB\r\n"):
            self.config.write_bytes(contenu)
            ajouter_include(self.dossier)
        self.assertEqual({p.read_bytes() for p in self.sauvegardes()},
                         {b"Preamp: -6 dB\r\n", b"Preamp: -3 dB\r\n"})
        self.assertEqual(len(self.sauvegardes()), 2)

    def test_config_absente(self):
        ajouter_include(self.dossier)
        self.assertEqual(self.config.read_bytes(), b"Include: onde.txt\r\n")
        self.assertEqual(self.sauvegardes(), [])

    def test_bom_garde_en_tete(self):
        # Avec un BOM, Equalizer APO ignore la première ligne : la nôtre passe en deuxième.
        self.config.write_bytes(b"\xef\xbb\xbfPreamp: -6 dB\nDelay: 1 ms\n")
        ajouter_include(self.dossier)
        self.assertEqual(self.config.read_bytes(),
                         b"\xef\xbb\xbfPreamp: -6 dB\nInclude: onde.txt\nDelay: 1 ms\n")

    def test_utf16_refuse_sans_modification(self):
        contenu = "Preamp: -6 dB".encode("utf-16")
        self.config.write_bytes(contenu)
        with self.assertRaises(ValueError):
            ajouter_include(self.dossier)
        self.assertEqual(self.config.read_bytes(), contenu)


class Retrait(DossierTemporaire):
    def test_aller_retour_a_l_octet_pres(self):
        for avant in (b"Preamp: -6 dB\r\nInclude: example.txt", b"A: 1\nB: 2\n", b"\xe9\r\n", b""):
            with self.subTest(avant=avant):
                self.config.write_bytes(avant)
                ajouter_include(self.dossier)
                self.assertTrue(retirer_include(self.dossier))
                self.assertEqual(self.config.read_bytes(), avant)

    def test_sauvegarde_une_ligne_ecrite_a_la_main(self):
        avant = b"Preamp: -1 dB\r\nInclude: Onde.txt\r\n"
        self.config.write_bytes(avant)
        retirer_include(self.dossier)
        self.assertEqual([p.read_bytes() for p in self.sauvegardes()], [avant])

    def test_rien_a_retirer(self):
        self.config.write_bytes(b"Preamp: -6 dB")
        self.assertFalse(retirer_include(self.dossier))
        self.assertEqual(self.config.read_bytes(), b"Preamp: -6 dB")

    def test_config_absente(self):
        self.assertFalse(retirer_include(self.dossier))
        self.assertFalse(self.config.exists())


USINE = b"Preamp: -6 dB\r\nInclude: example.txt\r\nGraphicEQ: 25 0; 40 0"


class ReglageUsine(DossierTemporaire):
    def test_signale_les_deux_lignes_audibles(self):
        # GraphicEQ est plat : il ne change pas le son.
        self.config.write_bytes(USINE)
        self.assertEqual(lignes_usine(self.dossier), ["Preamp: -6 dB", "Include: example.txt"])

    def test_ne_signale_pas_les_lignes_de_l_utilisateur(self):
        self.config.write_bytes(b"Preamp: -3 dB\n# Preamp: -6 dB\nInclude: demo.txt\nInclude: onde.txt\n")
        self.assertEqual(lignes_usine(self.dossier), [])

    def test_commente_apres_sauvegarde(self):
        self.config.write_bytes(USINE)
        self.assertTrue(commenter_usine(self.dossier))
        self.assertEqual(
            self.config.read_bytes(),
            b"# [Onde] Preamp: -6 dB\r\n# [Onde] Include: example.txt\r\nGraphicEQ: 25 0; 40 0")
        self.assertEqual([p.read_bytes() for p in self.sauvegardes()], [USINE])
        self.assertEqual(lignes_usine(self.dossier), [])
        self.assertTrue(usine_commentee(self.dossier))

    def test_remet_a_l_octet_pres(self):
        self.config.write_bytes(USINE)
        commenter_usine(self.dossier)
        self.assertTrue(remettre_usine(self.dossier))
        self.assertEqual(self.config.read_bytes(), USINE)
        self.assertFalse(usine_commentee(self.dossier))

    def test_remettre_ne_touche_pas_aux_commentaires_de_l_utilisateur(self):
        contenu = b"# Preamp: -6 dB\n# [Onde] Preamp: -6 dB\n"
        self.config.write_bytes(contenu)
        remettre_usine(self.dossier)
        self.assertEqual(self.config.read_bytes(), b"# Preamp: -6 dB\nPreamp: -6 dB\n")

    def test_sans_objet_n_ecrit_rien(self):
        self.config.write_bytes(b"Preamp: -3 dB")
        self.assertFalse(commenter_usine(self.dossier))
        self.assertFalse(remettre_usine(self.dossier))
        self.assertEqual(self.sauvegardes(), [])


class Ecriture(DossierTemporaire):
    def test_onde_txt_remplace_sans_reste(self):
        ecrire_onde(self.dossier, "Preamp: -6 dB\n")
        ecrire_onde(self.dossier, "Preamp: 0 dB\n")
        self.assertEqual((self.dossier / "onde.txt").read_bytes(), b"Preamp: 0 dB\r\n")
        self.assertEqual([p.name for p in self.dossier.iterdir()], ["onde.txt"])

    def test_attend_qu_un_lecteur_libere_le_fichier(self):
        cible = self.dossier / "onde.txt"
        cible.write_bytes(b"ancien")
        lecteur = cible.open("rb")  # sous Windows, bloque le remplacement
        minuteur = threading.Timer(0.1, lecteur.close)
        minuteur.start()
        self.addCleanup(minuteur.join)
        ecrire_atomique(cible, b"nouveau")
        self.assertEqual(cible.read_bytes(), b"nouveau")

    def test_lien_symbolique_conserve(self):
        ailleurs = self.dossier / "ailleurs"
        ailleurs.mkdir()
        vrai = ailleurs / "vrai.txt"
        vrai.write_bytes(b"ancien")
        lien = self.dossier / "config.txt"
        try:
            lien.symlink_to(vrai)
        except OSError:
            self.skipTest("Windows refuse la création de liens symboliques")
        ecrire_atomique(lien, b"nouveau")
        self.assertTrue(lien.is_symlink())
        self.assertEqual(vrai.read_bytes(), b"nouveau")

    def test_echec_garde_l_ancien_et_nettoie(self):
        cible = self.dossier / "onde.txt"
        cible.write_bytes(b"ancien")
        with cible.open("rb"):
            debut = time.monotonic()
            with self.assertRaises(PermissionError):
                ecrire_atomique(cible, b"nouveau", delai=0.1)
            self.assertLess(time.monotonic() - debut, 2)
        self.assertEqual(cible.read_bytes(), b"ancien")
        self.assertEqual([p.name for p in self.dossier.iterdir()], ["onde.txt"])



class ConfigDUsine(unittest.TestCase):
    USINE = (b"Preamp: -6 dB\r\nInclude: example.txt\r\nGraphicEQ: 25 0; 40 0; 63 0; 100 0; 160 0; 250 0; 400 0; 630 0; 1000 0; "
             b"1600 0; 2500 0; 4000 0; 6300 0; 10000 0; 16000 0")

    def test_exactement_celle_d_usine(self):
        with tempfile.TemporaryDirectory() as t:
            d, f = Path(t), Path(t) / "config.txt"
            self.assertFalse(apo.config_d_usine(d))  # absente
            f.write_bytes(self.USINE)
            self.assertTrue(apo.config_d_usine(d))
            apo.ajouter_include(d)
            apo.ajouter_include(d, apo.FICHIER_MICRO)
            self.assertTrue(apo.config_d_usine(d))  # nos lignes ne comptent pas
            apo.mettre_en_pause(d)
            self.assertTrue(apo.config_d_usine(d))
            for perso in (self.USINE.replace(b"-6", b"-5"), self.USINE + b"\r\nFilter: ON PK Fc 100 Hz Gain 3 dB Q 1",
                          self.USINE.replace(b"25 0", b"25 1"), b"# mes notes\r\n" + self.USINE, b""):
                f.write_bytes(perso)
                self.assertFalse(apo.config_d_usine(d), perso)


if __name__ == "__main__":
    unittest.main()
