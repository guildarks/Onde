"""Macros : les touches, avec un faux Windows puis le vrai (F23 et F24 seulement, absentes des claviers), et la vraie page."""
import ctypes
import inspect
import tempfile
import threading
import time
import unittest
from pathlib import Path

from onde import macros
from onde.api import Api
from onde.macros import Macros, nom, verifier
from tests.test_accueil import reglages
from tests.vraie_page import NAVIGATEUR, jouer

RIEN = lambda vk, maj: ""


def touche(vk, **mods):
    return {"ctrl": False, "alt": False, "maj": False, **mods, "vk": vk}


F7, F9, F23, F24 = (touche(v) for v in (0x76, 0x78, 0x86, 0x87))


class ToucheTest(unittest.TestCase):
    def test_acceptees(self):
        for t, attendu in ((F7, "F7"), (touche(0x7A), "F11"), (touche(0x65), "Pavé 5"), (touche(0x6B), "Pavé +"), (touche(0x13), "Pause"), (touche(0x91), "Arrêt défil"),
                           (touche(0x2D), "Inser"), (touche(0x21), "Page haut"), (touche(0x4B, ctrl=True), "Ctrl+K"), (touche(0x31, alt=True), "Alt+1"),
                           (touche(0x4B, ctrl=True, alt=True, maj=True), "Ctrl+Alt+Maj+K"), (touche(0x76, maj=True), "Maj+F7")):
            with self.subTest(attendu):
                self.assertEqual((verifier(t, RIEN), nom(t)), (t, attendu))

    def test_refusees(self):
        for t, raison in ((touche(0x4B), "« K » seule te gênerait"), (touche(0x4B, maj=True), "seule te gênerait"), (touche(0x31), "seule te gênerait"), (touche(0x20), "seule te gênerait"),
                          (touche(0x7B), "F12"), (touche(0x7B, ctrl=True), "F12"), (touche(0x0D), "ne peut pas"), (touche(0x0D, ctrl=True), "ne peut pas"), (touche(9, alt=True), "ne peut pas"),
                          (touche(0x1B), "ne peut pas"), (touche(0x65, maj=True), "sans Maj"), (touche(0x73, alt=True), "Alt.F4"), (touche(0x13, ctrl=True), "ne peut pas"),
                          (None, "ne peut pas"), ({"vk": "F7"}, "ne peut pas"), ({"vk": True}, "ne peut pas"), (touche(-1), "ne peut pas"), (touche(10**9), "ne peut pas")):
            with self.subTest(t), self.assertRaisesRegex(ValueError, raison):
                verifier(t, RIEN)
        with self.assertRaisesRegex(ValueError, "écrire « € »"):
            verifier(touche(0x45, ctrl=True, alt=True), lambda vk, maj: "€")

    def test_ni_crochet_clavier_ni_touche_envoyee(self):
        for source in (inspect.getsource(macros), inspect.getsource(__import__("onde.coupure").coupure)):
            for interdit in ("SetWindowsHook", "SendInput", "keybd_event", "GetAsyncKeyState", "GetKeyState", "RawInput"):
                self.assertNotIn(interdit, source)


class PriseTest(unittest.TestCase):
    def setUp(self):
        self.prises, self.refusees, self.appuis = {}, [], []
        self.m = Macros(self.appuis.append, self.poser, lambda n: self.prises.pop(n))
        self.addCleanup(self.m.arreter)

    def poser(self, n, t):
        if t in self.refusees or t in self.prises.values():
            return False
        self.prises[n] = t
        return True

    def tenues(self):
        return list(self.prises.values())

    def test_eteintes_aucune_touche_ni_aucun_fil(self):
        self.assertEqual(self.m.regler(False, [F7, F9]), {})
        self.assertEqual((self.tenues(), self.m._fil), ([], None))

    def test_prises_puis_rendues(self):
        self.assertEqual(self.m.regler(True, [F7, None, F9]), {})
        self.assertEqual(self.tenues(), [F7, F9])
        self.m.regler(True, [F9])  # macro retirée
        self.assertEqual(self.tenues(), [F9])
        self.m.regler(False, [F9])
        self.assertEqual(self.tenues(), [])
        self.m.regler(True, [F7, F9])
        self.m.arreter()  # Onde se ferme
        self.assertEqual(self.tenues(), [])

    def test_refus_expliques(self):
        self.refusees = [F9]
        ctrl_m = touche(0x4D, ctrl=True)
        r = self.m.regler(True, [F7, F9, F7, touche(0x7B), ctrl_m], micro=ctrl_m)
        self.assertEqual(self.tenues(), [F7])
        for i, raison in ((1, "Windows refuse F9"), (2, "F7 sert déjà"), (3, "F12"), (4, "couper le micro")):
            self.assertIn(raison, r[i])
        self.refusees = []  # l'autre programme l'a rendue
        self.assertEqual(self.m.regler(True, [F7, F9]), {})

    def test_choisir(self):
        self.m.regler(True, [F7])
        self.assertEqual(self.m.choisir(F9, [F7, None]), {"touche": F9, "nom": "F9"})
        self.assertEqual(self.tenues(), [F7])  # seulement essayée
        self.refusees = [F9]
        for t, autres, micro, raison in ((F9, [], None, "Windows refuse F9"), (F7, [F7], None, "F7 sert déjà. "), (F24, [], F24, "couper le micro")):
            with self.assertRaisesRegex(ValueError, raison):
                self.m.choisir(t, autres, micro)

    def test_rendues_pendant_qu_on_choisit_une_touche(self):
        self.m.regler(True, [F7])
        self.m.suspendre(True)
        self.assertEqual(self.tenues(), [])
        self.m.suspendre(False)
        self.assertEqual(self.tenues(), [F7])

    def test_un_appui_en_retard_ne_lance_pas_une_autre_macro(self):
        self.m.regler(True, [F7])
        ancien = next(iter(self.prises))
        self.m.regler(True, [F9])
        self.m._appuyer(ancien)
        self.m._appuyer(next(iter(self.prises)))
        time.sleep(0.2)
        self.assertEqual(self.appuis, [F9])


