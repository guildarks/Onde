//! Veille du surround : lancée par Onde dès qu'un jeu vise VB-CABLE, elle dort tant qu'Onde est ouvert.
//! Onde quitté ou planté, elle rend leur sortie aux jeux dès que Windows l'accepte (jeu ouvert, avec du son), relie au casque ceux qui
//! jouent encore dans le câble, et s'arrête quand il n'en reste aucun. Elle ne touche ni aux jeux ni à leurs fichiers.
//!
//!   onde-surround --garde FICHIER     --session FICHIER : à l'ouverture de session
//! FICHIER, une information par ligne, séparée par des tabulations ; écrit par Onde, et par la veille seulement quand Onde est fermé :
//!   demarrage AGE (secondes depuis le démarrage de Windows, à l'écriture) | cable ID | casque ID | icone CHEMIN | onde VERROU NOM PROGRAMME ARGUMENT… | reprise CLE VALEUR
//!   jeu EXE NOM SORTIE_D_AVANT PID_DEJA_RENDU CHEMIN_NT
use crate::windows::*;
use std::ptr::null_mut;
use std::time::{Duration, Instant};

pub const MEMOIRE: &str = r"Software\Microsoft\Multimedia\Audio\DefaultEndpoint";

#[derive(Clone, Debug, PartialEq, Default)] pub struct Jeu { pub exe: String, pub nom: String, pub avant: String, pub rendu: u32, pub nt: String }
#[derive(Clone, Debug, PartialEq, Default)] pub struct Etat { pub demarrage: f64, pub cable: String, pub casque: String, pub icone: String, pub onde: Vec<String>, pub reprise: Vec<String>, pub jeux: Vec<Jeu> }

impl Etat {
    pub fn lire(texte: &str) -> Etat {
        let mut e = Etat::default();
        for l in texte.lines() {
            let c: Vec<String> = l.split('\t').map(str::to_string).collect();
            match (c[0].as_str(), c.len()) {
                ("demarrage", 2) => e.demarrage = c[1].parse().unwrap_or(0.0),
                ("cable", 2) => e.cable = c[1].clone(), ("casque", 2) => e.casque = c[1].clone(), ("icone", 2) => e.icone = c[1].clone(),
                ("onde", 4..) => e.onde = c[1..].to_vec(), ("reprise", 3) => e.reprise = c[1..].to_vec(),
                ("jeu", 6) => e.jeux.push(Jeu { exe: c[1].to_lowercase(), nom: c[2].clone(), avant: c[3].clone(), rendu: c[4].parse().unwrap_or(0), nt: c[5].clone() }),
                _ => {}
            }
        }
        e
    }
    pub fn texte(&self) -> String {
        let mut t = format!("demarrage\t{}\ncable\t{}\ncasque\t{}\nicone\t{}\nonde\t{}\nreprise\t{}\n", self.demarrage, self.cable, self.casque, self.icone, self.onde.join("\t"), self.reprise.join("\t"));
        for j in &self.jeux { t += &format!("jeu\t{}\t{}\t{}\t{}\t{}\n", j.exe, j.nom, j.avant, j.rendu, j.nt); }
        t
    }
}

fn charger(f: &str) -> Option<Etat> { std::fs::read_to_string(f).ok().map(|t| Etat::lire(&t)) }
fn garder(f: &str, e: &Etat) { let n = format!("{f}.garde"); if std::fs::write(&n, e.texte()).is_ok() { let _ = std::fs::rename(&n, f); } }

pub fn nom_cle(nt: &str) -> String { format!("{MEMOIRE}\\{:x}_0", nt.encode_utf16().fold(0u32, |h, c| h.wrapping_mul(33).wrapping_add(c as u32))) }
pub fn chemin_sortie(id: &str) -> String { format!(r"\\?\SWD#MMDEVAPI#{id}#{{e6327cad-dcec-4949-ae8a-991e976a79d2}}") }

/// Remplace dans le registre le renvoi de ce jeu vers ce câble par sa sortie d'avant, et ne touche à rien d'autre. Comme aiguillage.effacer_trace.
fn effacer_trace(nt: &str, cable: &str, avant: &str) {
    if nt.is_empty() || cable.is_empty() { return; }
    let (cle, voulu) = (nom_cle(nt), chemin_sortie(cable).to_lowercase());
    for r in ["000_000", "001_000"] { if lire_texte(&cle, r).is_some_and(|v| v.to_lowercase() == voulu) {
        if avant.is_empty() { effacer_valeur(&cle, r); } else { ecrire_texte(&cle, r, &chemin_sortie(avant)); }
        effacer_valeur(&cle, &format!("{r}_p"));
    } }
}

/// Secondes depuis le démarrage de Windows. Pas l'heure : une horloge corrigée ferait croire à un redémarrage.
fn age() -> f64 { unsafe { GetTickCount64() as f64 / 1000.0 } }
fn moi() -> String { std::env::current_exe().map(|p| p.display().to_string()).unwrap_or_default() }

