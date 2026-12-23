"""Croix de la fenêtre : garder Onde actif près de l'horloge, ou quitter. La question est posée une seule fois."""
import logging
import threading
from pathlib import Path

from . import reglages

_journal = logging.getLogger(__name__)


class Fermeture:
    """icone() : l'icône est-elle là ? Sans elle, une fenêtre cachée serait perdue.

    expliquer() montre la question dans la page, et rend vrai si elle est bien affichée.
    quitter() ferme pour de bon, hors du fil de la fenêtre : il prend une seconde pour remettre un son neutre.
    """

    def __init__(self, fichier, icone, expliquer, cacher, quitter):
        self._fichier, self._icone = Path(fichier), icone
        self._expliquer, self._cacher, self._quitter = expliquer, cacher, quitter
        self.vraiment, self._verrou = False, threading.Lock()
        self.egaliseur_garde = False  # laisser l'égaliseur actif après avoir quitté
        self._garder = None  # pas encore choisi
        try:
            lu = reglages.lire(self._fichier)
            if isinstance(lu, dict) and isinstance(lu.get("garder"), bool):
                self._garder = lu["garder"]
            self.egaliseur_garde = isinstance(lu, dict) and lu.get("egaliseur") is True
        except OSError as e:
            _journal.warning("Choix de fermeture illisible : %s", e)

    def demandee(self):
        """Appelé par la croix, dans le fil de la fenêtre. Vrai s'il faut vraiment fermer."""
        if self.vraiment:
            return True
        # Fil à part : la page et la fenêtre répondent dans ce fil-ci.
        suite = (self.quitter if self._garder is False or not self._icone() else
                 self._demander if self._garder is None else self._cacher)
        threading.Thread(target=suite, daemon=True).start()
        return False

    def _demander(self):
        try:
            montree = self._expliquer()
        except Exception as e:
            _journal.warning("Question de fermeture impossible : %s", e)
            montree = False
        if not montree:
            self._cacher()

    def etat(self):
        return {"garder": self._garder is not False, "egaliseur": self.egaliseur_garde}

    def regler(self, garder):
        self._ecrire(bool(garder), self.egaliseur_garde)

    def regler_egaliseur(self, garder):
        self._ecrire(self._garder, bool(garder))

    def _ecrire(self, garder, egaliseur):
        reglages.ecrire(self._fichier, {"garder": garder, "egaliseur": egaliseur})
        self._garder, self.egaliseur_garde = garder, egaliseur

    def choisir(self, garder):
        """Réponse à la question : gardée, puis appliquée. None : cacher cette fois, sans rien retenir."""
        if garder is not None:
            try:
                self.regler(garder)
            except OSError as e:  # la fenêtre doit se fermer quand même
                _journal.warning("Choix de fermeture non enregistré : %s", e)
        self._cacher() if garder is not False else self.quitter()

    def quitter(self):
        with self._verrou:
            if self.vraiment:  # déjà en cours
                return
            self.vraiment = True
        self._quitter()
