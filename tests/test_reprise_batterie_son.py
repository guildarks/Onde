"""Les trois défauts vus le 26/12/2026 avec la 0.48.3 : fenêtre du son ouverte par un interrupteur, batterie muette sans question, reprise tardive."""
import logging
import tempfile
import unittest
import uuid
import winreg
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from onde import __version__, carte, demarrage, fenetre, journal, reglages, vbcable
from onde.assistant import Assistant
from tests import test_assistant, test_surround, test_vbcable
from tests.vraie_page import NAVIGATEUR, jouer

BAT = """const BT={n:1,etat:'echec',nom:'Razer',cle:'u',usb:'1532:0555',teste:true,bluetooth:false,refuse:false,note:'',raison:'',programme:null,niveau:null,charge:null,heure:null,ancien:null,
activation:{voulue:false,proposer:true,synapse:false,sans_reponse:null},seuils:[{v:20,actif:true},{v:10,actif:true},{v:5,actif:true}],son:false,position:'haut-droite',ecran:null,duree:10,duree_grave:10};
const bat=x=>{Object.assign(BT,x,{n:BT.n+1});return structuredClone(BT)};F.casques=()=>({modeles:[]});F.chercher_casque=()=>({trouves:[],resultats:[],modeles:[],casques:[],liste:[]});
F.regler_batterie=r=>bat(r);F.activer_casque=(c,o)=>bat({activation:{voulue:o,proposer:false,synapse:false,sans_reponse:null}});"""


@unittest.skipUnless(NAVIGATEUR, "ni Chrome ni Edge")
class PageTest(unittest.TestCase):
    def test_le_son_de_l_alerte_n_ouvre_aucune_fenetre(self):
        r = jouer("""recevoirBatterie(bat({}));await page('casque');const s=()=>[...document.querySelectorAll('#bs label')].find(l=>l.textContent.includes('Son avec')).querySelector('input');
        s().click();await pause(100);const o=[s().checked,dernier('regler_batterie')[0].son];s().click();await pause(100);o.push(dernier('regler_batterie')[0].son,appels.filter(a=>a[0]=='surround'&&a[1]).length);return o""", avant=test_surround.PageTest.AVANT + BAT)
        self.assertEqual(r, [True, True, False, 0])

    def test_le_bouton_des_reglages_du_son_marche_toujours(self):
        r = jouer("Object.assign(micro,{nom:'CABLE Output',cable:true});await pause(3200);await page('parametres');[...document.querySelectorAll('#apom button')].find(b=>b.textContent.includes('réglages du son')).click();await pause(50);return dernier('surround')", avant=test_surround.PageTest.AVANT)
        self.assertEqual(r[0], "son")

    FIN = "F.assistant_etat=()=>({etape:'fin',resultat:'ok',attente:false,branche:true,branche_micro:false,changements:[]});"

    def test_batterie_muette_proposee_a_la_fin_de_l_installation(self):
        r = jouer("""recevoirAssistant(F.assistant_etat());aller('assistant');await pause(50);recevoirBatterie(bat({}));await pause(50);const o=[!!document.querySelector('#as [data-ba=oui]'),appels.some(a=>a[0]=='activer_casque')];
        document.querySelector('#as [data-ba=oui]').click();await pause(100);return [...o,dernier('activer_casque'),!!document.querySelector('#as [data-ba]')]""", avant=BAT + self.FIN)
        self.assertEqual(r, [True, False, ["u", True], False])

    def test_batterie_plus_tard_ou_casque_qui_repond(self):
        r = jouer("""recevoirAssistant(F.assistant_etat());aller('assistant');await pause(50);recevoirBatterie(bat({}));await pause(50);document.querySelector('#as [data-ba=tard]').click();await pause(50);const o=[!!document.querySelector('#as [data-ba]')];
        recevoirBatterie(bat({etat:'ok',niveau:40,charge:false,activation:{voulue:false,proposer:false}}));await pause(50);montrerX();return [...o,!!document.querySelector('#as [data-ba]'),texte('bt'),appels.some(a=>a[0]=='activer_casque')]""", avant=BAT + self.FIN)
        self.assertEqual(r, [False, False, "Batterie : 40 %", False])

    def test_batterie_inconnue_mene_a_la_question(self):
        r = jouer("recevoirBatterie(bat({}));const o=[texte('bt')];$$('bt').click();await pause(100);return [...o,document.querySelector('#pg [aria-current]')?.dataset.page,document.activeElement.id]", avant=test_surround.PageTest.AVANT + BAT)
        self.assertEqual(r, ["Batterie inconnue : activer", "casque", "avo"])

    def test_page_de_reprise_avant_la_premiere_verification(self):
        r = jouer("const o=[texte('ah'),texte('as')];SX.vb.lu=true;recevoirSurround(SX);montrerX();return [...o,texte('as')]", avant=test_surround.PageTest.AVANT + test_surround.PageTest.VB + test_surround.PageTest.REPRISE + "SX.vb.lu=false;")
        self.assertIn("Onde vérifie ta sortie", r[1]); self.assertNotIn("n'ont pas changé", r[1])
        self.assertIn("ont été remis", r[2]); self.assertIn("en arrière-plan", r[2])


