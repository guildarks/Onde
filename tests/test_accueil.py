"""Page Accueil, dans la vraie page : activités, trois curseurs, balance, et réglages de la 0.46.3 gardés."""
import unittest

from onde.profils import FOURNIS, FREQUENCES, MICRO
from tests.vraie_page import NAVIGATEUR, jouer

TYPES = ["lowshelf"] + ["peaking"] * 8 + ["highshelf"]


def bandes(gains):
    return [{"f": f, "g": g, "q": 1, "t": t} for f, g, t in zip(FREQUENCES, gains, TYPES)]


def reglages(vue="egaliseur", **plus):
    """Un reglages.json de la 0.46.3, avec un profil personnel, une bande modifiée en Avancé et une association."""
    b = bandes([0] * 10)
    b[4] = {"f": 640, "g": -3.5, "q": 2.4, "t": "peaking"}
    return {"mode": "adv", "by": False, "spec": True, "sel": 4, "preset": "Mon jeu", "mine": {"Mon jeu": b}, "b": b,
            "fx": [[True, 30], [False, 40], [False, 35]], "voix": "claire",
            "micro": {"mode": "simple", "by": False, "spec": True, "sel": 0, "preset": "Naturelle", "mine": {}, "b": bandes(MICRO["Naturelle"]),
                      "fx": [[False, 0], [False, 40], [False, 0]], "voix": "claire", "k": 100, "ref": list(MICRO["Naturelle"])},
            "ecoute": 35,
            "auto": {"on": True, "regles": [{"exe": "wow.exe", "nom": "World of Warcraft", "casque": "MMO et raid", "micro": None}], "avant": {}, "par": {}, "gardes": []},
            "vue": vue, "apoVus": {"casque": ["Casque"], "micro": ["Micro"]}, "discord": {"n": 0, "faits": [], "fait": False}, "calTard": False, **plus}


