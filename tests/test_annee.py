from __future__ import annotations

from suivi_energie.adaptateurs.duckdb_local import StockageDuckDB
from suivi_energie.adaptateurs.questions import QuestionsService
from suivi_energie.config import Configuration
from tests.oracle.questions import ReponsesAttenduesCSV

MOIS_2025 = [f"2025-{mois:02d}" for mois in range(1, 13)]


def test_les_douze_mois_sont_integres_sans_doublon(
    annee_integree: tuple[Configuration, StockageDuckDB],
) -> None:
    configuration, stockage = annee_integree

    assert stockage.lire_lignes("SELECT COUNT(*) FROM releves")[0][0] == 4380
    assert (
        stockage.lire_lignes("SELECT COUNT(*) FROM bilans_mensuels")[0][0]
        == 60
    )
    assert stockage.lire_mois_disponibles() == MOIS_2025
    assert list(configuration.dossier_depot.iterdir()) == []
    assert sorted(
        chemin.name for chemin in configuration.dossier_traites.iterdir()
    ) == [f"releves-{mois}.csv" for mois in MOIS_2025]
    assert list(configuration.dossier_rejets.iterdir()) == []

    for mois in MOIS_2025:
        bilans = stockage.lire_bilans(mois)
        assert len(bilans) == 5
        assert {bilan["site_id"] for bilan in bilans} == {
            "BRE",
            "LIL",
            "LYO",
            "MPL",
            "NAN",
        }


def test_les_questions_6_9_et_11_portent_sur_toute_l_annee(
    annee_integree: tuple[Configuration, StockageDuckDB],
) -> None:
    configuration, stockage = annee_integree
    questions = QuestionsService(stockage)
    attendus = ReponsesAttenduesCSV(configuration.dossier_reference)

    classement = questions.repondre(6, {"annee": "2025"})["resultat"]
    evolution = questions.repondre(9, {"site": "LYO"})["resultat"]
    jours_annee = questions.repondre(11, {"annee": "2025"})["resultat"]
    jours_lyon = questions.repondre(
        11, {"annee": "2025", "site": "LYO"}
    )["resultat"]

    assert classement == attendus.question_6("2025")
    assert len(classement) == 5
    assert all(ligne["nb_mois"] == 12 for ligne in classement)

    assert evolution == attendus.question_9("LYO")
    assert [ligne["mois"] for ligne in evolution] == MOIS_2025
    assert len({ligne["conso_totale_kwh"] for ligne in evolution}) > 1

    assert jours_annee == attendus.question_11(annee="2025")
    assert len(jours_annee) == 5
    assert all(ligne["date"].startswith("2025-") for ligne in jours_annee)
    assert jours_lyon == attendus.question_11(annee="2025", site="LYO")

    assert (
        questions.repondre(
            9, {"site": "LYO", "annee": "2025"}
        )["resultat"]
        == evolution
    )


def test_les_questions_mensuelles_sont_conformes_pour_chaque_mois(
    annee_integree: tuple[Configuration, StockageDuckDB],
) -> None:
    configuration, stockage = annee_integree
    questions = QuestionsService(stockage)
    attendus = ReponsesAttenduesCSV(configuration.dossier_reference)

    for mois in MOIS_2025:
        for numero, parametres in (
            (1, {"site": "LYO", "mois": mois}),
            (4, {"compteur": "CH-01", "mois": mois}),
            (5, {"mois": mois}),
            (10, {"mois": mois}),
            (11, {"mois": mois}),
        ):
            assert questions.repondre(numero, parametres)["resultat"] == (
                attendus.repondre(numero, parametres)
            ), (mois, numero)