class SonTest(unittest.TestCase):
    def test_l_alerte_renforcee_joue_un_son_et_rien_d_autre(self):
        with patch.object(carte, "_lancer"), patch.object(carte.winsound, "PlaySound") as joue:
            carte.montrer("Razer", 5, True, False); joue.assert_not_called()
            carte.montrer("Razer", 5, True, True); self.assertEqual(joue.call_args[0][0], "SystemExclamation")


class RepriseTest(unittest.TestCase):
    SID = "S-1-5-99-1001"

    def test_une_seule_ouverture(self):
        cle, n = (rf"Software\Onde-essai-{uuid.uuid4()}", demarrage.UNE_FOIS[1]), []
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, cle[0])
        demarrage.une_fois(cle)
        self.assertEqual([demarrage.prendre_reprise(cle=cle, oublier=lambda: n.append(1), allume=lambda: 5e9) for _ in range(2)], [True, False])  # RunOnce n'a plus rien à ouvrir
        self.assertEqual(len(n), 2)  # la tâche se retire, même si RunOnce était passé avant elle

    def lire(self, cle):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle[0]) as c:
            return winreg.QueryValueEx(c, cle[1])[0]

    def test_rien_avant_le_vrai_redemarrage(self):
        """Vu en vrai le 26/12/2026 : installé 40 s après l'allumage, Windows a lu RunOnce tout de suite, et Onde a continué sans redémarrage."""
        cle, retirees, pauses = (rf"Software\Onde-essai-{uuid.uuid4()}", demarrage.UNE_FOIS[1]), [], []
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, cle[0])
        prendre = lambda donnee, allume: demarrage.prendre_reprise(donnee, cle, lambda: retirees.append(1), lambda: allume, pauses.append)
        demarrage.une_fois(cle, lambda: 1000)
        demande = self.lire(cle); heure = demande.rpartition(" ")[2]
        self.assertFalse(prendre("", 1003))  # la tâche, session fermée puis rouverte : l'heure bouge de quelques secondes
        for _ in range(2):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle[0], 0, winreg.KEY_SET_VALUE) as c: winreg.DeleteValue(c, cle[1])  # Windows efface, puis lance
            self.assertFalse(prendre(heure, 1002)); self.assertEqual(self.lire(cle), demande)  # remise à l'identique
        self.assertEqual((retirees, pauses), ([], [2, 2]))  # la tâche reste aussi
        self.assertEqual([prendre("", 1098), prendre("", 1098)], [True, False])  # le vrai redémarrage, 98 s après l'autre : une fois

    def test_runonce_sans_tache_apres_le_redemarrage(self):
        cle = (rf"Software\Onde-essai-{uuid.uuid4()}", demarrage.UNE_FOIS[1])
        self.assertTrue(demarrage.prendre_reprise("1000", cle, lambda: None, lambda: 1500))  # Windows a déjà effacé la demande

    def test_tache_sans_droits_une_semaine_au_plus(self):
        vus = []
        class Dossier:
            def RegisterTask(self, *a): vus.append(a)
        self.assertTrue(demarrage.preparer_reprise(self.SID, Dossier))
        nom, texte, mode, _, _, session, droits = vus[0]
        n = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        x = ElementTree.fromstring(texte)
        lire = lambda c: x.find(".//t:" + c, n).text
        self.assertEqual((nom, mode, session, lire("RunLevel"), lire("DeleteExpiredTaskAfter"), lire("ExecutionTimeLimit")), ("Onde-reprise", 6, 3, "LeastPrivilege", "PT0S", "PT0S"))
        self.assertTrue(lire("Arguments").endswith("--reprise")); self.assertTrue(lire("EndBoundary")); self.assertIn(self.SID, droits)

    def test_echec_ou_utilisateur_douteux(self):
        def absent(): raise OSError
        for sid, dossier in ((self.SID, absent), ("S-1-5)(A;;FA;;;WD", lambda: self.fail("jamais demandé"))):
            with self.assertLogs("onde.demarrage", "ERROR"): self.assertFalse(demarrage.preparer_reprise(sid, dossier))
        demarrage.oublier_reprise(absent)  # rien à retirer : pas d'erreur

    def test_utilisateur_lu_dans_windows(self):
        self.assertRegex(demarrage.mon_sid(), r"^S-1-[\d-]+$")

    def test_vb_audio_ouvert_par_le_second_onde(self):
        with tempfile.TemporaryDirectory() as d:
            s = test_vbcable.Faux(); s.delegue = True
            c = vbcable.Cable(d, s)
            with patch.object(vbcable, "controler"): self.assertEqual(c.installer(), "fait")
            self.assertEqual((s.lances, s.inscrits), ([], 1))  # RunOnce reste, au cas où


