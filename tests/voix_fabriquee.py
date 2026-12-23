"""Fausse lecture de 15 secondes : bruit au spectre voulu, coupé en syllabes et en phrases, comme une voix."""
import numpy as np

from onde.voix import CENTRES


def fabriquer(spectre, fe=48000, secondes=15, niveau=0.05, bruit=1e-4, graine=1, monter=lambda f: 0, spectre_bruit=lambda f: 1):
    """spectre : niveaux par hertz, en dB, aux fréquences CENTRES. monter(f) : dB en plus."""
    n, h = int(secondes * fe), np.random.default_rng(graine)
    f = np.maximum(np.fft.rfftfreq(n, 1 / fe), 1)
    db = np.interp(np.log2(f), np.log2(CENTRES), spectre) + np.vectorize(monter)(f) - 200 * (f < 60)
    forme = lambda gain: np.fft.irfft(np.fft.rfft(h.standard_normal(n)) * gain, n)  # noqa: E731
    x = forme(10 ** (db / 20))
    t = np.arange(n) / fe
    syllabes = (0.55 + 0.45 * np.sin(2 * np.pi * 4 * t)) * (t % 3.5 > 0.7)  # 0,7 s de pause toutes les 3,5 s
    syllabes = np.convolve(syllabes, np.hanning(int(0.03 * fe)) / np.hanning(int(0.03 * fe)).sum(), "same")
    b = forme(np.vectorize(spectre_bruit)(f))
    return (x * syllabes / x.std() * niveau + b / b.std() * bruit).astype(np.float32)
