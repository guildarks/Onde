"""Types partagés par les méthodes de lecture."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Mesure:
    niveau: int  # 0 à 100
    charge: bool | None = None  # None : le casque ne le dit pas
    charge_ratee: bool = False  # il le dit d'habitude, mais n'a pas répondu cette fois