/// Ouverture de session. Windows redémarré : sa mémoire est vide, il ne reste qu'à effacer les traces. Sinon, la veille reprend.
pub fn session(f: &str) {
    let Some(e) = charger(f) else { return };
    for j in &e.jeux { effacer_trace(&j.nt, &e.cable, &j.avant); }
    if age() < e.demarrage { let _ = std::fs::remove_file(f); return; }
    let _ = std::process::Command::new(moi()).args(["--garde", f]).spawn(); // à part : Windows attend la fin de ce qu'il lance ici
}

/// Ce que Windows dit à cet instant.
struct Vu { processus: Vec<(u32, u32, String)>, sonnent: Vec<u32>, cable: Vec<u32> }
impl Vu {
    fn lire(cable: &str) -> Vu { Vu { processus: processus(), sonnent: sessions(None), cable: sessions(Some(cable)) } }
    /// Premier programme de ce nom, celui qui a lancé les autres.
    fn pid(&self, exe: &str) -> Option<u32> {
        let p: Vec<_> = self.processus.iter().filter(|p| p.2 == exe).collect();
        p.iter().find(|x| !p.iter().any(|y| y.0 == x.1)).map(|x| x.0)
    }
    fn famille(&self, pid: u32) -> Vec<u32> {
        let mut f = vec![pid]; let mut i = 0;
        while i < f.len() { for p in &self.processus { if p.1 == f[i] && !f.contains(&p.0) { f.push(p.0); } } i += 1; }
        f
    }
    fn parmi(&self, pid: u32, pids: &[u32]) -> bool { self.famille(pid).iter().any(|p| pids.contains(p)) }
}

pub fn veiller(f: &str) {
    preparer();
    let stop = unsafe {
        let (stop, seule) = (CreateEventW(null_mut(), 1, 0, large(&local("Onde-garde-fin")).as_ptr()), CreateMutexW(null_mut(), 0, large(&local("Onde-garde")).as_ptr()));
        // Une seule veille : la nouvelle remplace l'ancienne. WAIT_ABANDONED (0x80) : l'ancienne est morte.
        if WaitForSingleObject(seule, 0) == 0x102 { SetEvent(stop); if WaitForSingleObject(seule, 5000) == 0x102 { return; } }
        ResetEvent(stop); stop
    };
    let (mut icone, mut liaison, mut dernier): (Option<Icone>, Option<std::process::Child>, Instant) = (None, None, Instant::now() - Duration::from_secs(9));
    let (mut calme, mut absents, mut inscrit, mut essai) = (0, 0, false, Instant::now() - Duration::from_secs(9));
    let finir = |l: &mut Option<std::process::Child>| if let Some(mut c) = l.take() { use std::io::Write; if let Some(mut s) = c.stdin.take() { let _ = s.write_all(b"fin\n"); } let _ = c.wait(); };
    loop {
        if let Some(i) = &icone {
            match i.choix() {
                Some(Choix::Ouvrir) => { if let Some(e) = charger(f) { if e.onde.len() > 2 { let _ = std::process::Command::new(&e.onde[2]).args(&e.onde[3..]).spawn(); } } }
                Some(Choix::Arreter) => {
                    let Some(e) = charger(f) else { return };
                    let nom = e.onde.get(1).cloned().unwrap_or_default();
                    if i.confirmer(&format!("{} joue encore dans VB-CABLE.\n\nSi tu arrêtes le surround maintenant, ce jeu peut rester muet jusqu'au redémarrage de Windows, ou jusqu'à ce que tu rouvres {nom}.\n\nArrêter quand même ?", noms(&e)), "Arrêter le surround") {
                        for j in &e.jeux { effacer_trace(&j.nt, &e.cable, &j.avant); }
                        if e.reprise.len() == 2 { effacer_valeur(&e.reprise[0], &e.reprise[1]); }
                        finir(&mut liaison); arreter_liaison(); return; // le fichier reste : Onde réparera à son ouverture
                    }
                }
                None => {}
            }
        }
        if unsafe { attendre(stop, if icone.is_some() { 100 } else { 1000 }) } { return; } // Onde, ou une autre veille, prend la suite
        if dernier.elapsed() < Duration::from_millis(950) { continue; }
        dernier = Instant::now();
        let Some(mut e) = charger(f) else { absents += 1; if absents > 3 { return; } continue }; absents = 0;
        let ici = e.onde.first().is_some_and(|v| verrou_pris(v));
        if ici { icone = None; if e.jeux.is_empty() { return; } continue; } // Onde s'occupe de tout
        let avant = e.clone();
        for j in &e.jeux { effacer_trace(&j.nt, &e.cable, &j.avant); }
        let vu = Vu::lire(&e.cable);
        let mut a_relier = None;
        e.jeux.retain_mut(|j| {
            let pid = vu.pid(&j.exe);
            if j.rendu != 0 && !vu.processus.iter().any(|p| p.0 == j.rendu) { return false; } // rendu, et fermé depuis
            let Some(p) = pid else { return true };
            if j.rendu == 0 && vu.parmi(p, &vu.sonnent) && rendre(p, &e.cable, &j.avant) { j.rendu = p; }
            let dedans = vu.parmi(p, &vu.cable);
            if dedans && a_relier.is_none() { a_relier = Some(p); }
            j.rendu == 0 || dedans || { calme += 1; calme < 4 } // trois secondes sans rien dans le câble : le jeu a suivi
        });
        if a_relier.is_some() { calme = 0; }
        if calme >= 4 { finir(&mut liaison); calme = 0; } // il a suivi : sinon on l'entendrait deux fois, tant qu'un autre jeu de la liste attend
        if let Some(c) = &mut liaison { if !matches!(c.try_wait(), Ok(None)) { liaison = None; } }
        match a_relier {
            Some(p) if liaison.is_none() && !verrou_pris(&local("Onde-surround")) && active(&e.casque) && essai.elapsed() > Duration::from_secs(1) => {
                essai = Instant::now();
                liaison = std::process::Command::new(moi()).args([p.to_string(), e.casque.clone()]).stdin(std::process::Stdio::piped()).stdout(std::process::Stdio::null()).spawn().ok();
            }
            None if liaison.is_some() && calme == 0 => finir(&mut liaison),
            _ => {}
        }
        if e.onde.first().is_some_and(|v| verrou_pris(v)) { continue; } // Onde vient de s'ouvrir : le fichier est à lui
        if e.jeux.is_empty() {
            finir(&mut liaison); let _ = std::fs::remove_file(f);
            if e.reprise.len() == 2 { effacer_valeur(&e.reprise[0], &e.reprise[1]); }
            return;
        }
        if e != avant { garder(f, &e); }
        if !inscrit && e.reprise.len() == 2 { inscrit = ecrire_texte(&e.reprise[0], &e.reprise[1], &format!("\"{}\" --session \"{f}\"", moi())); }
        let texte = format!("Surround encore actif pour {}", noms(&e));
        match &mut icone { Some(i) => i.texte(&texte), None => icone = Icone::poser(&e.icone, &texte, e.onde.get(1).map_or("Onde", |n| n)) }
    }
}

