from __future__ import annotations

import time
from dataclasses import replace

from fastapi.testclient import TestClient

from suivi_energie.api.app import creer_application
from suivi_energie.config import Configuration

MOIS_2025 = [f"2025-{mois:02d}" for mois in range(1, 13)]


def _configuration_simulation(configuration: Configuration) -> Configuration:
    return replace(
        configuration,
        intervalle_secondes=0.05,
        delai_stabilite_secondes=0.0,
        demarrer_surveillance=True,
    )


def _attendre_simulation(
    client: TestClient, condition, timeout: float = 45.0
) -> dict:
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        etat = client.get("/simulation").json()
        if condition(etat):
            return etat
        time.sleep(0.15)
    raise AssertionError(f"condition non atteinte ; dernier état : {etat}")


def test_simulation_charge_les_douze_mois_automatiquement(
    configuration_annuelle: Configuration,
) -> None:
    configuration = _configuration_simulation(configuration_annuelle)
    with TestClient(creer_application(configuration)) as client:
        initial = client.get("/simulation").json()
        assert initial["en_cours"] is False
        assert initial["mois_reference"] == MOIS_2025
        assert initial["mois_integres"] == []
        assert initial["mois_restants"] == MOIS_2025

        reponse = client.post(
            "/simulation/demarrer", json={"delai_minutes": 0.001}
        )
        assert reponse.status_code == 200
        demarrage = reponse.json()
        assert demarrage["en_cours"] is True
        assert demarrage["delai_minutes"] == 0.001

        deuxieme = client.post(
            "/simulation/demarrer", json={"delai_minutes": 1}
        )
        assert deuxieme.status_code == 409

        etat = _attendre_simulation(
            client, lambda courant: not courant["en_cours"]
        )
        assert etat["mois_integres"] == MOIS_2025
        assert etat["mois_restants"] == []
        assert etat["prochain_mois"] is None
        assert "Terminé" in etat["message"]

        for mois in (MOIS_2025[0], MOIS_2025[-1]):
            bilans = client.get(
                "/bilans", params={"mois": mois}
            ).json()["bilans"]
            assert len(bilans) == 5
        assert sorted(
            chemin.name for chemin in configuration.dossier_traites.iterdir()
        ) == [f"releves-{mois}.csv" for mois in MOIS_2025]
        assert list(configuration.dossier_depot.iterdir()) == []

        deja = client.post(
            "/simulation/demarrer", json={"delai_minutes": 1}
        )
        assert deja.status_code == 200
        assert deja.json()["en_cours"] is False
        assert "déjà intégrés" in deja.json()["message"]

        reset = client.post("/reinitialiser")
        assert reset.status_code == 200
        etat_reset = reset.json()["etat"]
        assert etat_reset["en_cours"] is False
        assert etat_reset["mois_integres"] == []
        assert etat_reset["mois_restants"] == MOIS_2025
        assert client.get(
            "/bilans", params={"mois": "2025-01"}
        ).json()["bilans"] == []
        for dossier in (
            configuration.dossier_depot,
            configuration.dossier_traites,
            configuration.dossier_rejets,
        ):
            assert list(dossier.iterdir()) == []
        assert len(
            list(configuration.dossier_reference.glob("releves-*.csv"))
        ) == 12


def test_reinitialiser_interrompt_une_simulation_en_cours(
    configuration_annuelle: Configuration,
) -> None:
    configuration = _configuration_simulation(configuration_annuelle)
    with TestClient(creer_application(configuration)) as client:
        reponse = client.post(
            "/simulation/demarrer", json={"delai_minutes": 1}
        )
        assert reponse.status_code == 200
        etat = _attendre_simulation(
            client,
            lambda courant: len(courant["mois_integres"]) >= 1,
            timeout=10,
        )
        assert etat["en_cours"] is True
        assert etat["mois_restants"]
        assert client.get(
            "/bilans", params={"mois": etat["mois_integres"][0]}
        ).json()["bilans"]

        reset = client.post("/reinitialiser")
        assert reset.status_code == 200
        resultat = reset.json()
        assert resultat["etat"]["en_cours"] is False
        assert resultat["etat"]["mois_integres"] == []
        assert resultat["etat"]["mois_restants"] == MOIS_2025
        assert resultat["message"].startswith("Système réinitialisé")

        time.sleep(0.5)
        assert client.get("/simulation").json()["mois_integres"] == []
        assert client.get(
            "/bilans", params={"mois": "2025-01"}
        ).json()["bilans"] == []
        assert list(configuration.dossier_depot.iterdir()) == []
        assert list(configuration.dossier_traites.iterdir()) == []


