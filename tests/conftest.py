from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from scripts.generer_donnees import generer_annee
from suivi_energie.adaptateurs.duckdb_local import StockageDuckDB
from suivi_energie.adaptateurs.integration_locale import ServiceIntegration
from suivi_energie.config import Configuration
from tests.aides import HorlogeReglable, creer_configuration, ouvrir_stockage

RACINE_DEPOT = Path(__file__).resolve().parents[1]
DOSSIER_TEMPORAIRE = RACINE_DEPOT / ".tmp-tests"


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """Dossier temporaire accessible sur Windows comme sur Linux.

    Le dossier système de pytest est créé avec un mode restrictif que certains
    postes Windows Python 3.13 refusent ensuite de lister. On le remplace par
    un dossier court dans le dépôt, supprimé après chaque test.
    """
    dossier = DOSSIER_TEMPORAIRE / uuid.uuid4().hex
    dossier.mkdir(parents=True)
    try:
        yield dossier
    finally:
        shutil.rmtree(dossier, ignore_errors=True)


@pytest.fixture
def configuration_locale(tmp_path: Path) -> Configuration:
    """Configuration isolée avec les trois CSV de référence générés."""
    return creer_configuration(tmp_path / "donnees")


@pytest.fixture
def stockage_local(configuration_locale: Configuration) -> Iterator[StockageDuckDB]:
    stockage = ouvrir_stockage(configuration_locale)
    try:
        yield stockage
    finally:
        stockage.fermer()


@pytest.fixture
def configuration_annuelle(
    configuration_locale: Configuration,
) -> Configuration:
    """Configuration isolée dont la référence couvre les 12 mois de 2025."""
    generer_annee(configuration_locale.dossier_reference, 2025)
    return configuration_locale


@pytest.fixture
def annee_integree(
    configuration_annuelle: Configuration,
) -> Iterator[tuple[Configuration, StockageDuckDB]]:
    """Base locale contenant les 12 mois de 2025, intégrés dans l'ordre."""
    stockage = ouvrir_stockage(configuration_annuelle)
    horloge = HorlogeReglable()
    service = ServiceIntegration(configuration_annuelle, stockage, horloge)
    try:
        for source in sorted(
            configuration_annuelle.dossier_reference.glob("releves-2025-*.csv")
        ):
            copie = configuration_annuelle.dossier_depot / source.name
            shutil.copy2(source, copie)
            resultat = service.integrer(copie)
            assert resultat["statut"] == "integre"
            horloge.avancer(hours=1)
        yield configuration_annuelle, stockage
    finally:
        stockage.fermer()
