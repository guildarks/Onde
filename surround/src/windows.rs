//! Le strict nécessaire de WASAPI, sans dépendance.
use std::ffi::c_void;
pub type P = *mut c_void;
#[repr(C)] #[derive(Clone, Copy)] pub struct Guid(pub u32, pub u16, pub u16, pub [u8; 8]);
#[link(name = "ole32")] extern "system" {
    fn CoInitializeEx(r: P, m: u32) -> i32;
    fn CoCreateInstance(c: *const Guid, o: P, x: u32, i: *const Guid, r: *mut P) -> i32;
    fn CoTaskMemFree(p: P);
}
#[link(name = "mmdevapi", kind = "raw-dylib")] extern "system" { fn ActivateAudioInterfaceAsync(n: *const u16, i: *const Guid, p: *const Variante, h: P, o: *mut P) -> i32; }
#[repr(C)] struct Variante { vt: u16, vide: [u16; 3], taille: u32, donnees: *const [u32; 3], fin: u64 } // PROPVARIANT, VT_BLOB
#[link(name = "avrt")] extern "system" { fn AvSetMmThreadCharacteristicsW(n: *const u16, i: *mut u32) -> P; }
#[link(name = "kernel32")] extern "system" {
    pub fn CreateEventW(a: P, manuel: i32, etat: i32, nom: *const u16) -> P;
    pub fn SetEvent(h: P) -> i32;
    pub fn ResetEvent(h: P) -> i32;
    pub fn CreateMutexW(a: P, pris: i32, nom: *const u16) -> P;
    pub fn WaitForSingleObject(h: P, ms: u32) -> u32;
    pub fn GetTickCount64() -> u64;
    pub fn OpenProcess(d: u32, h: i32, pid: u32) -> P;
    fn OpenMutexW(d: u32, h: i32, nom: *const u16) -> P;
    fn CloseHandle(h: P) -> i32;
    fn CreateToolhelp32Snapshot(f: u32, p: u32) -> P;
    fn Process32FirstW(h: P, p: *mut Processus) -> i32;
    fn Process32NextW(h: P, p: *mut Processus) -> i32;
    fn GetModuleHandleW(n: *const u16) -> P;
    fn QueryPerformanceCounter(v: *mut i64) -> i32;
    fn QueryPerformanceFrequency(v: *mut i64) -> i32;
}
const ENUM: Guid = Guid(0xBCDE0395, 0xE52F, 0x467C, [0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E]);
const IENUM: Guid = Guid(0xA95664D2, 0x9614, 0x4F35, [0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6]);
const ICLIENT: Guid = Guid(0x1CB9AD4C, 0xDBFA, 0x4C32, [0xB1, 0x78, 0xC2, 0xF5, 0x68, 0xA7, 0x03, 0xB2]);
const IRENDU: Guid = Guid(0xF294ACFC, 0x3146, 0x4483, [0xA7, 0xBF, 0xAD, 0xDC, 0xA7, 0xC2, 0x60, 0xE2]);
const ICAPT: Guid = Guid(0xC8ADBD64, 0xE71E, 0x48A0, [0xA4, 0xDE, 0x18, 0x5C, 0x39, 0x5C, 0xD3, 0x17]);
const IHORLOGE: Guid = Guid(0xCD63314F, 0x3FBA, 0x4A1B, [0x81, 0x2C, 0xEF, 0x96, 0x35, 0x87, 0x28, 0xE7]);

pub fn large(s: &str) -> Vec<u16> { s.encode_utf16().chain([0]).collect() }
pub fn heure() -> f64 { unsafe { let (mut a, mut b) = (0, 1); QueryPerformanceCounter(&mut a); QueryPerformanceFrequency(&mut b); a as f64 / b as f64 } }

/// Appelle la fonction n° i d'un objet COM.
macro_rules! com { ($o:expr, $i:expr $(, $a:expr => $t:ty)*) => {{
    let o = $o; let f: unsafe extern "system" fn(P $(, $t)*) -> i32 = std::mem::transmute(*(*(o as *mut *mut P)).add($i)); f(o $(, $a)*) }} }

pub struct Objet(P);
impl Drop for Objet { fn drop(&mut self) { unsafe { com!(self.0, 2); } } }

