from __future__ import annotations

import csv
import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from suivi_energie.adaptateurs.integration_locale import ServiceIntegration
from suivi_energie.adaptateurs.duckdb_local import StockageDuckDB
from suivi_energie.config import Configuration
from tests.aides import RELEVES_INVALIDES, HorlogeReglable
from tests.oracle.questions import ReponsesAttenduesCSV


@pytest.fixture
def contexte_integration(
    configuration_locale: Configuration, stockage_local: StockageDuckDB
) -> tuple[Configuration, StockageDuckDB, ServiceIntegration, HorlogeReglable]:
    horloge = HorlogeReglable()
    service = ServiceIntegration(configuration_locale, stockage_local, horloge)
    return configuration_locale, stockage_local, service, horloge


def _compter(stockage: StockageDuckDB, table: str) -> int:
    return int(stockage.lire_lignes(f"SELECT COUNT(*) FROM {table}")[0][0])


def _copier_releves(configuration: Configuration) -> Path:
    source = configuration.dossier_depot / "releves-2025-03.csv"
    shutil.copy2(configuration.dossier_reference / source.name, source)
    return source


def test_depot_valide_produit_cinq_bilans_et_deplace_le_fichier(
    contexte_integration: tuple[
        Configuration, StockageDuckDB, ServiceIntegration, HorlogeReglable
    ],
) -> None:
    configuration, stockage, service, _ = contexte_integration
    source = _copier_releves(configuration)
    contenu = source.read_bytes()

    resultat = service.integrer(source)

    assert resultat["statut"] == "integre"
    assert resultat["erreur"] is None
    assert resultat["details"] == []
    assert resultat["nb_bilans"] == 5
    assert resultat["nb_releves"] == 372
    assert resultat["date_traitement"] == "2025-04-01T08:00:00+00:00"
    assert resultat["destination"] == "traites/releves-2025-03.csv"

    destination = configuration.dossier_traites / source.name
    assert not source.exists()
    assert list(configuration.dossier_depot.iterdir()) == []
    assert list(configuration.dossier_traites.iterdir()) == [destination]
    assert list(configuration.dossier_rejets.iterdir()) == []
    assert destination.read_bytes() == contenu

    assert _compter(stockage, "releves") == 372
    assert _compter(stockage, "bilans_mensuels") == 5
    assert stockage.lire_mois_disponibles() == ["2025-03"]

    bilans = stockage.lire_bilans("2025-03")
    assert [bilan["site_id"] for bilan in bilans] == [
        "BRE",
        "LIL",
        "LYO",
        "MPL",
        "NAN",
    ]
    attendus = ReponsesAttenduesCSV(configuration.dossier_reference)
    for bilan in bilans:
        q1 = attendus.question_1(bilan["site_id"], "2025-03")
        assert bilan["ville"] == q1["ville"]
        assert bilan["libelle"] == q1["libelle"]
        assert bilan["conso_totale_kwh"] == q1["conso_totale_kwh"]
        assert bilan["date_ingestion"] == "2025-04-01T08:00:00Z"
    assert [b["site_id"] for b in bilans if b["objectif_depasse"]] == [
        "LIL",
        "LYO",
        "MPL",
    ]


def test_les_releves_ecrits_en_base_sont_ceux_du_csv(
    contexte_integration: tuple[
        Configuration, StockageDuckDB, ServiceIntegration, HorlogeReglable
    ],
) -> None:
    configuration, stockage, service, _ = contexte_integration
    chemin = configuration.dossier_reference / "releves-2025-03.csv"
    with chemin.open(encoding="utf-8", newline="") as flux:
        attendus = sorted(
            (
                ligne["compteur_id"],
                date.fromisoformat(ligne["date"]),
                float(ligne["kwh"]),
                float(ligne["kwh_heures_creuses"]),
            )
            for ligne in csv.DictReader(flux)
        )

    resultat = service.integrer(_copier_releves(configuration))

    assert resultat["statut"] == "integre"
    assert len(attendus) == 372
    assert sorted(
        stockage.lire_lignes(
            """
            SELECT compteur_id, date, kwh, kwh_heures_creuses
            FROM releves
            """
        )
    ) == attendus


def test_un_identifiant_de_compteur_contenant_un_separateur_est_refuse(
    configuration_locale: Configuration,
    stockage_local: StockageDuckDB,
) -> None:
    chemin = configuration_locale.dossier_reference / "compteurs.csv"
    lignes = chemin.read_text(encoding="utf-8").splitlines()
    colonnes = lignes[1].split(",")
    colonnes[0] += "|x"
    lignes[1] = ",".join(colonnes)
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="séparateur"):
        stockage_local.charger_references(configuration_locale.dossier_reference)


def test_l_horloge_est_lue_a_chaque_integration_et_pas_au_demarrage(
    contexte_integration: tuple[
        Configuration, StockageDuckDB, ServiceIntegration, HorlogeReglable
    ],
) -> None:
    configuration, stockage, service, horloge = contexte_integration
    assert horloge.appels == 0

    premiere_source = _copier_releves(configuration)
    service.integrer(premiere_source)
    assert horloge.appels == 1
    assert {
        bilan["date_ingestion"] for bilan in stockage.lire_bilans("2025-03")
    } == {"2025-04-01T08:00:00Z"}
    assert not premiere_source.exists()

    horloge.avancer(hours=2)
    seconde_source = _copier_releves(configuration)
    service.integrer(seconde_source)
    assert horloge.appels == 2
    assert {
        bilan["date_ingestion"] for bilan in stockage.lire_bilans("2025-03")
    } == {"2025-04-01T10:00:00Z"}


