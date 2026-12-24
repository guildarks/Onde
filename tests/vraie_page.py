"""Ouvre la vraie page d'Onde dans Chrome ou Edge, sans fenêtre et sans Windows derrière : un faux Python répond et note les appels."""
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import onde

WEB = Path(onde.__file__).parent / "web"
NAVIGATEUR = next((p for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") for s in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe")
                   if (p := Path(os.environ.get(v, "")) / s).is_file()), None)

FAUX = """
const REG=%s,appels=[],erreurs=[];window.onerror=(m,f,l,c)=>{erreurs.push(m+' '+l+':'+c)};window.onunhandledrejection=e=>erreurs.push(String(e.reason));
const sortie={nom:'Casque',guid:'{c}',apo:true,mode:'SFX/MFX',ecran:false,autres:[],communication:{meme:true,nom:'Casque',apo:true}},micro={nom:'Micro',guid:'{m}',apo:true,mode:'SFX',appels:null};
const V={pret:true,visible:true,alerte:'',canaux:{jeu:{vol:100,muet:false},chat:{vol:80,muet:false},media:{vol:60,muet:false}},general:{vol:50,muet:false},applis:[]};
const MIC={n:1,present:true,coupe:false,defaut:false,partiel:false,reste:false,raccourci:'',refus:''};
const F={etat:()=>({reglages:REG,sortie,micro,dossier:'',branche:true,micro_branche:true,usine:[],commentees:false,en_pause:false,radio:null,correction:null,ma_voix:null}),
 assistant_etat:()=>({etape:'fin',resultat:'ok',attente:false,branche:true,branche_micro:true}),volumes:()=>V,
 appliquer:()=>({preampli:0,effets:[],basses:null,causes:[]}),appliquer_micro:()=>({preampli:-6,effets:[]}),
 regler_canal:(k,c)=>(Object.assign(V.canaux[k],c),{}),regler_general:c=>(Object.assign(V.general,c),{}),sorties:()=>({sortie,micro,applis:null,batterie:null,radio:null,correction:null,ma_voix:null}),
 coupure_micro:()=>({...MIC}),couper_micro:o=>({...Object.assign(MIC,{n:MIC.n+1,coupe:o,defaut:o})}),surveiller:()=>({}),maj:()=>({possible:false}),ecrans:()=>({ecrans:[]}),fermeture:()=>({garder:true,egaliseur:false}),demarrage:()=>({actif:false})};
window.pywebview={api:new Proxy({},{get:(_,k)=>typeof k=='string'?async(...a)=>{a=structuredClone(a);appels.push([k,...a]);return structuredClone(F[k]?F[k](...a):{})}:undefined})};
const $$=i=>document.getElementById(i),pause=ms=>new Promise(r=>setTimeout(r,ms)),dernier=n=>appels.filter(a=>a[0]==n).at(-1)?.slice(1),texte=i=>$$(i).textContent.replaceAll('\\u00a0',' ');
const page=async v=>{document.querySelector(`#pg [data-page=${v}]`).click();await pause(50)},glisser=(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}))};
const gains=()=>dernier('enregistrer')[0].b.map(b=>b.g),opter=(e,v)=>{e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))};
"""
SUITE = """
(async()=>{let r;try{await pause(300);r=await(async()=>{%s})()}catch(e){erreurs.push(e.stack)}
const p=document.createElement('pre');p.id='resultat';p.textContent=JSON.stringify({r,erreurs});document.body.append(p)})();
"""


def jouer(scenario, reglages=None, avant="", image=None, taille=(1200, 860)):
    """Rend ce que renvoie ce scénario JavaScript. avant : change le faux Python (F, V, MIC). image : capture d'écran, en plus."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        web = Path(d) / "web"
        shutil.copytree(WEB, web)
        t = (web / "index.html").read_text("utf-8")
        i, f = t.index("<script>"), t.index("</body>")
        t = t[:i] + "<script>" + FAUX % json.dumps(reglages).replace("</", "<\\/") + avant + "</script>" + t[i:f] + "<script>" + SUITE % scenario + "</script>" + t[f:]
        (web / "index.html").write_text(t, "utf-8")
        commande = [str(NAVIGATEUR), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={d}/profil",
                    f"--window-size={taille[0]},{taille[1]}", "--virtual-time-budget=12000"]
        sortie = subprocess.run([*commande, "--dump-dom", (web / "index.html").as_uri()], capture_output=True, timeout=60).stdout.decode("utf-8", "replace")
        if image:
            subprocess.run([*commande, f"--screenshot={image}", (web / "index.html").as_uri()], capture_output=True, timeout=60)
    trouve = re.search(r'<pre id="resultat">(.*?)</pre>', sortie, re.S)
    if not trouve:
        raise AssertionError("La page n'a pas fini le scénario.")
    lu = json.loads(html.unescape(trouve[1]))
    if lu["erreurs"]:
        raise AssertionError(lu["erreurs"])
    return lu.get("r")
