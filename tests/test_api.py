from __future__ import annotations

import shutil
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from suivi_energie.api.app import creer_application
from suivi_energie.config import Configuration
from tests.aides import RELEVES_INVALIDES
from tests.oracle.questions import CAS_REFERENCE, ReponsesAttenduesCSV


@pytest.fixture
def client(configuration_locale: Configuration):
    with TestClient(creer_application(configuration_locale)) as client:
        yield client


def _deposer_reference(configuration: Configuration) -> Path:
    source = configuration.dossier_depot / "releves-2025-03.csv"
    shutil.copy2(configuration.dossier_reference / source.name, source)
    return source


def _declencher_integration(client: TestClient) -> dict:
    for _ in range(3):
        reponse = client.post("/integration")
        assert reponse.status_code == 200
        resultats = reponse.json()["resultats"]
        if resultats:
            return resultats[0]
    raise AssertionError("le fichier n'a jamais été reconnu comme prêt")


def _attendre_cinq_bilans(client: TestClient) -> list[dict]:
    limite = time.monotonic() + 5.0
    while time.monotonic() < limite:
        reponse = client.get("/bilans", params={"mois": "2025-03"})
        assert reponse.status_code == 200
        bilans = reponse.json()["bilans"]
        if len(bilans) == 5:
            return bilans
        time.sleep(0.02)
    raise AssertionError("la boucle de fond n'a pas produit les cinq bilans")


def test_sante_page_et_liste_des_questions_au_demarrage(
    client: TestClient, configuration_locale: Configuration
) -> None:
    assert client.get("/sante").json() == {"statut": "ok"}
    reponse = client.get("/questions")
    assert reponse.status_code == 200
    questions = reponse.json()["questions"]
    assert [question["numero"] for question in questions] == list(range(1, 12))
    assert len(list(configuration_locale.dossier_depot.iterdir())) == 0

    bilans = client.get("/bilans", params={"mois": "2025-03"})
    assert bilans.status_code == 200
    assert bilans.json() == {"mois": "2025-03", "bilans": []}

    page = client.get("/")
    assert page.status_code == 200
    assert "Suivi énergie" in page.text
    assert "Aucun bilan pour le moment." in page.text
    assert "Lancer l’intégration" in page.text
    assert client.get("/docs").status_code == 200


def test_la_page_annonce_le_rechargement_automatique_et_propose_un_bouton(
    client: TestClient,
) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert '<noscript><meta http-equiv="refresh" content="30"></noscript>' in page.text
    assert "Actualisation automatique (vérification toutes les 2 s)" in page.text
    assert 'id="recharger-page"' in page.text
    assert ">↻ Recharger</button>" in page.text
    assert 'getElementById("recharger-page")' in page.text
    assert 'data-version-donnees="' in page.text
    assert 'fetch("/version-donnees", {cache: "no-store"})' in page.text
    assert "setInterval(verifierVersionDonnees, 2000)" in page.text


def test_depot_valide_par_http_puis_bilans_et_page(
    client: TestClient, configuration_locale: Configuration
) -> None:
    _deposer_reference(configuration_locale)

    resultat = _declencher_integration(client)

    assert resultat["statut"] == "integre"
    assert resultat["nb_bilans"] == 5
    reponse = client.get("/bilans", params={"mois": "2025-03"})
    assert reponse.status_code == 200
    bilans = reponse.json()["bilans"]
    assert len(bilans) == 5
    assert {bilan["site_id"] for bilan in bilans} == {
        "BRE",
        "LIL",
        "LYO",
        "MPL",
        "NAN",
    }
    assert all(bilan["date_ingestion"].endswith("Z") for bilan in bilans)

    page = client.get("/")
    assert page.status_code == 200
    assert "Siège Part-Dieu" in page.text
    assert "Objectif dépassé" in page.text
    assert "Bilans de 2025-03" in page.text
    assert "releves-2025-03.csv" in page.text
    assert "Aucun fichier rejeté." in page.text


def test_version_donnees_change_apres_une_integration(
    client: TestClient, configuration_locale: Configuration
) -> None:
    avant = client.get("/version-donnees")
    assert avant.status_code == 200
    assert avant.headers["cache-control"] == "no-store"
    assert avant.json()["bilans"] == 0
    assert avant.json()["derniere_ingestion"] is None

    _deposer_reference(configuration_locale)
    assert _declencher_integration(client)["statut"] == "integre"

    apres = client.get("/version-donnees").json()
    assert apres["bilans"] == 5
    assert apres["derniere_ingestion"] is not None
    assert apres["version"] != avant.json()["version"]


def test_les_onze_questions_repondent_par_http_comme_l_oracle_csv(
    client: TestClient, configuration_locale: Configuration
) -> None:
    _deposer_reference(configuration_locale)
    assert _declencher_integration(client)["statut"] == "integre"
    attendus = ReponsesAttenduesCSV(configuration_locale.dossier_reference)

    for cas in CAS_REFERENCE:
        reponse = client.get(
            f"/questions/{cas['numero']}", params=cas["parametres"]
        )
        assert reponse.status_code == 200, reponse.text
        assert reponse.json()["resultat"] == attendus.repondre(
            cas["numero"], cas["parametres"]
        )


