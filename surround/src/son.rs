//! Traitement : 8 canaux vers 2, sans rien savoir de Windows. Ordre de Windows : avant G, D, centre, basses, arrière G, D, côté G, D.
use std::f32::consts::PI;

pub const HZ: f32 = 48000.0;
const N: usize = 512; // points d'une mesure
const PLACES: [usize; 7] = [0, 1, 2, 4, 5, 6, 7]; // canal lu pour chaque mesure ; 3 = basses, à part
const NIVEAU: f32 = 0.8; // place laissée aux sommes ; le limiteur fait le reste
const ENTENDU: f32 = 3.2e-5; // -90 dB : en dessous, un canal est muet (le jeu y laisse un bruit de calcul)
const ASSEZ: u32 = 4800; // 0,1 s
const TENUE: u32 = 60 * 48000; // un passage sans rien derrière ne fait pas repasser en stéréo
const FONDU: f32 = 1.0 / (0.03 * HZ);
const AVANCE: usize = 48; // 1 ms : le limiteur baisse avant la crête

static MESURES: &[u8] = include_bytes!("../hrir.bin");

pub struct Traitement {
    h: Vec<[f32; N]>, // retournées, prêtes pour le produit : [mesure * 2 + oreille]
    passe: Vec<Vec<f32>>,
    basses: [Biquad; 1],
    voulu: bool,
    fond: [f32; 3], // part de : surround, 7.1 mélangé en stéréo, stéréo intacte
    derriere: u32,  // échantillons depuis le dernier son hors de l'avant gauche et droit
    entendu: u32,   // durée totale de ce son : un reste d'un son précédent ne suffit pas
    son: u32,
    mesure: [Mesure; 2],
    egal: f32,
    limiteur: Limiteur,
}

impl Traitement {
    pub fn new() -> Self {
        let v: Vec<f32> = MESURES.chunks_exact(4).map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]])).collect();
        let h = v.chunks_exact(N).map(|c| { let mut a = [0.0; N]; for i in 0..N { a[i] = c[N - 1 - i]; } a }).collect::<Vec<_>>();
        assert_eq!(h.len(), 14);
        Traitement { h, passe: vec![vec![0.0; N - 1]; 7], basses: [Biquad::passe_bas(120.0)], voulu: true, fond: [0.0, 0.0, 1.0], derriere: TENUE, entendu: 0, son: 10 * 48000,
            mesure: [Mesure::new(), Mesure::new()], egal: 1.0, limiteur: Limiteur::new() }
    }
    pub fn vouloir(&mut self, oui: bool) { self.voulu = oui; }
    /// 0 : aucun son, 1 : stéréo seulement, 2 : 7.1 reçu.
    pub fn recu(&self) -> u8 { if self.son >= 3 * 48000 { 0 } else if self.derriere < TENUE { 2 } else { 1 } }
    /// La source s'est tue : le temps passe aussi quand Windows n'envoie rien.
    pub fn silence(&mut self, n: u32) { self.son = self.son.saturating_add(n); self.derriere = self.derriere.saturating_add(n); }
    pub fn retard() -> f32 { AVANCE as f32 }

    pub fn traiter(&mut self, x: &[f32], sortie: &mut Vec<[f32; 2]>) {
        let n = x.len() / 8;
        let mut binaural = vec![[0.0f32; 2]; n];
        for (m, &canal) in PLACES.iter().enumerate() {
            let p = &mut self.passe[m];
            p.extend((0..n).map(|i| propre(x[i * 8 + canal])));
            if p.iter().any(|v| *v != 0.0) {
                for i in 0..n {
                    let f = &p[i..i + N];
                    binaural[i][0] += produit(f, &self.h[m * 2]);
                    binaural[i][1] += produit(f, &self.h[m * 2 + 1]);
                }
            }
            p.drain(..n);
        }
        for i in 0..n {
            let c: [f32; 8] = std::array::from_fn(|k| propre(x[i * 8 + k]));
            let devant = c[0].abs().max(c[1].abs());
            let autour = c[2].abs().max(c[4].abs()).max(c[5].abs()).max(c[6].abs()).max(c[7].abs());
            if autour > ENTENDU { self.entendu = (self.entendu + 1).min(ASSEZ); } else if self.derriere >= TENUE && self.entendu > 0 && i % 4 == 0 { self.entendu -= 1; }
            self.derriere = if autour > ENTENDU && self.entendu >= ASSEZ { 0 } else { self.derriere.saturating_add(1) };
            self.son = if devant.max(autour) > ENTENDU { 0 } else { self.son.saturating_add(1) };
            let lfe = 0.5 * self.basses[0].passer(c[3]);
            let s = [NIVEAU * (binaural[i][0] + lfe), NIVEAU * (binaural[i][1] + lfe)];
            let commun = std::f32::consts::FRAC_1_SQRT_2;
            let m = [NIVEAU * (c[0] + commun * (c[2] + c[4] + c[6]) + lfe), NIVEAU * (c[1] + commun * (c[2] + c[5] + c[7]) + lfe)];
            let (a, b) = (self.mesure[0].passer(s), self.mesure[1].passer(m));
            let but = if self.derriere >= TENUE { 2 } else if self.voulu { 0 } else { 1 };
            // Le rapport n'est suivi que surround allumé : pendant la comparaison, il ne bouge plus.
            if but == 0 && a > 1e-7 && b > 1e-7 { self.egal += ((a / b).sqrt().clamp(0.5, 2.0) - self.egal) / (0.5 * HZ); }
            for k in 0..3 { self.fond[k] = (self.fond[k] + if k == but { FONDU } else { -FONDU }).clamp(0.0, 1.0); }
            // cos² et sin² de fait : la somme reste à 1
            let t: f32 = self.fond.iter().sum::<f32>().max(1e-6);
            let y = std::array::from_fn(|e| (self.fond[0] * s[e] + self.fond[1] * self.egal * m[e] + self.fond[2] * c[e]) / t);
            sortie.push(self.limiteur.passer(y));
        }
    }
    pub fn baisse(&mut self) -> f32 { std::mem::replace(&mut self.limiteur.pire, 1.0) }
}