#[allow(dead_code)] // le détail ne sert qu'au message
#[derive(Debug)] pub enum Panne { Absent, Format(String), Perdu(i32) }
fn ok(h: i32) -> Result<(), Panne> { if h < 0 { Err(Panne::Perdu(h)) } else { Ok(()) } }

pub fn preparer() { unsafe { CoInitializeEx(std::ptr::null_mut(), 0); let mut i = 0; AvSetMmThreadCharacteristicsW(large("Pro Audio").as_ptr(), &mut i); } }

pub struct Flux { client: Objet, service: Objet, horloge: Option<(Objet, u64)>, pub canaux: usize, pub hz: u32, pub tampon: usize, pub periode: usize, pub evenement: P }

/// Objet COM minimal que Windows rappelle quand l'écoute d'une appli est prête. Il vit autant que le programme.
#[repr(C)] struct Rappel { table: *const [usize; 4], pret: P }
extern "system" fn demander(o: P, _: *const Guid, r: *mut P) -> i32 { unsafe { *r = o; } 0 } // appelable de tout fil
extern "system" fn compter(_: P) -> u32 { 1 }
extern "system" fn fini(o: P, _: P) -> i32 { unsafe { SetEvent((*(o as *const Rappel)).pret); } 0 }

impl Flux {
    /// Ce qu'une appli envoie, en 8 canaux, pris avant le câble : sa réserve ajouterait environ 100 ms. Windows 10 2004 ou plus récent.
    pub fn ouvrir_appli(pid: u32) -> Result<Flux, Panne> { unsafe {
        let table: &'static [usize; 4] = Box::leak(Box::new([demander as *const () as usize, compter as *const () as usize, compter as *const () as usize, fini as *const () as usize]));
        let rappel: &'static mut Rappel = Box::leak(Box::new(Rappel { table, pret: CreateEventW(std::ptr::null_mut(), 0, 0, std::ptr::null()) }));
        let _ = rappel.table;
        let demande = [1u32, pid, 0]; // écoute d'une appli et de celles qu'elle a lancées
        let v = Variante { vt: 65, vide: [0; 3], taille: 12, donnees: &demande, fin: 0 }; let _ = (v.vide, v.fin);
        let mut op = std::ptr::null_mut();
        ok(ActivateAudioInterfaceAsync(large("VAD\\Process_Loopback").as_ptr(), &ICLIENT, &v, rappel as *mut Rappel as P, &mut op))?; let op = Objet(op);
        if WaitForSingleObject(rappel.pret, 3000) != 0 { return Err(Panne::Perdu(-1)); }
        let (mut h, mut c, mut s) = (0i32, std::ptr::null_mut(), std::ptr::null_mut());
        ok(com!(op.0, 3, &mut h => *mut i32, &mut c => *mut P))?; ok(h)?; let c = Objet(c);
        let mut f = Vec::<u8>::new(); // 8 canaux, 48 kHz, float32, 7.1
        for x in [0xFFFEu16, 8] { f.extend(x.to_le_bytes()); } for x in [48000u32, 48000 * 32] { f.extend(x.to_le_bytes()); }
        for x in [32u16, 32, 22, 32] { f.extend(x.to_le_bytes()); } f.extend(0x63Fu32.to_le_bytes());
        f.extend([3, 0, 0, 0, 0, 0, 0x10, 0, 0x80, 0, 0, 0xAA, 0, 0x38, 0x9B, 0x71]);
        ok(com!(c.0, 3, 0 => i32, 0x60000 => u32, 2_000_000 => i64, 0 => i64, f.as_ptr() => *const u8, std::ptr::null() => *const Guid))?;
        let evenement = CreateEventW(std::ptr::null_mut(), 0, 0, std::ptr::null()); ok(com!(c.0, 13, evenement => P))?; // mesuré : une dizaine de ms de moins que sans événement
        ok(com!(c.0, 14, &ICAPT => *const Guid, &mut s => *mut P))?;
        Ok(Flux { client: c, service: Objet(s), horloge: None, canaux: 8, hz: 48000, tampon: 0, periode: 480, evenement })
    } }
    /// Une sortie où jouer.
    pub fn ouvrir(id: &str) -> Result<Flux, Panne> { unsafe {
        let (mut e, mut d, mut c, mut s) = (std::ptr::null_mut(), std::ptr::null_mut(), std::ptr::null_mut(), std::ptr::null_mut());
        ok(CoCreateInstance(&ENUM, std::ptr::null_mut(), 1, &IENUM, &mut e))?; let e = Objet(e);
        let nom = large(id);
        if com!(e.0, 5, nom.as_ptr() => *const u16, &mut d => *mut P) < 0 { return Err(Panne::Absent); } let d = Objet(d);
        if com!(d.0, 3, &ICLIENT => *const Guid, 23 => u32, std::ptr::null_mut() => P, &mut c => *mut P) < 0 { return Err(Panne::Absent); } let c = Objet(c);
        let mut f: P = std::ptr::null_mut(); ok(com!(c.0, 8, &mut f => *mut P))?;
        let brut = std::slice::from_raw_parts(f as *const u8, 40);
        let (tag, canaux, hz, bits) = (u16::from_le_bytes([brut[0], brut[1]]), u16::from_le_bytes([brut[2], brut[3]]) as usize, u32::from_le_bytes([brut[4], brut[5], brut[6], brut[7]]), brut[14]);
        let flottant = bits == 32 && (tag == 3 || tag == 0xFFFE && brut[24] == 3);
        if !flottant || canaux < 2 { CoTaskMemFree(f); return Err(Panne::Format(format!("{canaux} canaux, {hz} Hz"))); }
        let r = com!(c.0, 3, 0 => i32, 0x40000 => u32, 0 => i64, 0 => i64, f => P, std::ptr::null() => *const Guid);
        CoTaskMemFree(f); ok(r)?;
        let (mut tampon, mut per, mut min) = (0u32, 0i64, 0i64); ok(com!(c.0, 4, &mut tampon => *mut u32))?; ok(com!(c.0, 9, &mut per => *mut i64, &mut min => *mut i64))?;
        let evenement = CreateEventW(std::ptr::null_mut(), 0, 0, std::ptr::null()); ok(com!(c.0, 13, evenement => P))?;
        ok(com!(c.0, 14, &IRENDU => *const Guid, &mut s => *mut P))?;
        let mut h = std::ptr::null_mut(); ok(com!(c.0, 14, &IHORLOGE => *const Guid, &mut h => *mut P))?; let h = Objet(h); let mut q = 1u64; ok(com!(h.0, 3, &mut q => *mut u64))?;
        Ok(Flux { client: c, service: Objet(s), horloge: Some((h, q)), canaux, hz, tampon: tampon as usize, periode: (per as f64 * hz as f64 / 1e7).round() as usize, evenement })
    } }
    pub fn demarrer(&self) -> Result<(), Panne> { unsafe { ok(com!(self.client.0, 10)) } }
    pub fn en_attente(&self) -> Result<usize, Panne> { unsafe { let mut n = 0u32; ok(com!(self.client.0, 6, &mut n => *mut u32))?; Ok(n as usize) } }
    /// Trames vraiment jouées depuis le début.
    pub fn joue(&self) -> Result<f64, Panne> { unsafe { let (h, q) = self.horloge.as_ref().unwrap(); let mut p = 0u64; ok(com!(h.0, 4, &mut p => *mut u64, std::ptr::null_mut() => P))?; Ok(p as f64 * self.hz as f64 / *q as f64) } }
    /// Ajoute tout ce qui est arrivé. Rend (trames, coupure signalée par Windows).
    pub fn capter(&self, x: &mut Vec<f32>) -> Result<(usize, bool), Panne> { unsafe {
        let (mut total, mut coupe) = (0, false);
        loop {
            let mut n = 0u32; ok(com!(self.service.0, 5, &mut n => *mut u32))?; if n == 0 { return Ok((total, coupe)); }
            let (mut p, mut n, mut dr): (*mut f32, u32, u32) = (std::ptr::null_mut(), 0, 0);
            ok(com!(self.service.0, 3, &mut p => *mut *mut f32, &mut n => *mut u32, &mut dr => *mut u32, std::ptr::null_mut() => P, std::ptr::null_mut() => P))?;
            let t = n as usize * self.canaux;
            if dr & 2 != 0 || p.is_null() { x.extend(std::iter::repeat(0.0).take(t)); } else { x.extend_from_slice(std::slice::from_raw_parts(p, t)); }
            ok(com!(self.service.0, 4, n => u32))?; total += n as usize; coupe |= dr & 1 != 0;
        }
    } }
    pub fn jouer(&self, y: &[[f32; 2]]) -> Result<(), Panne> { unsafe {
        let mut p: *mut f32 = std::ptr::null_mut(); ok(com!(self.service.0, 3, y.len() as u32 => u32, &mut p => *mut *mut f32))?;
        let s = std::slice::from_raw_parts_mut(p, y.len() * self.canaux); s.fill(0.0);
        for (t, v) in s.chunks_exact_mut(self.canaux).zip(y) { t[0] = v[0]; t[1] = v[1]; }
        ok(com!(self.service.0, 4, y.len() as u32 => u32, 0 => u32))
    } }
}

