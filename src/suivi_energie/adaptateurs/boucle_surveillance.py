"""Surveillance du dossier de dépôt, avec attente d'une taille stable."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..config import Configuration
from ..mois import mois_du_nom_de_fichier
from .integration_locale import ServiceIntegration

logger = logging.getLogger(__name__)


class BoucleSurveillance:
    """Détecte les dépôts prêts, sans jamais lire un fichier en cours de copie."""

    def __init__(
        self,
        configuration: Configuration,
        service: ServiceIntegration,
        horloge: Callable[[], float] = time.monotonic,
    ):
        self.configuration = configuration
        self.service = service
        self.intervalle_secondes = configuration.intervalle_secondes
        self.delai_stabilite_secondes = configuration.delai_stabilite_secondes
        self._horloge = horloge
        self._observations: dict[str, tuple[int, int, float]] = {}
        self._verrou = threading.Lock()
        self._dernier_passage: float | None = None
        self._prochain_passage: float | None = None
        self._surveillance_active = False

    def fichiers_candidats(self) -> list[Path]:
        depot = self.configuration.dossier_depot
        if not depot.exists():
            return []
        candidats = []
        for chemin in depot.iterdir():
            if (
                chemin.is_file()
                and mois_du_nom_de_fichier(chemin.name) is not None
            ):
                candidats.append(chemin)
        return sorted(candidats, key=lambda chemin: chemin.name)

    def scanner(self) -> list[dict[str, Any]]:
        """Retourne les résultats des fichiers devenus suffisamment stables."""
        # Le bouton de la page et la boucle de fond peuvent appeler scanner()
        # en même temps : un seul passage doit manipuler les fichiers et la base.
        with self._verrou:
            return self._scanner()

    def reinitialiser(self) -> None:
        """Vide données et fichiers d'exécution, sous le même verrou que scanner."""
        with self._verrou:
            self._observations.clear()
            self.service.reinitialiser()

    def _scanner(self) -> list[dict[str, Any]]:
        maintenant = self._horloge()
        self._dernier_passage = maintenant
        observations: dict[str, tuple[int, int, float]] = {}
        prets: list[Path] = []

        for chemin in self.fichiers_candidats():
            try:
                stat = chemin.stat()
            except OSError:
                continue
            if stat.st_size <= 0:
                continue
            precedent = self._observations.get(chemin.name)
            if (
                precedent is not None
                and precedent[0] == stat.st_size
                and precedent[1] == stat.st_mtime_ns
            ):
                if (
                    maintenant - precedent[2]
                    >= self.delai_stabilite_secondes
                ):
                    prets.append(chemin)
                else:
                    observations[chemin.name] = precedent
            else:
                observations[chemin.name] = (
                    stat.st_size,
                    stat.st_mtime_ns,
                    maintenant,
                )

        # Un fichier prêt ou disparu repart d'une observation neuve.
        self._observations = observations

        resultats: list[dict[str, Any]] = []
        for chemin in prets:
            if not chemin.exists():
                continue
            try:
                resultat = self.service.integrer(chemin)
            except Exception:
                logger.exception(
                    "Échec inattendu pendant l'intégration de %s", chemin.name
                )
                resultat = {
                    "fichier": chemin.name,
                    "statut": "erreur_interne",
                    "erreur": "erreur_interne",
                    "details": ["échec inattendu ; consulter les journaux"],
                    "nb_bilans": 0,
                    "nb_releves": 0,
                    "destination": None,
                }
            if resultat["statut"] == "integre":
                logger.info(
                    "Fichier intégré : %s (%s bilans, %s relevés)",
                    resultat["fichier"],
                    resultat["nb_bilans"],
                    resultat["nb_releves"],
                )
            elif resultat["statut"] == "rejete":
                logger.warning(
                    "Fichier rejeté : %s (%s)",
                    resultat["fichier"],
                    resultat["erreur"],
                )
            resultats.append(resultat)
        return resultats

    def etat(self) -> dict[str, Any]:
        """Décrit le rythme de la boucle pour l'interface de simulation."""
        maintenant = self._horloge()
        return {
            "surveillance_active": self._surveillance_active,
            "intervalle_secondes": self.intervalle_secondes,
            "delai_stabilite_secondes": self.delai_stabilite_secondes,
            "dernier_passage_secondes": (
                round(max(0.0, maintenant - self._dernier_passage), 1)
                if self._dernier_passage is not None
                else None
            ),
            "prochain_passage_secondes": (
                round(max(0.0, self._prochain_passage - maintenant), 1)
                if self._prochain_passage is not None
                else None
            ),
        }

    async def boucle(self, arret: asyncio.Event) -> None:
        self._surveillance_active = True
        try:
            while not arret.is_set():
                await asyncio.to_thread(self.scanner)
                self._prochain_passage = self._horloge() + self.intervalle_secondes
                try:
                    await asyncio.wait_for(
                        arret.wait(), timeout=self.intervalle_secondes
                    )
                except TimeoutError:
                    continue
        finally:
            self._surveillance_active = False
            self._prochain_passage = None