@unittest.skipUnless(NAVIGATEUR, "ni Chrome ni Edge")
class AccueilTest(unittest.TestCase):
    def test_nouvelle_installation_ouvre_l_accueil_apres_l_assistant(self):
        r = jouer("return[texte('tp'),!$$('acc').hidden,$$('pg').children[0].dataset.page]")
        self.assertEqual(r, ["Accueil", True, "accueil"])
        r = jouer("const a=texte('tp');document.querySelector('[data-as=accueil]').click();await pause(50);return[a,texte('tp'),document.activeElement.dataset.ac]",
                  avant="F.assistant_etat=()=>({etape:'fin',resultat:'ok',attente:true,seul:false,montrer:true,branche:true});"
                        "setTimeout(()=>recevoirAssistant({etape:'fin',resultat:'ok',attente:false,branche:true}),200);")
        self.assertEqual(r, ["Installation", "Accueil", "jeu"])

    def test_mise_a_jour_depuis_la_0_46_3(self):
        avant = reglages()
        r = jouer("const v=texte('tp');await page('volumes');return[v,dernier('enregistrer')[0],dernier('appliquer')[0].b,dernier('appliquer_micro')[0].b]", avant)
        self.assertEqual(r[0], "Égaliseur")  # la page de la dernière fois
        self.assertEqual({k: r[1][k] for k in avant if k not in ("vue", "discord")}, {k: v for k, v in avant.items() if k not in ("vue", "discord")})
        self.assertEqual((r[2], r[3]), (avant["b"], avant["micro"]["b"]))

    def test_chaque_activite(self):
        r = jouer("""const o={};for(const k of['jeu','musique','film','appel']){document.querySelector(`[data-ac=${k}]`).click();await pause(300);const s=dernier('enregistrer')[0];
 o[k]=[s.preset,s.b.map(b=>b.g),s.micro.preset,V.canaux.jeu.vol,V.canaux.chat.vol,document.querySelector('#act [aria-pressed=true]').dataset.ac,s.act]}return o""", reglages("accueil"))
        for cle, profil, jeu, chat, micro in (("jeu", "MMO et raid", 100, 80, "Naturelle"), ("musique", "Musique", 100, 100, "Naturelle"),
                                              ("film", "Cinéma", 100, 60, "Naturelle"), ("appel", "Voix claire", 40, 100, "Discord claire")):
            with self.subTest(cle):
                self.assertEqual(r[cle], [profil, list(FOURNIS[profil]), micro, jeu, chat, cle, cle])

    def test_les_trois_curseurs_changent_les_dix_bandes(self):
        r = jouer("""const c=i=>document.querySelector(`[data-a3="${i}"]`);glisser(c(0),4);await pause(50);const g=gains();glisser(c(2),-2);await pause(50);const h=gains(),n=$$('ap1').value;
 glisser(c(0),0);glisser(c(2),0);await pause(50);const z=gains();glisser(c(1),8);await page('egaliseur');const e=[...document.querySelectorAll('#fad input')].map(x=>+x.value);
 $$('un').click();await pause(50);await page('accueil');return{g,h,n,z,e,s:c(1).value,apres:gains()}""", reglages("accueil"))
        avant = [0, 0, 0, 0, -3.5, 0, 0, 0, 0, 0]
        self.assertEqual(r["g"], [4, 4, 2.5, 0.5, -3.5, 0, 0, 0, 0, 0])
        self.assertEqual(r["h"], [4, 4, 2.5, 0.5, -3.5, 0, 0, -1, -2, -2])
        self.assertEqual((r["n"], r["z"]), ("", avant))
        self.assertEqual(r["e"], [0, 0, -1, -1.5, -2.5, 5, 8, 5.5, 1, 0])  # l'Égaliseur montre les mêmes bandes
        self.assertEqual((r["apres"], r["s"]), (avant, "0"))  # « Annuler » vaut aussi pour eux

    def test_curseurs_jamais_au_dela_de_12_db(self):
        r = jouer("glisser(document.querySelector('[data-a3=\"0\"]'),8);await pause(50);return gains()", reglages("accueil", preset="", b=bandes([11] * 10)))
        self.assertEqual(max(r), 12)

    def test_balance(self):
        r = jouer("""const o={};for(const v of[-100,-40,0,60,100]){glisser($$('ab1'),v);await pause(120);o[v]=[V.canaux.jeu.vol,V.canaux.chat.vol,+$$('ab1').value]}
 glisser($$('ab1'),-40);$$('abc').click();await pause(120);o.centre=[V.canaux.jeu.vol,V.canaux.chat.vol,+$$('ab1').value];o.media=V.canaux.media.vol;o.general=V.general.vol;return o""", reglages("accueil"))
        self.assertEqual(r, {"-100": [100, 0, -100], "-40": [100, 60, -40], "0": [100, 100, 0], "60": [40, 100, 60], "100": [0, 100, 100],
                             "centre": [100, 100, 0], "media": 60, "general": 50})

    def test_un_choix_de_l_accueil_compte_comme_un_choix_a_la_main(self):
        r = jouer("""recevoirApplis({n:1,ouvertes:['wow.exe']});await pause(50);const pose=dernier('enregistrer')[0].preset;
 document.querySelector('[data-ac=musique]').click();await pause(50);recevoirApplis({n:2,ouvertes:['wow.exe','autre.exe']});await pause(50);const pendant=dernier('enregistrer')[0].preset;
 recevoirApplis({n:3,ouvertes:[]});await pause(50);return[pose,pendant,dernier('enregistrer')[0].preset]""", reglages("accueil"))
        self.assertEqual(r, ["MMO et raid", "Musique", "Mon jeu"])  # puis le réglage d'avant revient, comme depuis l'Égaliseur

    def test_style_de_voix_et_micro(self):
        r = jouer("""[...$$('av1').children].find(b=>b.textContent=='Radio').click();$$('amk').click();await pause(100);
 return[dernier('enregistrer')[0].micro.preset,dernier('couper_micro'),texte('amk'),texte('mc')]""", reglages("accueil"))
        self.assertEqual(r, ["Radio", [True], "Remettre mon micro", "Micro coupé"])


if __name__ == "__main__":
    unittest.main()
