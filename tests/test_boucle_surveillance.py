from __future__ import annotations

import asyncio
import time
from pathlib import Path

from suivi_energie.adaptateurs.boucle_surveillance import BoucleSurveillance
from suivi_energie.adaptateurs.integration_locale import ServiceIntegration
from tests.aides import (
    HorlogeReglable,
    creer_configuration,
    ouvrir_stockage,
)


def test_la_boucle_attend_une_taille_stable_avant_d_integrer(
    tmp_path: Path,
) -> None:
    configuration = creer_configuration(
        tmp_path / "donnees",
        intervalle_secondes=1.0,
        delai_stabilite_secondes=2.0,
    )
    stockage = ouvrir_stockage(configuration)
    try:
        service = ServiceIntegration(
            configuration, stockage, HorlogeReglable()
        )
        maintenant = [0.0]
        boucle = BoucleSurveillance(
            configuration, service, horloge=lambda: maintenant[0]
        )
        source = configuration.dossier_depot / "releves-2025-03.csv"
        contenu = (
            configuration.dossier_reference / "releves-2025-03.csv"
        ).read_bytes()
        source.write_bytes(contenu[: len(contenu) // 2])

        # Première observation, puis même taille mais délai encore trop court.
        assert boucle.scanner() == []
        maintenant[0] = 1.0
        assert boucle.scanner() == []
        assert source.exists()
        assert stockage.lire_lignes("SELECT COUNT(*) FROM releves")[0][0] == 0

        # La copie progresse : la taille change et le délai repart de zéro.
        source.write_bytes(contenu)
        maintenant[0] = 1.5
        assert boucle.scanner() == []
        maintenant[0] = 3.4
        assert boucle.scanner() == []
        assert source.exists()

        maintenant[0] = 3.5
        resultats = boucle.scanner()

        assert len(resultats) == 1
        assert resultats[0]["statut"] == "integre"
        assert resultats[0]["nb_bilans"] == 5
        assert resultats[0]["nb_releves"] == 372
        assert not source.exists()
        assert (
            configuration.dossier_traites / "releves-2025-03.csv"
        ).exists()
        assert stockage.lire_lignes("SELECT COUNT(*) FROM releves")[0][0] == 372
        assert (
            stockage.lire_lignes("SELECT COUNT(*) FROM bilans_mensuels")[0][0]
            == 5
        )

        # Le fichier déplacé ne déclenche pas un second traitement.
        maintenant[0] = 10.0
        assert boucle.scanner() == []
        assert stockage.lire_lignes("SELECT COUNT(*) FROM releves")[0][0] == 372
    finally:
        stockage.fermer()


def test_la_boucle_ignore_les_fichiers_qui_ne_sont_pas_des_releves_valides(
    tmp_path: Path,
) -> None:
    configuration = creer_configuration(tmp_path / "donnees")
    stockage = ouvrir_stockage(configuration)
    try:
        service = ServiceIntegration(
            configuration, stockage, HorlogeReglable()
        )
        maintenant = [0.0]
        boucle = BoucleSurveillance(
            configuration, service, horloge=lambda: maintenant[0]
        )
        (configuration.dossier_depot / "notes.csv").write_text(
            "à ignorer\n", encoding="utf-8"
        )
        (configuration.dossier_depot / "releves-2025-13.csv").write_text(
            "mois invalide\n", encoding="utf-8"
        )
        (configuration.dossier_depot / "releves-2025-03.csv.dossier").mkdir()

        assert boucle.scanner() == []
        maintenant[0] = 10.0
        assert boucle.scanner() == []
        assert len(list(configuration.dossier_depot.iterdir())) == 3
        assert list(configuration.dossier_traites.iterdir()) == []
        assert list(configuration.dossier_rejets.iterdir()) == []
    finally:
        stockage.fermer()


def test_la_boucle_ne_bloque_pas_les_autres_taches_pendant_l_integration(
    tmp_path: Path,
) -> None:
    configuration = creer_configuration(
        tmp_path / "donnees",
        intervalle_secondes=0.05,
        delai_stabilite_secondes=0.0,
    )
    stockage = ouvrir_stockage(configuration)
    try:
        class ServiceLent:
            appels = 0

            def integrer(self, chemin: Path) -> dict[str, object]:
                self.appels += 1
                time.sleep(0.5)
                return {
                    "fichier": chemin.name,
                    "statut": "integre",
                    "nb_bilans": 5,
                    "nb_releves": 372,
                }

        source = configuration.dossier_depot / "releves-2025-03.csv"
        source.write_bytes(
            (configuration.dossier_reference / source.name).read_bytes()
        )
        service = ServiceLent()
        boucle = BoucleSurveillance(configuration, service)

        # Premier passage : le fichier est vu et sa taille est mémorisée.
        assert boucle.scanner() == []

        async def scenario() -> float:
            arret = asyncio.Event()
            tache = asyncio.create_task(boucle.boucle(arret))
            debut = time.perf_counter()
            await asyncio.sleep(0.05)
            duree = time.perf_counter() - debut
            arret.set()
            await asyncio.wait_for(tache, 2)
            return duree

        duree = asyncio.run(scenario())

        assert service.appels == 1
        assert duree < 0.3
    finally:
        stockage.fermer()
