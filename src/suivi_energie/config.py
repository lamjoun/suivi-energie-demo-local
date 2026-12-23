"""Configuration de l'application locale."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Configuration:
    """Chemins et réglages de la boucle de surveillance locale."""

    dossier_donnees: Path = Path("./data")
    intervalle_secondes: float = 5.0
    delai_stabilite_secondes: float = 2.0
    mode_local: bool = True
    demarrer_surveillance: bool = True

    @property
    def dossier_reference(self) -> Path:
        return self.dossier_donnees / "reference"

    @property
    def dossier_depot(self) -> Path:
        return self.dossier_donnees / "depot"

    @property
    def dossier_traites(self) -> Path:
        return self.dossier_donnees / "traites"

    @property
    def dossier_rejets(self) -> Path:
        return self.dossier_donnees / "rejets"

    @property
    def chemin_base(self) -> Path:
        return self.dossier_donnees / "energie.duckdb"

    def preparer_dossiers(self) -> None:
        for dossier in (
            self.dossier_reference,
            self.dossier_depot,
            self.dossier_traites,
            self.dossier_rejets,
        ):
            dossier.mkdir(parents=True, exist_ok=True)

    @classmethod
    def depuis_environnement(
        cls, environ: Mapping[str, str] | None = None
    ) -> Configuration:
        valeurs = os.environ if environ is None else environ
        dossier = Path(valeurs.get("DOSSIER_DONNEES", "./data")).expanduser()
        intervalle = float(valeurs.get("INTERVALLE_SECONDES", "5"))
        delai = float(valeurs.get("DELAI_STABILITE_SECONDES", "2"))
        if intervalle <= 0:
            raise ValueError("INTERVALLE_SECONDES doit être strictement positif")
        if delai < 0:
            raise ValueError("DELAI_STABILITE_SECONDES ne peut pas être négatif")
        return cls(
            dossier_donnees=dossier,
            intervalle_secondes=intervalle,
            delai_stabilite_secondes=delai,
            mode_local=valeurs.get("MODE_LOCAL", "1").lower()
            in {"1", "true", "oui", "yes"},
            demarrer_surveillance=valeurs.get(
                "DEMARRER_SURVEILLANCE", "1"
            ).lower()
            in {"1", "true", "oui", "yes"},
        )