def test_un_depot_invalide_affiche_ses_erreurs_sans_ecrire_de_bilan(
    client: TestClient, configuration_locale: Configuration
) -> None:
    source = configuration_locale.dossier_depot / "releves-2025-03.csv"
    source.write_text(RELEVES_INVALIDES, encoding="utf-8")

    resultat = _declencher_integration(client)

    assert resultat["statut"] == "rejete"
    assert resultat["erreur"] == "donnees_invalides"
    bilans = client.get("/bilans", params={"mois": "2025-03"}).json()["bilans"]
    assert bilans == []
    page = client.get("/")
    assert page.status_code == 200
    assert "donnees_invalides" in page.text
    assert "kWh négatif" in page.text
    assert "compteur inconnu « ZZ-99 »" in page.text
    assert "Aucun fichier traité pour le moment." in page.text
    assert source.exists() is False
    assert (configuration_locale.dossier_rejets / source.name).exists()
    assert (
        configuration_locale.dossier_rejets
        / "releves-2025-03.erreurs.json"
    ).exists()


def test_les_erreurs_http_distinguent_parametre_absent_et_donnee_absente(
    client: TestClient,
) -> None:
    assert client.get("/questions/12").status_code == 404
    assert client.get("/questions/5").status_code == 422
    assert client.get("/questions/5", params={"mois": "2025-04"}).status_code == 404
    assert (
        client.get(
            "/questions/1",
            params={"site": "LYO", "mois": "2025-03", "extra": "x"},
        ).status_code
        == 422
    )
    assert (
        client.get("/questions/1", params={"site": "LYO", "mois": "2025-13"}).status_code
        == 422
    )
    assert client.get("/bilans", params={"mois": "mars"}).status_code == 422
    assert client.get("/questions/abc").status_code == 422


def test_la_boucle_de_l_application_integre_sans_clic(
    configuration_locale: Configuration,
) -> None:
    configuration = replace(
        configuration_locale,
        intervalle_secondes=0.01,
        delai_stabilite_secondes=0.0,
        demarrer_surveillance=True,
    )
    with TestClient(creer_application(configuration)) as client:
        _deposer_reference(configuration)
        bilans = _attendre_cinq_bilans(client)

    assert len(bilans) == 5
    assert (
        configuration.dossier_traites / "releves-2025-03.csv"
    ).exists()
    assert list(configuration.dossier_depot.iterdir()) == []


def test_integration_http_est_absente_hors_mode_local(
    configuration_locale: Configuration,
) -> None:
    configuration = replace(configuration_locale, mode_local=False)
    with TestClient(creer_application(configuration)) as client:
        assert client.post("/integration").status_code == 404
        assert client.get("/simulation").status_code == 404
        assert client.post(
            "/simulation/demarrer", json={"delai_minutes": 1}
        ).status_code == 404
        assert client.post("/reinitialiser").status_code == 404
        page = client.get("/")
        assert page.status_code == 200
        assert 'id="lancer-integration"' not in page.text
        assert 'id="lancer-chargement"' not in page.text
        assert 'id="charger-suivant"' not in page.text
        assert '<noscript><meta http-equiv="refresh" content="30"></noscript>' in page.text
        assert 'id="recharger-page"' in page.text
        assert 'fetch("/version-donnees", {cache: "no-store"})' in page.text
        assert client.post("/simulation/mois-suivant").status_code == 404


def test_api_avec_les_douze_mois_et_les_questions_annuelles(
    configuration_annuelle: Configuration,
) -> None:
    application = creer_application(configuration_annuelle)
    with TestClient(application) as client:
        for source in sorted(
            configuration_annuelle.dossier_reference.glob("releves-2025-*.csv")
        ):
            copie = configuration_annuelle.dossier_depot / source.name
            shutil.copy2(source, copie)
            resultat = application.state.service.integrer(copie)
            assert resultat["statut"] == "integre"

        attendus = ReponsesAttenduesCSV(
            configuration_annuelle.dossier_reference
        )
        for mois in (f"2025-{numero:02d}" for numero in range(1, 13)):
            bilans = client.get(
                "/bilans", params={"mois": mois}
            ).json()["bilans"]
            assert len(bilans) == 5

        reponse = client.get("/questions/6", params={"annee": "2025"})
        assert reponse.status_code == 200
        assert reponse.json()["resultat"] == attendus.question_6("2025")
        assert all(
            ligne["nb_mois"] == 12 for ligne in reponse.json()["resultat"]
        )

        reponse = client.get("/questions/9", params={"site": "LYO"})
        assert reponse.status_code == 200
        assert reponse.json()["resultat"] == attendus.question_9("LYO")
        assert len(reponse.json()["resultat"]) == 12

        reponse = client.get("/questions/11", params={"annee": "2025"})
        assert reponse.status_code == 200
        assert reponse.json()["resultat"] == attendus.question_11(
            annee="2025"
        )

        reponse = client.get(
            "/questions/11", params={"annee": "2025", "site": "LYO"}
        )
        assert reponse.status_code == 200
        assert reponse.json()["resultat"] == attendus.question_11(
            annee="2025", site="LYO"
        )

        reponse = client.get(
            "/questions/11", params={"mois": "2025-03"}
        )
        assert reponse.status_code == 200
        assert reponse.json()["resultat"] == attendus.question_11(
            mois="2025-03"
        )

        page = client.get("/", params={"mois": "2025-12"})
        assert page.status_code == 200
        assert "Bilans de 2025-12" in page.text
        assert "2025-01" in page.text