def test_controles_de_simulation_presents_et_parametres_valides(
    configuration_annuelle: Configuration,
) -> None:
    with TestClient(creer_application(configuration_annuelle)) as client:
        for valeur in (0, -1, 1441):
            reponse = client.post(
                "/simulation/demarrer", json={"delai_minutes": valeur}
            )
            assert reponse.status_code == 422

        page = client.get("/").text
        assert 'id="delai-minutes"' in page
        assert 'id="lancer-chargement"' in page
        assert 'id="charger-suivant"' in page
        assert 'id="reinitialiser"' in page
        assert 'id="lancer-integration"' in page
        assert "Lancer le chargement" in page
        assert "Mois suivant maintenant" in page
        assert "Boucle automatique" in page
        assert "Réinitialiser" in page
        assert 'fetch("/simulation/demarrer"' in page
        assert 'fetch("/simulation/mois-suivant"' in page
        assert 'fetch("/reinitialiser"' in page
        assert 'fetch("/simulation"' in page


def test_charger_mois_suivant_depose_un_seul_mois_a_la_fois(
    configuration_annuelle: Configuration,
) -> None:
    configuration = _configuration_simulation(configuration_annuelle)
    with TestClient(creer_application(configuration)) as client:
        etat = client.get("/simulation").json()
        assert etat["boucle"]["surveillance_active"] is True
        assert etat["boucle"]["intervalle_secondes"] == 0.05
        assert etat["boucle"]["delai_stabilite_secondes"] == 0.0
        assert etat["boucle"]["prochain_passage_secondes"] is not None

        reponse = client.post("/simulation/mois-suivant")
        assert reponse.status_code == 200
        apres = reponse.json()
        assert apres["en_cours"] is False
        assert apres["mois_integres"] == ["2025-01"]
        assert apres["prochain_mois"] == "2025-02"
        assert "prêt à être chargé" in apres["message"]

        time.sleep(0.3)
        assert client.get("/simulation").json()["mois_integres"] == [
            "2025-01"
        ]

        deuxieme = client.post("/simulation/mois-suivant").json()
        assert deuxieme["mois_integres"] == ["2025-01", "2025-02"]
        assert deuxieme["prochain_mois"] == "2025-03"


def test_charger_mois_suivant_raccourcit_le_delai_de_rotation(
    configuration_annuelle: Configuration,
) -> None:
    configuration = _configuration_simulation(configuration_annuelle)
    with TestClient(creer_application(configuration)) as client:
        reponse = client.post(
            "/simulation/demarrer", json={"delai_minutes": 1}
        )
        assert reponse.status_code == 200
        etat = _attendre_simulation(
            client,
            lambda courant: (
                courant["en_cours"]
                and len(courant["mois_integres"]) == 1
                and courant["secondes_avant_prochain"] is not None
            ),
            timeout=10,
        )
        assert etat["mois_integres"] == ["2025-01"]
        assert etat["secondes_avant_prochain"] > 0

        debut = time.monotonic()
        reponse = client.post("/simulation/mois-suivant")
        assert reponse.status_code == 200
        etat = _attendre_simulation(
            client,
            lambda courant: len(courant["mois_integres"]) >= 2,
            timeout=8,
        )
        duree = time.monotonic() - debut

        assert duree < 8
        assert etat["en_cours"] is True
        assert "2025-02" in etat["mois_integres"]
        assert client.post("/reinitialiser").status_code == 200