// --- Pour la veille (garde.rs)

#[link(name = "combase", kind = "raw-dylib")] extern "system" {
    fn RoGetActivationFactory(n: P, i: *const Guid, o: *mut P) -> i32;
    fn WindowsCreateString(t: *const u16, n: u32, h: *mut P) -> i32;
    fn WindowsDeleteString(h: P) -> i32;
    fn WindowsGetStringRawBuffer(h: P, n: *mut u32) -> *const u16;
}
#[link(name = "advapi32")] extern "system" {
    fn RegGetValueW(k: P, s: *const u16, v: *const u16, f: u32, t: P, d: *mut u16, n: *mut u32) -> i32;
    fn RegDeleteKeyValueW(k: P, s: *const u16, v: *const u16) -> i32;
    fn RegSetKeyValueW(k: P, s: *const u16, v: *const u16, t: u32, d: *const u16, n: u32) -> i32;
}
#[link(name = "user32")] extern "system" {
    fn MsgWaitForMultipleObjects(n: u32, h: *const P, tout: i32, ms: u32, quoi: u32) -> u32;
    fn PeekMessageW(m: *mut [u64; 6], h: P, a: u32, b: u32, r: u32) -> i32;
    fn DispatchMessageW(m: *const [u64; 6]) -> isize;
    fn DefWindowProcW(h: P, m: u32, w: usize, l: isize) -> isize;
    fn RegisterClassW(c: *const Classe) -> u16;
    fn RegisterWindowMessageW(n: *const u16) -> u32;
    fn CreateWindowExW(x: u32, c: *const u16, n: *const u16, s: u32, a: i32, b: i32, l: i32, h: i32, p: P, m: P, i: P, q: P) -> P;
    fn DestroyWindow(h: P) -> i32;
    fn LoadImageW(i: P, n: *const u16, t: u32, l: i32, h: i32, o: u32) -> P;
    fn LoadIconW(i: P, n: usize) -> P;
    fn CreatePopupMenu() -> P;
    fn AppendMenuW(m: P, o: u32, n: usize, t: *const u16) -> i32;
    fn TrackPopupMenu(m: P, o: u32, x: i32, y: i32, r: i32, h: P, q: P) -> i32;
    fn DestroyMenu(m: P) -> i32;
    fn GetCursorPos(p: *mut [i32; 2]) -> i32;
    fn SetForegroundWindow(h: P) -> i32;
    fn MessageBoxW(h: P, t: *const u16, n: *const u16, o: u32) -> i32;
}
#[link(name = "shell32")] extern "system" { fn Shell_NotifyIconW(a: u32, d: *const Notif) -> i32; }
#[repr(C)] struct Processus { taille: u32, usage: u32, pid: u32, tas: usize, module: u32, fils: u32, parent: u32, prio: i32, options: u32, exe: [u16; 260] }
#[repr(C)] struct Classe { style: u32, proc: extern "system" fn(P, u32, usize, isize) -> isize, a: i32, b: i32, instance: P, icone: P, curseur: P, fond: P, menu: *const u16, nom: *const u16 }
#[repr(C)] struct Notif { taille: u32, h: P, id: u32, options: u32, message: u32, icone: P, texte: [u16; 128], etat: u32, masque: u32, info: [u16; 256], version: u32, titre: [u16; 64], genre: u32, guid: [u8; 16], grande: P }