class AvantRedemarrageTest(unittest.TestCase):
    """VB-CABLE installé, PC pas encore redémarré."""
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = Path(d.name)
        p = patch.object(vbcable.time, "sleep"); p.start(); self.addCleanup(p.stop)
        self.s, self.dits = test_vbcable.Faux(prend=True), []
        with patch.object(vbcable, "controler"), patch.object(vbcable.Cable, "ouvrir", lambda c: c._s.lancer(Path("x"))): self.assertEqual(self.cable().installer(), "fait")

    def cable(self): return vbcable.Cable(self.d, self.s, None, lambda *a: self.dits.append(a[0]), lambda: 0)

    def assistant(self, premiere, **d):
        if d: reglages.ecrire(self.d / "assistant.json", d)
        self.pc = test_assistant.FauxPC(installe=not premiere, casque=not premiere); self.pc.inclus = not premiere
        a = Assistant(self.d / "assistant.json", self.pc, cable=self.cable()); fenetre.accueillir(a, self.d, a._cable)
        return a

    def test_ouvert_a_la_main_l_assistant_ne_commence_pas(self):
        a = self.assistant(True)
        for geste in ("commencer", "plus_tard", "reprise", "cable_apres"): e = a.faire(geste)
        self.assertEqual((a.ouvert_au_lancement(), e["attend_cable"], e["reprise"], e["etape"], self.dits), (True, True, False, "accueil", []))
        a.faire("cable_redemarrer"); self.assertEqual([x for x in self.pc.journal if x[0] in ("reprendre", "redemarrer")], [("reprendre",), ("redemarrer",)])
        self.s.demarre += 98; a = self.assistant(True)
        e = a.etat(); self.assertEqual((e["attend_cable"], e["reprise"]), (False, True))
        a.faire("reprise"); self.assertEqual((a.etat()["reprise"], a.faire("commencer")["etape"]), (False, "apo"))  # et il continue

    def test_onde_deja_regle_reste_utilisable(self):
        a = self.assistant(False, etape="fin", resultat="ok", version=__version__)
        self.assertTrue(a.ouvert_au_lancement())
        self.assertEqual((a.faire("cable_apres")["attend_cable"], a.ouvert_au_lancement()), (False, False))

    def test_plus_tard_le_son_reste_au_casque_sans_rien_dire(self):
        c = self.cable(); c.garder_le_son()
        self.assertEqual((self.s.par_defaut, c.etat()["remis"], c.etat()["a_redemarrer"], self.dits), (test_vbcable.TOUS, "", True, []))
        self.s.par_defaut = dict(test_vbcable.PRIS)  # Windows recommence après la fin de l'installeur : pas un choix de l'utilisateur
        self.s.demarre += 98; c = self.cable(); c.suivre()
        self.assertEqual((self.s.par_defaut, c.etat()["remis"]), (test_vbcable.TOUS, "Ta sortie et ton micro ont été remis"))


