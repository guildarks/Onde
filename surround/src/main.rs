//! Liaison du surround d'Onde : prend les 8 canaux d'un jeu, en fait 2, les joue dans le casque. Le son n'est ni gardé ni écrit.
//! Le jeu joue dans VB-CABLE, seulement pour qu'il voie une sortie 7.1 ; il est lu à la source, car le câble retient environ 100 ms.
//!
//!   onde-surround PID SORTIE       ordres sur l'entrée : « surround 0|1 », « fin » ; état en JSON sur la sortie, quatre fois par seconde
//!   onde-surround --fichier 0|1|N   pour les tests : 8 canaux float32 sur l'entrée, 2 sur la sortie
//!   onde-surround --garde|--session FICHIER   veille, voir garde.rs
//! Codes de fin : 0 demandé, 2 jeu illisible, 3 casque absent, 4 mauvais format, 5 appareil perdu.
//! Si Onde disparaît sans dire « fin », la liaison continue tant que le jeu est ouvert et ne s'est pas tu une minute ; ensuite, la veille la relance au besoin.
#![cfg_attr(not(test), windows_subsystem = "windows")]
mod garde;
mod son;
mod windows;
use son::*;
use std::io::{BufRead, Read, Write};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering::Relaxed};
use windows::*;

static VOULU: AtomicBool = AtomicBool::new(true);
static FIN: AtomicBool = AtomicBool::new(false);
static SEUL: AtomicBool = AtomicBool::new(false);
static RECU: AtomicU32 = AtomicU32::new(0);
static TROUS: AtomicU32 = AtomicU32::new(0);
static RETARD: AtomicU32 = AtomicU32::new(0); // centièmes de ms
static BAISSE: AtomicU32 = AtomicU32::new(0); // centièmes de dB
static ECART: AtomicU64 = AtomicU64::new(0); // f64 : ppm
const PLEIN: usize = 9600; // au-delà, la liaison a pris trop de retard : on saute

fn main() {
    #[cfg(target_arch = "x86_64")]
    #[allow(deprecated)]
    unsafe { use std::arch::x86_64::*; _mm_setcsr(_mm_getcsr() | 0x8040); } // les nombres minuscules coûtent cher
    let a: Vec<String> = std::env::args().skip(1).collect();
    if a.len() == 2 && a[0] == "--fichier" { return fichier(&a[1]); }
    if a.len() == 2 && a[0] == "--garde" { return garde::veiller(&a[1]); }
    if a.len() == 2 && a[0] == "--session" { return garde::session(&a[1]); }
    let (Some(Ok(pid)), Some(sortie), 2) = (a.first().map(|p| p.parse::<u32>()), a.get(1).cloned(), a.len()) else { std::process::exit(4) };
    let (stop, unique) = unsafe { (CreateEventW(std::ptr::null_mut(), 1, 0, large(&local("Onde-surround-fin")).as_ptr()), CreateMutexW(std::ptr::null_mut(), 0, large(&local("Onde-surround")).as_ptr())) };
    unsafe { // une seule liaison : l'ancienne, laissée par un Onde disparu, s'arrête d'abord
        if WaitForSingleObject(unique, 0) == 0x102 { SetEvent(stop); if WaitForSingleObject(unique, 3000) == 0x102 { std::process::exit(5); } }
        ResetEvent(stop);
    }
    std::thread::spawn(ordres);
    std::thread::spawn(|| loop {
        let l = format!("{{\"recu\": {}, \"trous\": {}, \"retard\": {:.1}, \"baisse\": {:.1}, \"ecart\": {:.0}}}\n", RECU.load(Relaxed), TROUS.load(Relaxed), RETARD.load(Relaxed) as f32 / 100.0, BAISSE.swap(0, Relaxed) as f32 / 100.0, f64::from_bits(ECART.load(Relaxed)));
        let mut s = std::io::stdout().lock();
        if s.write_all(l.as_bytes()).and_then(|_| s.flush()).is_err() { return; }
        drop(s); std::thread::sleep(std::time::Duration::from_millis(250));
    });
    let stop = stop as usize;
    let code = std::thread::spawn(move || { preparer(); match relier(pid, &sortie, stop as P) { Ok(()) => 0, Err((c, p)) => { eprintln!("{p:?}"); c } } }).join().unwrap_or(5);
    std::process::exit(code);
}

fn ordres() {
    for l in std::io::stdin().lock().lines() {
        match l.as_deref().map(str::trim) { Ok("surround 1") => VOULU.store(true, Relaxed), Ok("surround 0") => VOULU.store(false, Relaxed), Ok("fin") => return FIN.store(true, Relaxed), Ok(_) => {}, Err(_) => break }
    }
    SEUL.store(true, Relaxed);
}

