import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from onde import activation
from onde.activation import Demande, Echec, Ligne, regler

CASQUE, HP, MICRO = ("Render", "casque", "Razer"), ("Render", "HP", "Realtek"), ("Capture", "Microphone", "Razer")


class FausseFenetre:
    """DeviceSelector en mémoire. sourde : gestes sans effet, comme une version qui aurait changé."""
    def __init__(self, *cochees, lignes=(CASQUE, HP, MICRO), sourde=(), redemarrer=False):
        self.l = [Ligne(*q, q in cochees) for q in lignes]
        self.depart, self.sourde, self.redemarrer = list(self.l), sourde, redemarrer
        self.modes, self.autos, self.qui, self.fin = {}, {}, None, None
        self.gestes = []

    lignes = lambda self: list(self.l)
    choisie = lambda self: self.qui
    mode = lambda self: self.modes.get(self.qui, "SFX/EFX")
    auto = lambda self: self.autos.get(self.qui, True)
    peut_valider = lambda self: self.l != self.depart or bool(self.modes or self.autos)

    def _geste(self, nom, faire):
        self.gestes.append(nom)
        if nom not in self.sourde:
            faire()

    def basculer(self, qui):
        self._geste("basculer", lambda: setattr(self, "l", [x._replace(cochee=not x.cochee) if x.qui == qui else x for x in self.l]))

    def choisir(self, qui):
        self._geste("choisir", lambda: setattr(self, "qui", qui))

    def basculer_auto(self):
        self._geste("auto", lambda: self.autos.__setitem__(self.qui, not self.auto()))

    def regler_mode(self, mode):
        self._geste("mode", lambda: self.modes.__setitem__(self.qui, mode))

    def valider(self):
        self.fin = "OK"

    def annuler(self):
        self.fin = "annulé"

    def terminer(self):
        return self.redemarrer


class Regler(unittest.TestCase):
    def cochees(self, f):
        return [l.qui for l in f.l if l.cochee]

    def test_coche_seulement_ce_qui_est_demande(self):
        f = FausseFenetre(HP)
        self.assertFalse(regler(f, [Demande(*CASQUE), Demande(*MICRO)]))
        self.assertEqual((f.fin, self.cochees(f), f.modes, f.autos), ("OK", [CASQUE, HP, MICRO], {}, {}))

    def test_deja_actif_rien_n_est_valide(self):
        f = FausseFenetre(CASQUE)
        regler(f, [Demande(*CASQUE)])
        self.assertEqual((f.fin, f.gestes), ("annulé", []))

    def test_mode_et_auto(self):
        f = FausseFenetre(CASQUE, redemarrer=True)
        self.assertTrue(regler(f, [Demande(*CASQUE, mode="SFX/MFX")]))
        self.assertEqual((f.fin, f.modes, f.autos), ("OK", {CASQUE: "SFX/MFX"}, {CASQUE: False}))

    def test_desactiver(self):
        f = FausseFenetre(CASQUE, MICRO)
        regler(f, [Demande(*CASQUE, actif=False)])
        self.assertEqual((f.fin, self.cochees(f)), ("OK", [MICRO]))

    def test_au_moindre_doute_annuler(self):
        cas = {"introuvable": (FausseFenetre(lignes=(HP,)), Demande(*CASQUE)),
               "plusieurs fois": (FausseFenetre(lignes=(CASQUE, CASQUE)), Demande(*CASQUE)),
               "ce qui était prévu": (FausseFenetre(sourde=("basculer",)), Demande(*CASQUE)),
               "SFX/MFX": (FausseFenetre(CASQUE, sourde=("mode",)), Demande(*CASQUE, mode="SFX/MFX")),
               "Le mode": (FausseFenetre(CASQUE, sourde=("auto",)), Demande(*CASQUE, mode="SFX/MFX")),
               "n'a pas pu": (FausseFenetre(CASQUE, sourde=("choisir",)), Demande(*CASQUE, mode="SFX/MFX"))}
        for texte, (f, d) in cas.items():
            with self.subTest(texte):
                with self.assertRaisesRegex(Echec, texte) as c:
                    regler(f, [d])
                self.assertEqual((f.fin, c.exception.valide), ("annulé", False))