@unittest.skipUnless(NAVIGATEUR, "ni Chrome ni Edge")
class PageAvantRedemarrageTest(unittest.TestCase):
    PAGE = "let AE={etape:'%s',attente:false,montrer:%s,reprise:false,attend_cable:true,resultat:'ok',branche:true,branche_micro:false,changements:[]};F.assistant_etat=()=>AE;F.assistant_faire=a=>(AE={...AE,attend_cable:a!='cable_apres'});"

    def test_page(self):
        lire = "const o=[texte('ah'),[...document.querySelectorAll('#as [data-as]')].map(b=>b.dataset.as).join(' ')];"
        self.assertEqual(jouer(lire + "aller('casque');await pause(100);return [...o,!!$$('as').offsetHeight]", avant=self.PAGE % ("accueil", "true")), ["Redémarre le PC pour finir", "cable_redemarrer", True])
        self.assertEqual(jouer(lire + "document.querySelector('[data-as=cable_apres]').click();await pause(100);return [...o,!!$$('as').offsetHeight]", avant=self.PAGE % ("fin", "false")), ["Redémarre le PC pour finir", "cable_redemarrer cable_apres", False])


class JournalTest(unittest.TestCase):
    def test_ouvert_une_fois(self):
        racine = logging.getLogger("onde"); avant, niveau = list(racine.handlers), racine.level
        def rendre():
            for h in [h for h in racine.handlers if h not in avant]: h.close(); racine.removeHandler(h)
            racine.setLevel(niveau)
        with tempfile.TemporaryDirectory() as d:
            try:
                journal.ouvrir(Path(d)); journal.ouvrir(Path(d))
                self.assertEqual(len(racine.handlers), len(avant) + 1)
                try: open(r"C:\Users\Camille\Jeux secrets\x.txt")
                except OSError: logging.getLogger("onde.essai").exception("Refus pour %s, %s", "{0.0.0.00000000}.{11111111-2222-3333-4444-555555555555}", "S-1-5-99-1001")
                with patch.dict("os.environ", USERNAME="Camille", COMPUTERNAME="PC-SALON"): logging.getLogger("onde.essai").warning("camille sur PC-SALON, D:/Jeux/a b.exe")
                lu = (Path(d) / journal.FICHIER).read_text("utf-8")
                self.assertIn("Windows démarré depuis", lu); self.assertIn("FileNotFoundError", lu); self.assertIn("<nom> sur <nom>, <chemin>", lu)
                self.assertNotRegex(lu, r"(?i)camille|jeux|1111|S-1-5|[a-z]:[\\/]")
            finally: rendre()


if __name__ == "__main__":
    unittest.main()