class VraiWindowsTest(unittest.TestCase):
    def test_prise_refusee_ailleurs_et_rendue(self):
        a, b = Macros(lambda t: None), Macros(lambda t: None)
        self.addCleanup(a.arreter)
        self.addCleanup(b.arreter)
        self.assertEqual(a.regler(True, [F23, F24]), {})
        self.assertEqual(list(b.regler(True, [F24])), [0])
        with self.assertRaisesRegex(ValueError, "Windows refuse F24"):
            b.choisir(F24, [])
        a.regler(True, [F23])
        self.assertEqual(b.regler(True, [F24]), {})
        a.arreter()
        self.assertEqual(b.regler(True, [F23, F24]), {})

    def test_l_appui_arrive(self):
        vu, recu = threading.Event(), []
        m = Macros(lambda t: (recu.append(t), vu.set()))
        self.addCleanup(m.arreter)
        m.regler(True, [F23, F24])
        numero = next(n for n, t in m._prises.items() if t == F24)
        ctypes.windll.user32.PostThreadMessageW(m._fil.native_id, 0x0312, numero, 0)  # ce que Windows envoie ; aucune touche simulée
        self.assertTrue(vu.wait(2))
        self.assertEqual(recu, [F24])


class ApiTest(unittest.TestCase):
    def test_raccourci_du_micro_et_macros_ne_se_marchent_pas_dessus(self):
        class Coupure:
            raccourci, suspendu = touche(0x4D, ctrl=True, alt=True), []

            def choisir_raccourci(self, t):
                return {"raccourci": "ok"}

            def suspendre(self, oui):
                self.suspendu.append(oui)
        m = Macros(lambda t: None, lambda n, t: True, lambda n: None)
        self.addCleanup(m.arreter)
        with tempfile.TemporaryDirectory() as d:
            api = Api(Path(d) / "reglages.json", coupure=Coupure(), macros=m)
        self.assertEqual(api.macros(False, [F9]), {"refus": {}})
        self.assertIn("sert déjà à une macro", api.raccourci_micro(F9)["erreur"])  # même éteintes
        self.assertEqual(api.raccourci_micro(F7), {"raccourci": "ok"})
        self.assertIn("couper le micro", api.touche_macro(Coupure.raccourci, [])["erreur"])
        api.saisir_touche(True)
        api.saisir_touche(False)
        self.assertEqual(Coupure.suspendu, [True, False])


FAUSSES = """const pris=[];F.macros=(on,l)=>({refus:Object.fromEntries(l.map((t,i)=>[i,t]).filter(([i,t])=>on&&t&&pris.includes(t.vk)).map(([i,t])=>[i,'Windows refuse cette touche.']))});
F.touche_macro=(t,l)=>t.vk==75?{erreur:'« K » seule te gênerait pour écrire.'}:{touche:t,nom:'Touche '+t.vk};let focus=false;Document.prototype.hasFocus=()=>focus;
const appuyer=async(vk,m={})=>{recevoirMacro({ctrl:false,alt:false,maj:false,...m,vk});await pause(80)},clavier=async(k,c)=>{const e=new KeyboardEvent('keydown',{key:k,code:k,bubbles:true,cancelable:true});Object.defineProperty(e,'keyCode',{value:c});document.dispatchEvent(e);await pause(80)};
"""


def macro(vk, nom_touche, *actions):
    return {"t": touche(vk), "n": nom_touche, "a": [*actions, ""][:2]}


