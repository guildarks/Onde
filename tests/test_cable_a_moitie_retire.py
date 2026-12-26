"""Cas vu en vrai le 26/12/2026 : VB-CABLE à moitié désinstallé. Windows montre encore ses appareils, sans la carte dans leur nom, et VB-CABLE
n'est plus dans les applications installées. CABLE Output est le micro par défaut, l'écran est la sortie des appels, cable.json n'existe plus."""
import contextlib
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from onde import assistant, reglages, sorties, vbcable
from tests import test_surround
from tests.vraie_page import NAVIGATEUR, jouer

CASQUE, ECRAN, CABLE_IN, CABLE_16 = ("{00000000-0000-0000-0000-00000000000%d}" % i for i in range(1, 5))
MICRO, CABLE_OUT, WEBCAM = ("{00000000-0000-0000-0000-00000000001%d}" % i for i in range(1, 4))
RAZER, VB = "Razer BlackShark V2 Pro 2.4", "VB-Audio Virtual Cable"
NOM, CARTE, FORME = "{a45c254e-df1c-4efd-8020-67d146a850e0},2", "{b3f8fa53-0004-438e-9003-51a46e139bfc},6", "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},0"
APO = "{EACD2258-FCAC-4FF4-B36D-419E924A6D79}"


class FauxRegistre:
    """Ce que sorties.py lit dans le registre de Windows."""
    HKEY_LOCAL_MACHINE, KEY_READ, KEY_WOW64_64KEY = "", 1, 2

    def __init__(self, arbre):
        self.arbre = arbre

    @contextlib.contextmanager
    def OpenKey(self, parent, chemin, *_):
        ici = self.arbre if parent == "" else parent
        for p in chemin.removeprefix(sorties._APPAREILS).split("\\"):
            if p:
                ici = next((v for k, v in ici.items() if k.lower() == p.lower() and isinstance(v, dict)), None)
                if ici is None:
                    raise FileNotFoundError(chemin)
        yield ici

    def _tri(self, cle, sous):
        return [(k, v) for k, v in cle.items() if isinstance(v, dict) is sous]

    def QueryInfoKey(self, cle): return len(self._tri(cle, True)), len(self._tri(cle, False)), 0
    def EnumKey(self, cle, i): return self._tri(cle, True)[i][0]
    def EnumValue(self, cle, i): return (*self._tri(cle, False)[i], 1)


def appareil(nom, carte, forme=1, apo=None):
    return {"DeviceState": 1, "Properties": {NOM: nom, CARTE: carte, FORME: forme}, "FxProperties": {f"{{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}},{apo}": APO} if apo else {}}


