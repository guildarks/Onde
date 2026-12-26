"""Contrôle d'un Onde.exe fraîchement fabriqué : Onde.exe --verifier rapport.json

Ouvre une fenêtre cachée sur un dossier temporaire. N'écrit ni dans Equalizer APO, ni dans les réglages, ni dans les
volumes, et n'envoie rien au casque. Marche même si un autre Onde est ouvert.
"""
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path


def _attendre(condition, duree=20):
    fin = time.monotonic() + duree
    while not condition():
        if time.monotonic() > fin:
            raise TimeoutError("trop long")
        time.sleep(0.05)


def du_pc(lire):
    """Ce qui manque au PC n'est pas une panne d'Onde : sur un PC neuf, Equalizer APO n'est pas encore là, et l'installeur doit continuer."""
    from .installation_apo import ApoIntrouvable
    try:
        return str(lire() or "absent")
    except ApoIntrouvable:
        return "absent"


def _controles(fenetre):
    from . import applis, carte, demarrage, installation_apo, pilote, reglages, secours, sessions, son, sorties, zone
    import ssl

    from .batterie import casques, headsetcontrol
    js = fenetre.evaluate_js
    _attendre(lambda: js("!document.getElementById('vues').inert"))
    yield "page", js("document.getElementById('tp').textContent")
    yield "polices", js("(async()=>{await document.fonts.ready;return 1})()") is not None and js("document.fonts.check('800 16px \"Red Hat Display\"')")
    yield "icone", zone.ICONE.is_file()
    yield "polices_carte", all((carte._POLICES / f).is_file() for f in ("RedHatDisplay.ttf", "RedHatText.ttf"))
    image = carte._dessiner(1, "Essai", "Casque", " : 20 %", 20, False)
    yield "carte", [image.Width, image.Height]
    yield "ecrans", len(carte.ecrans())
    yield "sortie", du_pc(lambda: sorties.lire_sortie() and "lue")  # lectures seules
    yield "sessions", len(sessions.lire() or ()) >= 0
    yield "programmes", len(applis.programmes()) > 5
    yield "casques", len(casques.pris_en_charge()) > 50 and len(casques.pris_en_charge())
    yield "razer", casques.Casque("", "", ids=(0x1532, 0x0555)).teste and casques.methode((0x1532, 0x0555)) is not None
    yield "headsetcontrol", len(headsetcontrol.MODELES) > 80 and not any(v == 0x1532 for v, _ in headsetcontrol.MODELES)
    yield "accessibilite", pilote.accessibilite()  # sans elle, l'activation automatique ne marcherait pas
    yield "son_d_essai", len(son.musique())  # fabriqué, pas joué
    yield "rendre_le_son", secours.SCRIPT.is_file()
    yield "licences", (Path(sys._MEIPASS) / "onde" / "licences.txt").stat().st_size > 10000 if hasattr(sys, "_MEIPASS") else "sans objet"
    from nacl.signing import SigningKey
    essai = SigningKey.generate()
    yield "signature", bool(essai.verify_key.verify(essai.sign(b"Onde")))
    yield "https", len(ssl.create_default_context().get_ca_certs()) > 0  # sans se connecter
    yield "apo", du_pc(installation_apo.dossier_config)
    yield "reglages", str(reglages.DOSSIER)
    yield "demarrage", demarrage.commande()
    yield "reprise", demarrage.controler_reprise()  # un échec ne bloque pas l'installation : RunOnce reste


def verifier(rapport):
    from . import __version__
    from .fenetre import creer, demarrer
    r = {"version": __version__, "exe": sys.executable, "ok": False}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        dossier = Path(t)
        (dossier / "config.txt").write_bytes(b"")

        class SansIcone:
            posee = True

            def __init__(self, *a):
                pass

            demarrer = arreter = lambda self: None

            def texte(self, t):
                pass
            micro = texte

        def aucun_son(*a, **k):
            raise OSError("vérification")
        fenetre = creer(dossier, lire_sessions=aucun_son, creer_zone=SansIcone, hidden=True,
                        options_batterie={"trouver": lambda *a: None, "lister": lambda *a: [], "ecouter": lambda *a, **k: None})

        def fil():
            try:
                for nom, valeur in _controles(fenetre):
                    r[nom] = valeur
                    if not valeur:
                        raise AssertionError(nom)
                import psutil
                racines = (str(getattr(sys, "_MEIPASS", sys.prefix)).lower(), os.environ["SystemRoot"].lower())
                r["hors_dossier"] = sorted({m.path for m in psutil.Process().memory_maps()
                                            if m.path.lower().endswith((".dll", ".pyd")) and not m.path.lower().startswith(racines)})
                r["ok"] = True
            except BaseException:
                r["erreur"] = traceback.format_exc()
            Path(rapport).write_text(json.dumps(r, ensure_ascii=False, indent=1), "utf-8")
            fenetre.quitter_onde()
        # L'installeur attend la réponse : une fenêtre bloquée ne doit pas le bloquer aussi.
        garde = threading.Timer(90, lambda: os._exit(2))
        garde.daemon = True
        garde.start()
        threading.Thread(target=fil, daemon=True).start()
        demarrer()
    return 0 if r["ok"] else 1