@unittest.skipUnless(NAVIGATEUR, "ni Chrome ni Edge")
class PageTest(unittest.TestCase):
    def jouer(self, scenario, liste=None, on=True, vue="macros", **options):
        r = reglages(vue) if liste is None else reglages(vue, macros={"on": on, "l": liste})
        return jouer(scenario, r, avant=FAUSSES, **options)

    def test_premier_lancement_rien_n_est_pris(self):
        r = self.jouer("""const a=[dernier('macros'),$$('mon').getAttribute('aria-checked'),texte('mco'),[...document.querySelectorAll('[data-mct]')].map(b=>b.textContent)];
 await appuyer(120);a.push(V.general.muet);$$('mon').click();await pause(100);a.push(dernier('macros')[0],dernier('macros')[1].map(t=>t.vk),dernier('enregistrer')[0].macros.on);await appuyer(120);a.push(V.general.muet);return a""")
        self.assertEqual((r[0][0], r[1], r[3], r[4]), (False, "false", ["F7", "F8", "F9", "F10"], False))
        self.assertIn("Aucune touche n'est prise", r[2])
        self.assertIn("ne marche plus dans le jeu", r[2])
        self.assertEqual(r[5:], [True, [118, 119, 120, 121], True, True])

    def test_reprises_au_lancement_meme_sur_une_autre_page(self):
        r = self.jouer("return dernier('macros')", [macro(0x78, "F9", "son")], vue="volumes")
        self.assertEqual(r, [True, [F9]])

    def test_chaque_action(self):
        actions = ["son", "son", "m:jeu", "m:chat", "m:media", "micro", "micro", "plus", "moins", "act:film", "suiv", "p:Nuit", "v:Radio", "p:Parti"]
        r = self.jouer("""const l=[];for(const m of dernier('enregistrer')?.[0].macros.l??REG.macros.l){await appuyer(m.t.vk);l.push(dernier('annoncer_macro')?.[0].replaceAll('\\u00a0',' ')??'')}
 const s=dernier('enregistrer')[0];return[l,V,s.preset,s.micro.preset,s.act]""", [macro(0x30 + i, f"T{i}", a) for i, a in enumerate(actions)], vue="volumes")
        self.assertEqual(r[0], ["T0 : Son coupé", "T1 : Son remis", "T2 : Jeu coupé", "T3 : Chat coupé", "T4 : Média coupé", "T4 : Média coupé", "T4 : Média coupé",  # le micro a sa propre carte
                                "T7 : Volume 60 %", "T8 : Volume 50 %", "T9 : Ambiance Film", "T10 : Ambiance Appel", "T11 : Casque : Nuit", "T12 : Voix : Radio", "T13 : Profil supprimé"])
        self.assertEqual((r[1]["general"], r[2:]), ({"vol": 50, "muet": False}, ["Nuit", "Radio", ""]))

    def test_deux_actions_et_message_dans_la_page_si_elle_est_devant(self):
        r = self.jouer("focus=true;await appuyer(120);return[texte('mcd'),$$('mcd').hidden,dernier('annoncer_macro')??null,dernier('couper_micro'),V.general.muet]", [macro(0x78, "F9", "son", "micro")])
        self.assertEqual(r, ["F9 : Son coupé, Micro coupé", False, None, [True], True])

    def test_volume_relu_avant_d_agir(self):
        """Fenêtre fermée, la page relit les volumes trop rarement : un ancien niveau ferait sauter le son."""
        r = self.jouer("await pause(900);V.general={vol:20,muet:true};recevoirMacro({ctrl:false,alt:false,maj:false,vk:120});recevoirMacro({ctrl:false,alt:false,maj:false,vk:120});await pause(200);return V.general",
                       [macro(0x78, "F9", "plus")])
        self.assertEqual(r, {"vol": 40, "muet": True})

    def test_micro_refuse_par_windows_est_dit(self):
        r = self.jouer("F.couper_micro=()=>({erreur:'Aucun micro détecté par Windows.'});await appuyer(120);return dernier('annoncer_macro')[0]", [macro(0x78, "F9", "micro")])
        self.assertIn("Micro non changé. Aucun micro", r)

    def test_choisir_une_touche(self):
        r = self.jouer("""document.querySelector('[data-mct="0"]').click();await pause(80);const o=[dernier('saisir_touche')[0]];await clavier('k',75);o.push(texte('mce'));await clavier('F6',117);
 o.push(dernier('saisir_touche')[0],dernier('macros')[1].map(t=>t.vk),dernier('enregistrer')[0].macros.l[0].n);document.querySelector('[data-mct="0"]').click();await pause(50);window.dispatchEvent(new Event('blur'));await pause(80);o.push(dernier('saisir_touche')[0]);return o""", [macro(0x78, "F9", "son")])
        self.assertEqual(r, [True, "« K » seule te gênerait pour écrire.", False, [117], "Touche 117", False])

    def test_touche_refusee_puis_macro_retiree(self):
        r = self.jouer("""pris.push(120);$$('mon').click();await pause(80);$$('mon').click();await pause(80);const a=texte('mce');document.querySelector('[data-mcr="0"]').click();await pause(80);
 return[a,texte('mce'),dernier('macros')[1],dernier('enregistrer')[0].macros.l]""", [macro(0x78, "F9", "son")])
        self.assertEqual(r, ["Windows refuse cette touche.", "", [], []])

    def test_reglages_abimes(self):
        r = self.jouer("return[dernier('macros'),texte('tp')]", [None, {"t": "F9", "a": []}, {"t": touche(0x78), "a": 3}, {"t": touche(0x78), "n": "F9", "a": ["son", 4, "x"]}])
        self.assertEqual(r, [[True, [F9]], "Macros"])


if __name__ == "__main__":
    unittest.main()
