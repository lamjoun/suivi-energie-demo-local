from __future__ import annotations

import shutil

import pytest

from suivi_energie.adaptateurs.duckdb_local import StockageDuckDB
from suivi_energie.adaptateurs.integration_locale import ServiceIntegration
from suivi_energie.adaptateurs.questions import (
    AucuneDonnee,
    ParametreInvalide,
    QuestionIntrouvable,
    QuestionsService,
    lister_questions,
)
from suivi_energie.config import Configuration
from tests.aides import HorlogeReglable
from tests.oracle.questions import (
    CAS_REFERENCE,
    CAS_VARIANTES,
    ReponsesAttenduesCSV,
)


@pytest.fixture
def questions_pretes(
    configuration_locale: Configuration, stockage_local: StockageDuckDB
) -> tuple[QuestionsService, ReponsesAttenduesCSV]:
    source = configuration_locale.dossier_depot / "releves-2025-03.csv"
    shutil.copy2(
        configuration_locale.dossier_reference / source.name, source
    )
    resultat = ServiceIntegration(
        configuration_locale, stockage_local, HorlogeReglable()
    ).integrer(source)
    assert resultat["statut"] == "integre"
    return (
        QuestionsService(stockage_local),
        ReponsesAttenduesCSV(configuration_locale.dossier_reference),
    )


def test_la_liste_contient_les_onze_questions_et_leurs_parametres() -> None:
    questions = lister_questions()

    assert [question["numero"] for question in questions] == list(range(1, 12))
    assert all(question["titre"] for question in questions)
    assert all(question["parametres"] for question in questions)
    assert all(question["exemple"].startswith("/questions/") for question in questions)


@pytest.mark.parametrize(
    "cas",
    CAS_REFERENCE,
    ids=[f"question-{cas['numero']}" for cas in CAS_REFERENCE],
)
def test_chaque_question_correspond_au_calcul_independant_des_csv(
    cas: dict,
    questions_pretes: tuple[QuestionsService, ReponsesAttenduesCSV],
) -> None:
    questions, attendus = questions_pretes

    reponse = questions.repondre(cas["numero"], cas["parametres"])

    assert reponse["question"] == cas["numero"]
    assert reponse["parametres"] == cas["parametres"]
    assert reponse["resultat"] == attendus.repondre(
        cas["numero"], cas["parametres"]
    )


@pytest.mark.parametrize(
    "cas",
    CAS_VARIANTES,
    ids=[
        f"question-{cas['numero']}-variante-{indice}"
        for indice, cas in enumerate(CAS_VARIANTES, start=1)
    ],
)
def test_les_filtres_facultatifs_correspondent_aussi_aux_csv(
    cas: dict,
    questions_pretes: tuple[QuestionsService, ReponsesAttenduesCSV],
) -> None:
    questions, attendus = questions_pretes

    resultat = questions.repondre(cas["numero"], cas["parametres"])["resultat"]

    assert resultat == attendus.repondre(cas["numero"], cas["parametres"])


def test_les_questions_6_9_et_11_portent_bien_sur_le_mois_de_reference(
    questions_pretes: tuple[QuestionsService, ReponsesAttenduesCSV],
) -> None:
    questions, attendus = questions_pretes
    cas = {cas["numero"]: cas["parametres"] for cas in CAS_REFERENCE}

    classement = questions.repondre(6, cas[6])["resultat"]
    evolution = questions.repondre(9, cas[9])["resultat"]
    meilleurs_jours = questions.repondre(11, cas[11])["resultat"]

    assert len(classement) == 5
    assert [ligne["nb_mois"] for ligne in classement] == [1] * 5
    assert evolution == [
        {
            "mois": "2025-03",
            "conso_totale_kwh": attendus.question_9("LYO")[0][
                "conso_totale_kwh"
            ],
        }
    ]
    assert len(meilleurs_jours) == 5
    assert all(
        ligne["date"].startswith("2025-03-") for ligne in meilleurs_jours
    )
    assert classement == attendus.question_6("2025")
    assert evolution == attendus.question_9("LYO")
    assert meilleurs_jours == attendus.question_11("2025-03")


def test_parametres_et_periodes_inconnus_sont_refuses(
    questions_pretes: tuple[QuestionsService, ReponsesAttenduesCSV],
) -> None:
    questions, _ = questions_pretes

    with pytest.raises(QuestionIntrouvable):
        questions.repondre(12, {})
    with pytest.raises(ParametreInvalide):
        questions.repondre(1, {"site": "LYO"})
    with pytest.raises(ParametreInvalide):
        questions.repondre(1, {"site": "LYO", "mois": "2025-13"})
    with pytest.raises(ParametreInvalide):
        questions.repondre(
            1, {"site": "LYO", "mois": "2025-03", "inconnu": "x"}
        )
    with pytest.raises(AucuneDonnee):
        questions.repondre(5, {"mois": "2025-04"})
    with pytest.raises(AucuneDonnee):
        questions.repondre(1, {"site": "LYO", "mois": "2025-04"})
    with pytest.raises(ParametreInvalide):
        questions.repondre(11, {})
    with pytest.raises(ParametreInvalide):
        questions.repondre(11, {"annee": "2025", "mois": "2024-03"})
    with pytest.raises(AucuneDonnee):
        questions.repondre(11, {"annee": "2024"})
