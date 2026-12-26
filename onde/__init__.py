"""Onde, égaliseur audio pour Windows."""
import os

# Avant le premier import de numpy : sinon son calcul matriciel réserve un tampon par cœur (500 Mo sur 16 cœurs), pour rien ici.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__version__ = "0.48.6"