const HKCU: P = 0x8000_0001u32 as i32 as isize as P;
const IGESTION: Guid = Guid(0x77AA99A0, 0x1BD6, 0x484F, [0x8B, 0xC7, 0x2C, 0x65, 0x4C, 0x9A, 0x9B, 0x6F]);
const ICONTROLE: Guid = Guid(0xBFB7FF88, 0x7239, 0x4FC9, [0x8F, 0xA2, 0x07, 0xC9, 0x50, 0xBE, 0x9C, 0x6D]);
const IPOLITIQUE: [Guid; 2] = [Guid(0xAB3D4648, 0xE242, 0x459F, [0xB0, 0x2F, 0x54, 0x1C, 0x70, 0x30, 0x63, 0x24]), Guid(0x2A59116D, 0x6C4F, 0x45E0, [0xA7, 0x4F, 0x70, 0x7E, 0x3F, 0xEF, 0x92, 0x58])];

/// Noms propres à cette session de Windows ; à part pendant les essais.
pub fn local(nom: &str) -> String { format!("Local\\{nom}{}", std::env::var("ONDE_SURROUND_ESSAI").unwrap_or_default()) }
pub fn verrou_pris(nom: &str) -> bool { unsafe { let h = OpenMutexW(0x10_0000, 0, large(nom).as_ptr()); if h.is_null() { return false; } CloseHandle(h); true } }
fn depuis(p: *const u16, max: usize) -> String { unsafe { let mut n = 0; while n < max && *p.add(n) != 0 { n += 1; } String::from_utf16_lossy(std::slice::from_raw_parts(p, n)) } }

