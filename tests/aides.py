"""Petits utilitaires partagés par les tests locaux."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.generer_donnees import generer_donnees
from suivi_energie.adaptateurs.duckdb_local import StockageDuckDB
from suivi_energie.config import Configuration


class HorlogeReglable:
    """Horloge de test que l'on avance à la demande."""

    def __init__(self, instant: datetime | None = None):
        self.instant = instant or datetime(
            2025, 4, 1, 8, 0, tzinfo=timezone.utc
        )
        self.appels = 0

    def __call__(self) -> datetime:
        self.appels += 1
        return self.instant

    def avancer(self, **duree: float) -> None:
        self.instant += timedelta(**duree)


def creer_configuration(
    dossier: Path,
    *,
    intervalle_secondes: float = 0.05,
    delai_stabilite_secondes: float = 0.0,
) -> Configuration:
    configuration = Configuration(
        dossier_donnees=dossier,
        intervalle_secondes=intervalle_secondes,
        delai_stabilite_secondes=delai_stabilite_secondes,
        demarrer_surveillance=False,
    )
    configuration.preparer_dossiers()
    generer_donnees(configuration.dossier_reference)
    return configuration


def ouvrir_stockage(configuration: Configuration) -> StockageDuckDB:
    stockage = StockageDuckDB(configuration.chemin_base)
    try:
        stockage.charger_references(configuration.dossier_reference)
    except Exception:
        stockage.fermer()
        raise
    return stockage


RELEVES_INVALIDES = (
    "compteur_id,date,kwh,kwh_heures_creuses\n"
    "CH-01,2025-03-01,-5,0\n"
    "CH-01,2025-03-02,10,20\n"
    "CH-01,2025-02-28,10,1\n"
    "ZZ-99,2025-03-01,1,0\n"
)