def appareil(qui, mode="SFX/EFX"):
    return {**dict(zip(("famille", "nom", "carte"), qui)), "mode": mode}


class Executer(unittest.TestCase):
    MICRO_SEUL = {"appareils": [{"famille": "Capture", "nom": "Microphone", "carte": "Razer", "actif": False, "mode": None}]}

    def lancer(self, demande, fenetre, *lectures):
        """lectures : ce que Windows contient avant, puis après."""
        with tempfile.TemporaryDirectory() as t:
            f, vus = Path(t) / "activation.json", []
            f.write_text(demande if isinstance(demande, str) else json.dumps(demande), "utf-8")

            @contextmanager
            def ouvrir(installeur):
                vus.append(installeur)
                yield fenetre
            suite = iter(lectures or ({}, {"g": appareil(CASQUE)}))

            def lire():
                x = next(suite)
                if isinstance(x, Exception):
                    raise x
                return x
            code = activation.executer(f, ouvrir, lire)
            return code, json.loads(f.with_suffix(".resultat").read_text("utf-8")), vus

    def test_reussi(self):
        d = {"appareils": [{"famille": "Render", "nom": "casque", "carte": "Razer", "actif": True, "mode": None, "guid": "x"}], "installeur": "C:/a.exe"}
        code, r, vus = self.lancer(d, FausseFenetre(redemarrer=True))
        self.assertEqual((code, r["ok"], r["redemarrer"], vus), (0, True, True, ["C:/a.exe"]))

    def test_casque_change_en_decochant_le_micro(self):
        """DeviceSelector change le mode d'un appareil qu'on ne lui a pas confié."""
        avant = {"g": appareil(CASQUE), "m": appareil(MICRO, "SFX")}
        code, r, _ = self.lancer(self.MICRO_SEUL, FausseFenetre(CASQUE, MICRO), avant, {"g": appareil(CASQUE, "SFX/MFX")})
        self.assertEqual((code, r["ok"]), (0, True))
        self.assertEqual(r["changements"], [{"famille": "Render", "nom": "casque", "carte": "Razer", "avant": "SFX/EFX", "apres": "SFX/MFX"}])

    def test_jamais_ok_sans_verification(self):
        c, m = appareil(CASQUE), appareil(MICRO, "SFX")
        cas = {"encore actif": ({"g": c, "m": m}, {"g": c, "m": m}), "n'est plus actif sur « casque »": ({"g": c, "m": m}, {}),
               "pas pu être relu": ({"g": c, "m": m}, OSError("panne"))}
        for texte, lectures in cas.items():
            with self.subTest(texte):
                code, r, _ = self.lancer(self.MICRO_SEUL, FausseFenetre(CASQUE, MICRO), *lectures)
                self.assertEqual((code, r["ok"], r["valide"]), (1, False, True))
                self.assertIn(texte, r["erreur"])

    def test_mode_demande_verifie(self):
        d = [Demande(*CASQUE, mode="SFX/MFX"), Demande(*MICRO, mode="SFX/MFX")]
        avant = {"g": appareil(CASQUE)}
        bon = {"g": appareil(CASQUE, "SFX/MFX"), "m": appareil(MICRO, "SFX")}  # un micro n'a que SFX
        self.assertEqual(activation.verifier(avant, bon, d), ([], []))
        self.assertEqual(activation.verifier(avant, {**avant, "m": appareil(MICRO, "SFX")}, d)[0], ["« casque » est en SFX/EFX, pas en SFX/MFX."])
        self.assertEqual(activation.verifier(avant, {"g": bon["g"]}, d)[0], ["Equalizer APO n'est pas actif sur « Microphone »."])

    def test_demandes_refusees(self):
        """Ce programme a les droits administrateur : il ne croit pas le fichier sur parole."""
        base = {"famille": "Render", "nom": "casque", "carte": "Razer", "actif": True, "mode": None}
        for d in ("{", {"appareils": [{**base, "famille": "..\\x"}]}, {"appareils": [{**base, "mode": "autre"}]}, {}):
            with self.subTest(d):
                f = FausseFenetre()
                code, r, vus = self.lancer(d, f)
                self.assertEqual((code, r["ok"], vus, f.gestes), (1, False, [], []))
                self.assertIn("erreur", r)


if __name__ == "__main__":
    unittest.main()