pub fn lire_texte(cle: &str, nom: &str) -> Option<String> { unsafe {
    let (mut t, mut n) = ([0u16; 1024], 2048u32);
    (RegGetValueW(HKCU, large(cle).as_ptr(), large(nom).as_ptr(), 2, std::ptr::null_mut(), t.as_mut_ptr(), &mut n) == 0).then(|| depuis(t.as_ptr(), 1024))
} }
pub fn effacer_valeur(cle: &str, nom: &str) { unsafe { RegDeleteKeyValueW(HKCU, large(cle).as_ptr(), large(nom).as_ptr()); } }
pub fn ecrire_texte(cle: &str, nom: &str, v: &str) -> bool { unsafe { let v = large(v); RegSetKeyValueW(HKCU, large(cle).as_ptr(), large(nom).as_ptr(), 1, v.as_ptr(), v.len() as u32 * 2) == 0 } }

/// (programme, celui qui l'a lancé, nom en minuscules)
pub fn processus() -> Vec<(u32, u32, String)> { unsafe {
    let (h, mut r, mut p) = (CreateToolhelp32Snapshot(2, 0), vec![], std::mem::zeroed::<Processus>());
    if h as isize == -1 { return r; }
    p.taille = std::mem::size_of::<Processus>() as u32;
    let mut oui = Process32FirstW(h, &mut p);
    while oui != 0 { r.push((p.pid, p.parent, depuis(p.exe.as_ptr(), 260).to_lowercase())); oui = Process32NextW(h, &mut p); }
    CloseHandle(h); r
} }

unsafe fn enumerateur() -> Option<Objet> { let mut e = std::ptr::null_mut(); (CoCreateInstance(&ENUM, std::ptr::null_mut(), 1, &IENUM, &mut e) >= 0).then(|| Objet(e)) }

/// Cette sortie est branchée et utilisable.
pub fn active(id: &str) -> bool { unsafe {
    let Some(e) = enumerateur() else { return false }; let mut d = std::ptr::null_mut();
    if com!(e.0, 5, large(id).as_ptr() => *const u16, &mut d => *mut P) < 0 { return false; } let d = Objet(d);
    let mut etat = 0u32; com!(d.0, 6, &mut etat => *mut u32) >= 0 && etat == 1
} }