fn relier(pid: u32, sortie: &str, stop: P) -> Result<(), (i32, Panne)> {
    let entree = Flux::ouvrir_appli(pid).map_err(|p| (2, p))?;
    let casque = Flux::ouvrir(sortie).map_err(|p| (match p { Panne::Absent => 3, Panne::Format(_) => 4, Panne::Perdu(_) => 5 }, p))?;
    let perdu = |p| (5, p);
    let base = 48000.0 / casque.hz as f64;
    let (mut t, mut l) = (Traitement::new(), Lecteur::new(base));
    let (mut brut, mut pret, mut y) = (Vec::<f32>::with_capacity(96000), Vec::<[f32; 2]>::with_capacity(12000), Vec::<[f32; 2]>::with_capacity(4800));
    // cible : trames laissées dans le tampon du casque ; marge : trames gardées dans la file. Les deux ne montent qu'après un vrai manque.
    let (mut cible, mut marge) = (casque.periode + casque.periode / 4, 96.0f64);
    let (mut integ, mut bas, mut tours, mut coule, mut gain) = (0.0f64, f64::MAX, 0, false, 0.0f32);
    let (mut ecrites, mut ref_t, mut ref_j, mut muet, mut attente) = (0.0f64, 0.0, 0.0, 0.0f64, 0u32);
    let (mut correction, mut tari, depart) = (0.0f64, -1.0f64, heure());
    y.resize(cible.min(casque.tampon), [0.0; 2]); casque.jouer(&y).map_err(perdu)?; ecrites += y.len() as f64;
    entree.demarrer().map_err(perdu)?; casque.demarrer().map_err(perdu)?;
    let mut avant = heure();
    let jeu = unsafe { OpenProcess(0x10_0000, 0, pid) }; // seulement pour attendre sa fin
    loop {
        if unsafe { WaitForSingleObject(casque.evenement, 200) } != 0 { attente += 1; if attente > 10 { return Err((5, Panne::Perdu(0))); } casque.en_attente().map_err(perdu)?; continue; }
        attente = 0;
        if FIN.load(Relaxed) || unsafe { WaitForSingleObject(stop, 0) } == 0 { return Ok(()); }
        let maintenant = heure(); let passe = maintenant - avant; avant = maintenant;
        t.vouloir(VOULU.load(Relaxed));
        brut.clear(); pret.clear();
        let (n, _) = entree.capter(&mut brut).map_err(perdu)?;
        if n > 0 { t.traiter(&brut, &mut pret); l.file.extend(pret.iter()); } else { t.silence((passe * 48000.0) as u32); }
        // Le jeu est là : on attend d'avoir de quoi tenir, puis on lit.
        let besoin = casque.periode as f64 * base;
        if !coule && n > 0 && l.reste() as f64 >= besoin + marge { let trop = (besoin + marge) as usize + 64; l.vider(trop); coule = true;
            // Repris aussitôt : c'était un vrai manque. Sinon, le jeu s'était tu.
            if maintenant - tari < 0.2 { TROUS.fetch_add(1, Relaxed); marge = (marge + 96.0).min(1440.0); }
            bas = f64::MAX; tours = 0; gain = 0.0; }
        if l.reste() > PLEIN { l.vider(besoin as usize + marge as usize); TROUS.fetch_add(1, Relaxed); gain = 0.0; bas = f64::MAX; tours = 0; }

        let dedans = casque.en_attente().map_err(perdu)?;
        let a_mettre = cible.min(casque.tampon).saturating_sub(dedans);
        y.clear();
        while y.len() < a_mettre {
            let v = if coule { l.lire(base * (1.0 + correction)) } else { None };
            match v {
                Some(v) => { gain = (gain + 1.0 / 240.0).min(1.0); y.push([v[0] * gain, v[1] * gain]); }
                None => {
                    if coule { coule = false; tari = maintenant; }
                    y.push([0.0; 2]);
                }
            }
        }
        if !y.is_empty() { casque.jouer(&y).map_err(perdu)?; ecrites += y.len() as f64; }

        if coule {
            bas = bas.min(l.reste() as f64); tours += 1;
            if tours >= 25 { // chaque quart de seconde : garder le point le plus bas de la file à la marge
                let e = bas - marge; integ = (integ + e * 2.0e-7).clamp(-0.002, 0.002);
                correction = (integ + e * 5.0e-6).clamp(-0.003, 0.003);
                ECART.store((integ * 1e6).to_bits(), Relaxed); bas = f64::MAX; tours = 0;
            }
        }
        // Le casque a-t-il vraiment tout joué à l'heure ? Un manque décale sa position d'un bloc.
        let j = casque.joue().map_err(perdu)?;
        if maintenant - depart < 1.0 { continue; } // la sortie se met en route
        if ref_t == 0.0 || maintenant - ref_t > 1.0 {
            if ref_t > 0.0 { let manque = (maintenant - ref_t) * casque.hz as f64 - (j - ref_j);
                if manque > casque.periode as f64 * 0.8 && ecrites - j < cible as f64 * 4.0 { TROUS.fetch_add(1, Relaxed); cible = (cible + casque.periode / 2).min(casque.tampon); } }
            ref_t = maintenant; ref_j = j;
        }
        RECU.store(t.recu() as u32, Relaxed);
        BAISSE.fetch_max((-2000.0 * t.baisse().log10()) as u32, Relaxed);
        // Ce que la liaison ajoute : bloc capté, file, filtres, tampon du casque, et la lecture par Windows (25 ms, déduits des mesures).
        RETARD.store((2500.0 + (besoin + l.reste() as f64 + Traitement::retard() as f64 + (T / 2) as f64) / 480.0 * 1000.0 + cible as f64 / casque.hz as f64 * 1e5) as u32, Relaxed);
        muet = if t.recu() == 0 { muet + passe } else { 0.0 };
        if SEUL.load(Relaxed) && (muet > 60.0 || !jeu.is_null() && unsafe { WaitForSingleObject(jeu, 0) } == 0) { return Ok(()); }
    }
}

/// 0 : sans, 1 : surround, autre nombre : surround pendant ce nombre de secondes, puis sans.
fn fichier(voulu: &str) {
    let mut b = Vec::new(); std::io::stdin().read_to_end(&mut b).unwrap();
    let x: Vec<f32> = b.chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect();
    let (mut t, mut y) = (Traitement::new(), Vec::new()); 
    let fin = match voulu { "0" => 0, "1" => usize::MAX, n => n.parse::<usize>().unwrap() * 100 };
    for (i, c) in x.chunks(480 * 8).enumerate() { t.vouloir(i < fin); t.traiter(c, &mut y); }
    std::io::stdout().write_all(&y.iter().flatten().flat_map(|v| v.to_le_bytes()).collect::<Vec<_>>()).unwrap();
}