def test_le_meme_mois_depose_deux_fois_remplace_sans_doublon(
    contexte_integration: tuple[
        Configuration, StockageDuckDB, ServiceIntegration, HorlogeReglable
    ],
) -> None:
    configuration, stockage, service, horloge = contexte_integration
    premiere_source = _copier_releves(configuration)
    service.integrer(premiere_source)
    bilans_avant = stockage.lire_bilans("2025-03")

    horloge.avancer(hours=3)
    contenu = (configuration.dossier_reference / "releves-2025-03.csv").read_text(
        encoding="utf-8"
    )
    lignes = contenu.splitlines()
    colonnes = lignes[1].split(",")
    colonnes[2] = str(float(colonnes[2]) + 10.0)
    lignes[1] = ",".join(colonnes)
    seconde_source = configuration.dossier_depot / "releves-2025-03.csv"
    seconde_source.write_text("\n".join(lignes) + "\n", encoding="utf-8")

    resultat = service.integrer(seconde_source)

    assert resultat["statut"] == "integre"
    assert _compter(stockage, "releves") == 372
    assert _compter(stockage, "bilans_mensuels") == 5
    assert stockage.lire_mois_disponibles() == ["2025-03"]
    assert list(configuration.dossier_traites.iterdir()) == [
        configuration.dossier_traites / "releves-2025-03.csv"
    ]
    assert list(configuration.dossier_depot.iterdir()) == []

    bilans_apres = stockage.lire_bilans("2025-03")
    assert {b["date_ingestion"] for b in bilans_apres} == {
        "2025-04-01T11:00:00Z"
    }
    avant_par_site = {b["site_id"]: b for b in bilans_avant}
    for bilan in bilans_apres:
        attendu = avant_par_site[bilan["site_id"]]["conso_totale_kwh"]
        if bilan["site_id"] == "LYO":
            attendu += 10.0
        assert bilan["conso_totale_kwh"] == pytest.approx(attendu)


def test_fichier_invalide_n_ecrit_rien_et_range_ses_erreurs(
    contexte_integration: tuple[
        Configuration, StockageDuckDB, ServiceIntegration, HorlogeReglable
    ],
) -> None:
    configuration, stockage, service, _ = contexte_integration
    source = configuration.dossier_depot / "releves-2025-03.csv"
    source.write_text(RELEVES_INVALIDES, encoding="utf-8")

    resultat = service.integrer(source)

    assert resultat["statut"] == "rejete"
    assert resultat["erreur"] == "donnees_invalides"
    assert resultat["nb_bilans"] == 0
    assert resultat["nb_releves"] == 0
    assert resultat["destination"] == "rejets/releves-2025-03.csv"
    details = "\n".join(resultat["details"])
    for attendu in (
        "Lyon / CH-01 : kWh négatif",
        "Lyon / CH-01 : heures creuses supérieures au total",
        "date 2025-02-28 hors du mois 2025-03",
        "compteur inconnu « ZZ-99 »",
    ):
        assert attendu in details
    assert details.count("heures creuses supérieures au total") == 1
    assert details.count("kWh négatif") == 1

    assert _compter(stockage, "releves") == 0
    assert _compter(stockage, "bilans_mensuels") == 0
    assert stockage.lire_mois_disponibles() == []
    assert list(configuration.dossier_traites.iterdir()) == []
    assert list(configuration.dossier_depot.iterdir()) == []
    assert (configuration.dossier_rejets / source.name).exists()
    document = json.loads(
        (configuration.dossier_rejets / "releves-2025-03.erreurs.json").read_text(
            encoding="utf-8"
        )
    )
    assert document["statut"] == "rejete"
    assert document["erreur"] == "donnees_invalides"
    assert document["details"] == resultat["details"]
    assert document["fichier"] == "releves-2025-03.csv"
    assert document["mois"] == "2025-03"


def test_un_rejet_posterieur_ne_modifie_pas_un_mois_deja_integre(
    contexte_integration: tuple[
        Configuration, StockageDuckDB, ServiceIntegration, HorlogeReglable
    ],
) -> None:
    configuration, stockage, service, horloge = contexte_integration
    service.integrer(_copier_releves(configuration))
    bilans_avant = stockage.lire_bilans("2025-03")
    contenu_archive = (
        configuration.dossier_traites / "releves-2025-03.csv"
    ).read_bytes()

    horloge.avancer(days=1)
    source = configuration.dossier_depot / "releves-2025-03.csv"
    source.write_text(RELEVES_INVALIDES, encoding="utf-8")
    resultat = service.integrer(source)

    assert resultat["statut"] == "rejete"
    assert _compter(stockage, "releves") == 372
    assert _compter(stockage, "bilans_mensuels") == 5
    assert stockage.lire_bilans("2025-03") == bilans_avant
    assert (
        configuration.dossier_traites / "releves-2025-03.csv"
    ).read_bytes() == contenu_archive
    assert (configuration.dossier_rejets / "releves-2025-03.csv").exists()
    assert (
        configuration.dossier_rejets / "releves-2025-03.erreurs.json"
    ).exists()