/// Programmes qui ont une session audio sur cette sortie, ou sur toutes.
pub fn sessions(sortie: Option<&str>) -> Vec<u32> { unsafe {
    let mut r = vec![]; let (mut l, mut n) = (std::ptr::null_mut(), 0u32);
    let Some(e) = enumerateur() else { return r };
    if com!(e.0, 3, 0 => i32, 1 => u32, &mut l => *mut P) < 0 { return r; } let l = Objet(l);
    com!(l.0, 3, &mut n => *mut u32);
    for i in 0..n {
        let (mut d, mut id, mut g, mut s, mut m) = (std::ptr::null_mut(), std::ptr::null_mut(), std::ptr::null_mut(), std::ptr::null_mut(), 0i32);
        if com!(l.0, 4, i => u32, &mut d => *mut P) < 0 { continue; } let d = Objet(d);
        if com!(d.0, 5, &mut id => *mut P) < 0 { continue; } let nom = depuis(id as *const u16, 200); CoTaskMemFree(id);
        if sortie.is_some_and(|v| !v.eq_ignore_ascii_case(&nom)) { continue; }
        if com!(d.0, 3, &IGESTION => *const Guid, 23 => u32, std::ptr::null_mut() => P, &mut g => *mut P) < 0 { continue; } let g = Objet(g);
        if com!(g.0, 5, &mut s => *mut P) < 0 { continue; } let s = Objet(s);
        com!(s.0, 3, &mut m => *mut i32);
        for j in 0..m {
            let (mut c, mut c2, mut etat, mut pid) = (std::ptr::null_mut(), std::ptr::null_mut(), 2i32, 0u32);
            if com!(s.0, 4, j => i32, &mut c => *mut P) < 0 { continue; } let c = Objet(c);
            if com!(c.0, 0, &ICONTROLE => *const Guid, &mut c2 => *mut P) < 0 { continue; } let c2 = Objet(c2);
            com!(c2.0, 3, &mut etat => *mut i32); com!(c2.0, 14, &mut pid => *mut u32);
            if etat != 2 && pid != 0 { r.push(pid); } // 2 : expirée
        }
    }
    r
} }

struct Texte(P);
impl Texte { fn de(t: &str) -> Texte { unsafe { let (mut h, t) = (std::ptr::null_mut(), large(t)); WindowsCreateString(t.as_ptr(), t.len() as u32 - 1, &mut h); Texte(h) } } }
impl Drop for Texte { fn drop(&mut self) { unsafe { WindowsDeleteString(self.0); } } }

/// Sortie choisie pour une appli : même interface, non documentée, qu'onde/aiguillage.py.
pub struct Aiguillage(Objet);
impl Aiguillage {
    pub fn ouvrir() -> Option<Aiguillage> { unsafe {
        let nom = Texte::de("Windows.Media.Internal.AudioPolicyConfig");
        IPOLITIQUE.iter().find_map(|i| { let mut o = std::ptr::null_mut(); (RoGetActivationFactory(nom.0, i, &mut o) >= 0).then(|| Aiguillage(Objet(o))) })
    } }
    pub fn lire(&self, pid: u32) -> Option<String> { unsafe {
        let mut h = std::ptr::null_mut(); if com!(self.0.0, 26, pid => u32, 0 => i32, 1 => i32, &mut h => *mut P) < 0 { return None; }
        let h = Texte(h); Some(depuis(WindowsGetStringRawBuffer(h.0, std::ptr::null_mut()), 400))
    } }
    pub fn ecrire(&self, pid: u32, sortie: &str) -> bool { unsafe {
        let h = Texte::de(sortie);
        [0, 1].iter().all(|&r| com!(self.0.0, 25, pid => u32, 0 => i32, r => i32, h.0 => P) >= 0) && self.lire(pid).is_some_and(|s| s.eq_ignore_ascii_case(sortie))
    } }
}

/// Attend au plus ms, en traitant les messages de l'icône. Vrai : on demande l'arrêt.
pub unsafe fn attendre(stop: P, ms: u32) -> bool {
    let r = MsgWaitForMultipleObjects(1, &stop, 0, ms, 0x4FF);
    let mut m = [0u64; 6]; while PeekMessageW(&mut m, std::ptr::null_mut(), 0, 0, 1) != 0 { DispatchMessageW(&m); }
    r == 0
}