fn propre(v: f32) -> f32 { if v.is_finite() { v.clamp(-8.0, 8.0) } else { 0.0 } }

fn produit(a: &[f32], b: &[f32; N]) -> f32 {
    let mut s = [0.0f32; 16];
    for (x, y) in a.chunks_exact(16).zip(b.chunks_exact(16)) { for k in 0..16 { s[k] += x[k] * y[k]; } }
    s.iter().sum()
}

#[derive(Clone)]
struct Biquad { b: [f32; 3], a: [f32; 2], z: [f32; 2] }
impl Biquad {
    fn passe_bas(f: f32) -> Self {
        let (w, q) = (2.0 * PI * f / HZ, std::f32::consts::FRAC_1_SQRT_2);
        let (c, al) = (w.cos(), w.sin() / (2.0 * q));
        let a0 = 1.0 + al;
        Biquad { b: [(1.0 - c) / 2.0 / a0, (1.0 - c) / a0, (1.0 - c) / 2.0 / a0], a: [-2.0 * c / a0, (1.0 - al) / a0], z: [0.0; 2] }
    }
    fn passer(&mut self, x: f32) -> f32 {
        let y = self.b[0] * x + self.z[0];
        self.z[0] = self.b[1] * x - self.a[0] * y + self.z[1];
        self.z[1] = self.b[2] * x - self.a[1] * y;
        y
    }
}

/// Niveau à l'oreille (pondération K de l'UIT-R BS.1770), moyenné sur 3 s.
struct Mesure { f: [[Biquad; 2]; 2], e: f32 }
impl Mesure {
    fn new() -> Self {
        let a = Biquad { b: [1.535_124_9, -2.691_696_2, 1.198_392_8], a: [-1.690_659_3, 0.732_480_77], z: [0.0; 2] };
        let b = Biquad { b: [1.0, -2.0, 1.0], a: [-1.990_047_5, 0.990_072_25], z: [0.0; 2] };
        Mesure { f: std::array::from_fn(|_| [a.clone(), b.clone()]), e: 0.0 }
    }
    fn passer(&mut self, x: [f32; 2]) -> f32 {
        let mut p = 0.0;
        for k in 0..2 { let v = self.f[k][0].passer(x[k]); let v = self.f[k][1].passer(v); p += v * v; }
        self.e += (p - self.e) / (3.0 * HZ);
        self.e
    }
}