class CableAMoitieRetire(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = Path(d.name)
        self.arbre = {"Render": {CASQUE: appareil("casque", RAZER, 5, 5), ECRAN: appareil("Écran 27", "NVIDIA High Definition Audio", 9, 5),
                                 CABLE_IN: appareil("Haut-parleurs", VB), CABLE_16: appareil("CABLE In 16 Ch", VB)},
                      "Capture": {MICRO: appareil("Microphone", RAZER, 5, 5), CABLE_OUT: appareil("CABLE Output", VB), WEBCAM: appareil("Microphone", "USB Microphone")}}
        # Le nom complet, tel que Windows le rend : sans la carte pour le câble.
        self.noms = {CASQUE: f"casque ({RAZER})", ECRAN: "Écran 27 (NVIDIA High Definition Audio)", CABLE_IN: "Haut-parleurs", CABLE_16: "CABLE In 16 Ch",
                     MICRO: f"Microphone ({RAZER})", CABLE_OUT: "CABLE Output", WEBCAM: "Microphone (USB Microphone)"}
        self.defaut = {(0, 1): CASQUE, (0, 2): ECRAN, (1, 1): CABLE_OUT, (1, 2): CABLE_OUT}
        self.choisis, self.tetu = [], False
        lire = lambda flux: tuple((g, self.noms[g]) for g in (self.defaut[flux, 1], self.defaut[flux, 2]))

        def choisir(_, role, i):
            flux, r, _ = vbcable.ROLES[role]
            self.choisis.append(role)
            if not self.tetu: self.defaut[flux, r] = i.rsplit(".", 1)[-1]
        for quoi in (patch.object(sorties, "winreg", FauxRegistre(self.arbre)), patch.object(sorties, "_par_defaut", lire), patch.object(vbcable.Systeme, "choisir", choisir),
                     patch.object(vbcable.Systeme, "installe", lambda _: False)):
            quoi.start(); self.addCleanup(quoi.stop)

    def assistant(self):
        reglages.ecrire(self.d / "assistant.json", {"etape": "activer"})
        s = assistant.Systeme(self.d, menu=self.d / "menu")
        self.actives = []

        def activer(demandes, installer):
            self.actives += demandes
            for x in demandes:
                self.arbre[x["famille"]][x["guid"]]["FxProperties"] = {"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5": APO} if x["actif"] else {}
            return False, []
        s.activer, s.sauver, s.apo_present, s.a_effacer, s.branche, s.lignes = activer, lambda x: None, lambda: True, lambda: False, lambda micro=False: False, lambda: ["x"]
        return assistant.Assistant(self.d / "assistant.json", s)

    def finir(self, a):
        fin = time.monotonic() + 5
        while a.etat()["occupe"] and time.monotonic() < fin: time.sleep(.01)
        return a.etat()

    # --- ce qu'Onde comprend

    def test_le_cable_est_reconnu_sans_sa_carte_dans_le_nom(self):
        m = sorties.lire_micro()
        self.assertEqual((m["cable"], m["apo"]), (True, False))
        self.assertIsNone(sorties.appareils_par_defaut()["Capture"])
        self.defaut[0, 1] = self.defaut[0, 2] = CABLE_IN  # il s'appelle « Haut-parleurs »
        s = sorties.lire_sortie()
        self.assertEqual((s["cable"], s["communication"]["cable"], sorties.appareils_par_defaut()["Render"]), (True, True, None))

    def test_equalizer_apo_sur_le_cable_ne_compte_pas(self):
        self.arbre["Capture"][CABLE_OUT]["FxProperties"] = {"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5": APO}
        self.assertEqual((sorties.lire_micro()["apo"], [x["nom"] for x in sorties.cables_actifs()]), (False, ["CABLE Output"]))

    # --- ce qu'il propose

    def test_propose_le_vrai_micro_et_le_casque_des_appels(self):
        r = sorties.a_remettre(sorties.lire_sortie(), sorties.lire_micro())
        self.assertEqual({k: (v["guid"], v["cause"]) for k, v in r.items()}, {"appels": (CASQUE, "ecran"), "micro": (MICRO, "cable"), "micro_appels": (MICRO, "cable")})

    def test_un_clic_remet_tout_et_verifie(self):
        sorties.remettre()
        self.assertEqual(self.defaut, {(0, 1): CASQUE, (0, 2): CASQUE, (1, 1): MICRO, (1, 2): MICRO})
        self.assertEqual(sorties.a_remettre(sorties.lire_sortie(), sorties.lire_micro()), {})

    def test_un_clic_que_windows_ne_garde_pas(self):
        self.tetu = True
        with self.assertRaises(OSError): sorties.remettre()

    def test_rien_n_est_change_sans_clic(self):
        sorties.a_remettre(sorties.lire_sortie(), sorties.lire_micro()); self.assistant().etat()
        self.assertEqual(self.choisis, [])

    def test_sortie_sur_le_cable_jamais_remplacee_par_l_ecran_ni_le_cable(self):
        self.defaut = {(0, 1): CABLE_IN, (0, 2): CABLE_16, (1, 1): MICRO, (1, 2): MICRO}
        r = sorties.a_remettre(sorties.lire_sortie(), sorties.lire_micro())
        self.assertEqual({k: v["guid"] for k, v in r.items()}, {"sortie": CASQUE, "appels": CASQUE})
        del self.arbre["Render"][CASQUE]  # débranché : aucune proposition plutôt que l'écran
        self.assertEqual(sorties.a_remettre(sorties.lire_sortie(), sorties.lire_micro()), {})

    def test_ecran_choisi_pour_tout_n_est_pas_un_probleme(self):
        self.defaut = {(0, 1): ECRAN, (0, 2): ECRAN, (1, 1): WEBCAM, (1, 2): MICRO}
        self.assertEqual(sorties.a_remettre(sorties.lire_sortie(), sorties.lire_micro()), {})

    # --- l'assistant

    def test_l_assistant_ne_montre_jamais_le_cable_et_propose_les_vrais(self):
        e = self.assistant().etat()
        self.assertNotIn(VB, str([e["sorties"], e["micros"], e["appareils"], e["demandes"]]))
        self.assertEqual(([x["guid"] for x in e["sorties"] if x["proposee"]], [x["guid"] for x in e["micros"] if x["proposee"]]), ([CASQUE], [MICRO]))

    def test_l_assistant_retrouve_le_casque_meme_si_tout_est_faux(self):
        self.defaut[0, 1] = ECRAN
        e = self.assistant().etat()
        self.assertEqual(([x["guid"] for x in e["sorties"] if x["proposee"]], [x["guid"] for x in e["micros"] if x["proposee"]]), ([CASQUE], [MICRO]))

    def test_activer_remet_les_quatre_et_n_active_rien_sur_le_cable(self):
        self.arbre["Capture"][MICRO]["FxProperties"] = {}
        a = self.assistant(); a.faire("activer", {"micro": True, "sortie": CASQUE, "choix_micro": MICRO}); e = self.finir(a)
        self.assertEqual(self.defaut, {(0, 1): CASQUE, (0, 2): CASQUE, (1, 1): MICRO, (1, 2): MICRO})
        self.assertEqual(([(x["guid"], x["actif"]) for x in self.actives], e["etape"]), ([(MICRO, True)], "config"))

    def test_micro_remis_meme_sans_egaliseur_dessus(self):
        a = self.assistant(); a.faire("activer", {"micro": False, "sortie": CASQUE, "choix_micro": MICRO}); self.finir(a)
        self.assertEqual((self.defaut[1, 1], self.defaut[1, 2], self.actives), (MICRO, MICRO, []))

    def test_micro_que_windows_ne_change_pas(self):
        self.tetu = True
        a = self.assistant(); a.faire("activer", {"micro": True, "sortie": None, "choix_micro": MICRO}); e = self.finir(a)
        self.assertEqual((e["etape"], self.actives), ("activer", [])); self.assertIn("Windows n'a pas changé le micro", e["message"])

    def test_guid_du_cable_refuse(self):
        a = self.assistant(); a.faire("activer", {"micro": True, "sortie": CABLE_IN, "choix_micro": CABLE_OUT}); self.finir(a)
        self.assertNotIn(self.defaut[0, 1], (CABLE_IN, CABLE_16)); self.assertEqual(self.choisis, [])

    def test_ancienne_demande_sur_le_cable_oubliee(self):
        """assistant.json de la 0.48.2 : « coche CABLE Output » ne doit plus revenir."""
        a = self.assistant()
        reglages.ecrire(self.d / "assistant.json", {"etape": "manuel", "demandes": [{"famille": "Capture", "guid": CABLE_OUT, "nom": "CABLE Output", "carte": VB, "apo": False}]})
        a = assistant.Assistant(self.d / "assistant.json", a._s)
        self.assertEqual(a.etat()["demandes"], [])
        self.assertEqual(a.faire("verifier")["etape"], "config")

    # --- VB-CABLE

    def test_installer_attend_le_redemarrage(self):
        """Son installeur, lancé là-dessus, échouait et la fiche était jetée."""
        s = vbcable.Systeme(); lances = []
        s.lancer = lances.append
        c = vbcable.Cable(self.d, s)
        self.assertEqual((c.moitie, c.installer(), lances, (self.d / "cable.json").exists()), (True, "redemarrer", [], False))


CAS = """sortie.communication={meme:false,nom:'Écran 27',apo:true,ecran:true,cable:false};Object.assign(micro,{nom:'CABLE Output',apo:false,cable:true});
const REMISE={appels:{guid:'{c}',nom:'casque <Razer>',cause:'ecran'},micro:{guid:'{m}',nom:'Microphone (Razer)',cause:'cable'}};
const avantS=F.sorties;let bon=false;F.sorties=()=>({...avantS(),remise:bon?{}:REMISE});F.remettre_appareils=()=>{bon=true;sortie.communication.meme=true;Object.assign(micro,{nom:'Microphone (Razer)',cable:false,apo:true});return {}};
F.casques=()=>({modeles:[]});F.chercher_casque=()=>({trouves:[],resultats:[],modeles:[],casques:[],liste:[]});"""
ASSISTANT = """F.assistant_etat=()=>({etape:'activer',attente:true,pas:[2,3],demandes:[],cables:[],appareils:{Render:{guid:'{c}',nom:'casque',carte:'Razer',apo:true},Capture:null},
sorties:[{guid:'{c}',nom:'casque',carte:'Razer',apo:true,ecran:false,proposee:true},{guid:'{e}',nom:'Écran',carte:'NVIDIA',apo:true,ecran:true,proposee:false}],
micros:[{guid:'{m}',nom:'Microphone',carte:'Razer',apo:false,proposee:true},{guid:'{w}',nom:'Microphone',carte:'USB <x>',apo:false,proposee:false}]});F.assistant_faire=()=>F.assistant_etat();"""


@unittest.skipUnless(NAVIGATEUR, "ni Chrome ni Edge")
class PageTest(unittest.TestCase):
    def test_un_clic_remet_le_vrai_micro(self):
        r = jouer("""await pause(3200);await page('accueil');const o=[texte('src')];await page('micro');o.push(texte('mbt'),texte('mbr'),$$('mbv').hidden);await page('parametres');
        const p=$$('apom').innerText+texte('st');o.push(/DeviceSelector|coche /.test($$('apom').innerText),p.includes('casque <Razer>'),texte('apom').includes('Mettre Microphone (Razer)'));
        document.querySelector('#apom [data-remise]').click();await pause(100);o.push(appels.filter(a=>a[0]=='remettre_appareils').length,[...document.querySelectorAll('[data-remise]')].filter(b=>b.offsetParent).length,texte('apom').includes('CABLE'));return o""", avant=CAS)
        self.assertEqual(r, ["Le micro de Windows est le câble du surround : personne ne t'entend.", "Ton micro est le câble virtuel", "Mettre Microphone (Razer)", True, False, True, True, 1, 0, False])

    def test_l_assistant_propose_le_vrai_micro(self):
        r = jouer("""const a=$$('as').innerText;const o=[$$('ami').value,$$('ami').options.length,a.includes('CABLE'),a.includes('USB <x>')];$$('ami').value='{w}';$$('am').click();
        document.querySelector('[data-as=activer]').click();await pause(50);return [...o,dernier('assistant_faire')]""", avant=ASSISTANT)
        self.assertEqual(r, ["{m}", 2, False, True, ["activer", {"micro": True, "sortie": "{c}", "choix_micro": "{w}"}]])

    def test_redemarrer_avant_de_reinstaller(self):
        r = jouer("await page('casque');return [texte('sux'),$$('suc').hidden,$$('sue').hidden]", avant=test_surround.PageTest.AVANT + "Object.assign(SX,{actif:true,cable:null,probleme:'cable_absent',vb:{installe:false,moitie:true,attendus:[],changes:[]}});")
        self.assertEqual(r, ["VB-CABLE est désinstallé, mais Windows attend un redémarrage pour finir. Redémarre le PC avant de le réinstaller.", True, True])


if __name__ == "__main__":
    unittest.main()
