"""Coupe l'égaliseur du casque pendant qu'on réécoute sa voix, sans jamais le laisser coupé si Onde plante.

En SFX/EFX, même un flux « brut » passe par Equalizer APO. onde.txt reçoit alors les mêmes réglages sous condition : ils sont
sautés tant qu'un lien de dossier existe. Windows efface lui-même ce lien à la mort du programme (DELETE_ON_CLOSE), avec un
fichier témoin dont la disparition fait relire sa config à Equalizer APO : l'égaliseur revient sans processus gardien.
Jamais ce drapeau sur le fichier inclus lui-même : Equalizer APO le croirait en cours d'écriture et l'attendrait sans fin.
"""
import _winapi
import contextlib
import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path

DOSSIER = "onde-ecoute"  # dans la config d'Equalizer APO, pendant l'écoute seulement

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def envelopper(texte, pre):
    """texte (contenu de onde.txt) tant que le lien n'existe pas ; sinon aucun effet, seulement ce préampli."""
    return "\n".join([
        "# Onde - Ne pas modifier, ce fichier est remplace automatiquement", "Eval: ecoute=0", rf"Include: {DOSSIER}\actif\sans.txt",
        "If: ecoute == 0", texte.rstrip("\n"), "Device: all", "Else:",
        'If: stage != "capture"', f"Preamp: {min(0, pre):.1f} dB", "EndIf:", "EndIf:"]) + "\n"


def _tenir(chemin, creation, options):
    """Ouvre avec DELETE_ON_CLOSE. La poignée n'est pas héritée : un programme lancé par Onde ne retiendrait pas le lien."""
    h = _kernel32.CreateFileW(str(chemin), 0x10000, 7, None, creation, 0x04000000 | options, None)  # DELETE, partage complet
    if h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return h


class Pause:
    def __init__(self):
        self._poignees = []

    @property
    def ouverte(self):
        return bool(self._poignees)

    def debuter(self, dossier):
        """Pose le lien. À appeler avant d'écrire onde.txt."""
        self.finir()
        for essai in range(4, -1, -1):  # Equalizer APO lit peut-être encore les fichiers de l'écoute d'avant
            nettoyer(dossier)
            try:
                return self._poser(dossier)
            except OSError:
                if not essai:
                    raise
                time.sleep(0.02)

    def _poser(self, dossier):
        d = Path(dossier) / DOSSIER
        try:
            (d / "sans").mkdir(parents=True, exist_ok=True)
            (d / "sans" / "sans.txt").write_text("Eval: ecoute=1\n", "utf-8")
            _winapi.CreateJunction(str(d / "sans"), str(d / "actif"))
            self._poignees.append(_tenir(d / "actif", 3, 0x02200000))  # OPEN_EXISTING, BACKUP_SEMANTICS, OPEN_REPARSE_POINT
            self._poignees.append(_tenir(d / "temoin", 2, 0))  # CREATE_ALWAYS ; fermé après le lien
        except OSError:
            self.finir()
            nettoyer(dossier)
            raise

    def finir(self):
        poignees, self._poignees = self._poignees, []
        for h in poignees:
            _kernel32.CloseHandle(h)


def nettoyer(dossier):
    """Efface ce qu'une écoute interrompue a laissé : seulement les noms écrits par Onde."""
    d = Path(dossier) / DOSSIER
    if not d.is_dir():
        return
    for faire, chemin in ((os.rmdir, d / "actif"), (os.unlink, d / "temoin"), (os.unlink, d / "sans" / "sans.txt"), (os.rmdir, d / "sans"), (os.rmdir, d)):
        with contextlib.suppress(OSError):  # rmdir retire le lien, jamais ce qu'il montre
            faire(chemin)