/// Jamais au-dessus de 0,97, sans écrêter : le gain le plus bas de la milliseconde à venir, moyenné sur cette durée.
struct Limiteur { x: [[f32; 2]; AVANCE], g: [f32; AVANCE], m: [f32; AVANCE], i: usize, tenu: f32, pire: f32 }
impl Limiteur {
    fn new() -> Self { Limiteur { x: [[0.0; 2]; AVANCE], g: [1.0; AVANCE], m: [1.0; AVANCE], i: 0, tenu: 1.0, pire: 1.0 } }
    fn passer(&mut self, y: [f32; 2]) -> [f32; 2] {
        let crete = y[0].abs().max(y[1].abs());
        self.g[self.i] = if crete > 0.97 { 0.97 / crete } else { 1.0 };
        let bas = self.g.iter().fold(1.0f32, |a, b| a.min(*b));
        self.tenu = if bas < self.tenu { bas } else { self.tenu + (bas - self.tenu) / (0.08 * HZ) };
        self.m[self.i] = self.tenu;
        let ancien = std::mem::replace(&mut self.x[self.i], y);
        self.i = (self.i + 1) % AVANCE;
        if self.tenu > 0.99999 && self.m.iter().all(|v| *v > 0.99999) { return ancien; } // rien à faire : son intact
        let gain = self.m.iter().sum::<f32>() / AVANCE as f32;
        self.pire = self.pire.min(gain);
        [ancien[0] * gain, ancien[1] * gain]
    }
}

/// Lit la file à une vitesse un peu différente de 1 : c'est ce qui compense l'écart entre les deux horloges.
pub struct Lecteur { pub file: std::collections::VecDeque<[f32; 2]>, frac: f64, table: Vec<[f32; T]> }
pub const T: usize = 32;
const PHASES: usize = 512;
impl Lecteur {
    pub fn new(rapport: f64) -> Self {
        let coupe = 0.95 * (1.0 / rapport).min(1.0) as f32;
        let bessel = |x: f32| { let (mut s, mut t) = (1.0f32, 1.0f32); for k in 1..25 { t *= (x / 2.0 / k as f32).powi(2); s += t; } s };
        let table = (0..=PHASES).map(|p| {
            let f = p as f32 / PHASES as f32;
            let mut l: [f32; T] = std::array::from_fn(|i| {
                let d = i as f32 - (T / 2 - 1) as f32 - f;
                let s = if d.abs() < 1e-6 { 1.0 } else { (PI * d * coupe).sin() / (PI * d * coupe) };
                s * bessel(8.0 * (1.0 - (d / (T / 2) as f32).powi(2)).max(0.0).sqrt())
            });
            let t: f32 = l.iter().sum(); for v in l.iter_mut() { *v /= t; } l
        }).collect();
        Lecteur { file: std::iter::repeat([0.0; 2]).take(T).collect(), frac: 0.0, table }
    }
    /// Combien de trames peuvent sortir sans manquer.
    pub fn reste(&self) -> usize { self.file.len().saturating_sub(T + 1) }
    pub fn lire(&mut self, pas: f64) -> Option<[f32; 2]> {
        if self.file.len() < T + 2 { return None; }
        let p = self.frac * PHASES as f64; let (i, f) = (p as usize, p.fract() as f32);
        let (a, b, mut y) = (&self.table[i], &self.table[i + 1], [0.0f32; 2]);
        for k in 0..T { let c = a[k] + f * (b[k] - a[k]); let x = self.file[k]; y[0] += c * x[0]; y[1] += c * x[1]; }
        self.frac += pas;
        while self.frac >= 1.0 { self.frac -= 1.0; self.file.pop_front(); }
        Some(y)
    }
    pub fn vider(&mut self, garder: usize) { while self.file.len() > garder + T { self.file.pop_front(); } }
}