fn noms(e: &Etat) -> String { e.jeux.iter().map(|j| j.nom.as_str()).collect::<Vec<_>>().join(", ") }
fn arreter_liaison() { unsafe { let s = CreateEventW(null_mut(), 1, 0, large(&local("Onde-surround-fin")).as_ptr()); if verrou_pris(&local("Onde-surround")) { SetEvent(s); } } }

/// Vrai si Windows n'envoie plus ce jeu ouvert dans le câble. Un choix fait entre-temps dans Windows est respecté.
fn rendre(pid: u32, cable: &str, avant: &str) -> bool {
    let Some(a) = Aiguillage::ouvrir() else { return false };
    match a.lire(pid) { Some(s) if s.to_lowercase() != chemin_sortie(cable).to_lowercase() => true, Some(_) => a.ecrire(pid, &if avant.is_empty() { String::new() } else { chemin_sortie(avant) }), None => false }
}

#[cfg(test)] mod essais {
    use super::*;
    #[test] fn fichier_relu_a_l_identique() {
        let e = Etat { demarrage: 12.5, cable: "{c}".into(), casque: "{h}".into(), icone: "i".into(), onde: vec!["V".into(), "Onde".into(), "o.exe".into(), "--x".into()], reprise: vec!["K".into(), "N".into()],
            jeux: vec![Jeu { exe: "jeu.exe".into(), nom: "Mon jeu".into(), avant: "".into(), rendu: 0, nt: r"\Device\X\Jeu.exe".into() }] };
        assert_eq!(Etat::lire(&e.texte()), e);
        assert_eq!(Etat::lire("jeu\tcassé\n\n\tx\nonde\n"), Etat::default());
    }
    #[test] fn nom_de_cle_de_windows() { // relevé dans un vrai registre
        assert!(nom_cle(r"\Device\HarddiskVolume3\Program Files\VoiceAttack\VoiceAttack.exe").ends_with(r"\64253a88_0"));
    }
    #[test] fn le_premier_programme_et_ses_enfants() {
        let v = Vu { processus: vec![(5, 1, "jeu.exe".into()), (6, 5, "jeu.exe".into()), (7, 6, "son.exe".into())], sonnent: vec![7], cable: vec![] };
        assert_eq!(v.pid("jeu.exe"), Some(5)); assert!(v.parmi(5, &v.sonnent)); assert!(!v.parmi(5, &v.cable)); assert_eq!(v.pid("x.exe"), None);
    }
}