pub enum Choix { Ouvrir, Arreter }
static CLIC: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0); // 1 clic, 2 clic droit, 3 barre des tâches relancée
static BARRE: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
extern "system" fn recevoir(h: P, m: u32, w: usize, l: isize) -> isize {
    use std::sync::atomic::Ordering::Relaxed;
    if m == 0x8001 { match l & 0xFFFF { 0x202 => CLIC.store(1, Relaxed), 0x205 => CLIC.store(2, Relaxed), _ => {} } return 0; }
    if m == BARRE.load(Relaxed) && m != 0 { CLIC.store(3, Relaxed); }
    unsafe { DefWindowProcW(h, m, w, l) }
}

pub struct Icone { d: Box<Notif>, nom: String, posee: std::cell::Cell<bool> }
impl Icone {
    pub fn poser(chemin: &str, texte: &str, nom: &str) -> Option<Icone> { unsafe {
        let (classe, instance) = (large("OndeSurroundVeille"), GetModuleHandleW(std::ptr::null()));
        BARRE.store(RegisterWindowMessageW(large("TaskbarCreated").as_ptr()), std::sync::atomic::Ordering::Relaxed);
        let n = std::ptr::null_mut();
        RegisterClassW(&Classe { style: 0, proc: recevoir, a: 0, b: 0, instance, icone: n, curseur: n, fond: n, menu: std::ptr::null(), nom: classe.as_ptr() });
        let h = CreateWindowExW(0, classe.as_ptr(), classe.as_ptr(), 0, 0, 0, 0, 0, n, n, instance, n); if h.is_null() { return None; }
        let mut icone = LoadImageW(n, large(chemin).as_ptr(), 1, 0, 0, 0x50); if icone.is_null() { icone = LoadIconW(n, 32512); }
        let mut d: Box<Notif> = Box::new(std::mem::zeroed());
        d.taille = std::mem::size_of::<Notif>() as u32; d.h = h; d.id = 1; d.options = 7; d.message = 0x8001; d.icone = icone;
        let mut i = Icone { d, nom: nom.into(), posee: false.into() }; i.texte(texte); Some(i)
    } }
    /// Change le texte, et repose l'icône si la barre des tâches n'était pas prête.
    pub fn texte(&mut self, t: &str) {
        let mut v = large(t); if v.len() > 128 { v.truncate(126); v.extend([0x2026, 0]); }
        if self.posee.get() && self.d.texte[..v.len()] == v[..] { return; }
        self.d.texte = [0; 128]; self.d.texte[..v.len()].copy_from_slice(&v);
        unsafe { self.posee.set(Shell_NotifyIconW(self.posee.get() as u32, &*self.d) != 0); }
    }
    pub fn choix(&self) -> Option<Choix> { unsafe {
        match CLIC.swap(0, std::sync::atomic::Ordering::Relaxed) {
            1 => return Some(Choix::Ouvrir), 2 => {}, 3 => { self.posee.set(Shell_NotifyIconW(0, &*self.d) != 0); return None } _ => return None }
        let (m, mut p) = (CreatePopupMenu(), [0; 2]);
        AppendMenuW(m, 1, 0, self.d.texte.as_ptr()); AppendMenuW(m, 0x800, 0, std::ptr::null());
        AppendMenuW(m, 0, 1, large(&format!("Rouvrir {}", self.nom)).as_ptr()); AppendMenuW(m, 0, 2, large("Arrêter le surround…").as_ptr());
        GetCursorPos(&mut p); SetForegroundWindow(self.d.h);
        let c = TrackPopupMenu(m, 0x102, p[0], p[1], 0, self.d.h, std::ptr::null_mut()); DestroyMenu(m);
        match c { 1 => Some(Choix::Ouvrir), 2 => Some(Choix::Arreter), _ => None }
    } }
    pub fn confirmer(&self, t: &str, titre: &str) -> bool { unsafe { MessageBoxW(self.d.h, large(t).as_ptr(), large(titre).as_ptr(), 0x4_0134) == 6 } }
}
impl Drop for Icone { fn drop(&mut self) { unsafe { Shell_NotifyIconW(2, &*self.d); DestroyWindow(self.d.h); } } }
