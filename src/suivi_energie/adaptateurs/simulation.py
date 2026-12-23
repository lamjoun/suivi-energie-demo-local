"""Simulation du chargement mensuel : un mois à la fois, avec un délai réglable."""

from __future__ import annotations

import asyncio
import logging
import math
import shutil
import time
from pathlib import Path
from typing import Any

from ..config import Configuration
from ..mois import mois_du_nom_de_fichier
from .boucle_surveillance import BoucleSurveillance
from .duckdb_local import StockageDuckDB

logger = logging.getLogger(__name__)


class SimulationEnCours(Exception):
    """Une simulation est déjà en cours."""


class SimulateurChargement:
    """Dépose les mois de référence restants dans le dépôt, un par un.

    Le premier mois est déposé immédiatement. Une fois qu'il est intégré, le
    suivant attend le délai configuré en minutes. La boucle de surveillance
    reste seule responsable de l'intégration et du déplacement des fichiers.
    """

    def __init__(
        self,
        configuration: Configuration,
        stockage: StockageDuckDB,
        boucle: BoucleSurveillance,
    ):
        self.configuration = configuration
        self.stockage = stockage
        self.boucle = boucle
        self._tache: asyncio.Task[None] | None = None
        self._arret: asyncio.Event | None = None
        self._sauter_attente: asyncio.Event | None = None
        self._delai_minutes: float | None = None
        self._message = "Chargement non lancé."
        self._prochaine_charge_a: float | None = None

    def _fichiers_reference(self) -> list[tuple[str, Path]]:
        dossier = self.configuration.dossier_reference
        if not dossier.exists():
            return []
        resultat: list[tuple[str, Path]] = []
        for chemin in sorted(dossier.glob("releves-*.csv")):
            mois = mois_du_nom_de_fichier(chemin.name)
            if mois is not None:
                resultat.append((mois, chemin))
        return resultat

    def _mois_integres(self) -> set[str]:
        return set(self.stockage.lire_mois_disponibles())

    @property
    def en_cours(self) -> bool:
        return self._tache is not None and not self._tache.done()

    def etat(self) -> dict[str, Any]:
        fichiers = self._fichiers_reference()
        mois_reference = [mois for mois, _ in fichiers]
        integres = self._mois_integres()
        restants = [mois for mois in mois_reference if mois not in integres]
        en_attente = [
            mois
            for mois, source in fichiers
            if (self.configuration.dossier_depot / source.name).is_file()
        ]
        secondes: float | None = None
        if self.en_cours and self._prochaine_charge_a is not None:
            secondes = round(
                max(0.0, self._prochaine_charge_a - time.monotonic()), 1
            )
        if not mois_reference:
            message = "Aucun fichier de référence releves-AAAA-MM.csv trouvé."
        else:
            message = self._message
        return {
            "en_cours": self.en_cours,
            "delai_minutes": self._delai_minutes,
            "mois_reference": mois_reference,
            "mois_integres": [
                mois for mois in mois_reference if mois in integres
            ],
            "mois_restants": restants,
            "mois_en_attente": en_attente,
            "prochain_mois": restants[0] if restants else None,
            "secondes_avant_prochain": secondes,
            "message": message,
            "boucle": self.boucle.etat(),
        }

    async def demarrer(self, delai_minutes: float) -> dict[str, Any]:
        if not math.isfinite(delai_minutes) or not 0 < delai_minutes <= 1440:
            raise ValueError(
                "le délai de rotation doit être strictement positif et au plus 1440 minutes"
            )
        if self.en_cours:
            raise SimulationEnCours("un chargement est déjà en cours")
        self._tache = None
        self._delai_minutes = float(delai_minutes)
        etat = self.etat()
        if not etat["mois_restants"]:
            self._message = (
                "Tous les mois de référence sont déjà intégrés. "
                "Utilisez Réinitialiser pour recommencer."
            )
            return self.etat()
        self._arret = asyncio.Event()
        self._sauter_attente = asyncio.Event()
        self._message = (
            f"Chargement lancé : premier mois {etat['mois_restants'][0]}."
        )
        self._tache = asyncio.create_task(self._derouler(self._arret))
        await asyncio.sleep(0)
        return self.etat()

    async def annuler(self) -> None:
        tache = self._tache
        if self._arret is not None:
            self._arret.set()
        if self._sauter_attente is not None:
            self._sauter_attente.set()
        if tache is not None and not tache.done():
            tache.cancel()
            try:
                await tache
            except asyncio.CancelledError:
                pass
        self._tache = None
        self._sauter_attente = None
        self._prochaine_charge_a = None

    async def reinitialiser(self) -> dict[str, Any]:
        await self.annuler()
        await asyncio.to_thread(self.boucle.reinitialiser)
        self._delai_minutes = None
        self._arret = None
        self._sauter_attente = None
        self._message = (
            "Système réinitialisé : aucun bilan, aucun relevé, "
            "les 12 mois de référence restent à charger."
        )
        return self.etat()

    async def _accelerer_integration(self) -> None:
        """Demande un passage de boucle, puis un second après la stabilité."""
        resultats = await asyncio.to_thread(self.boucle.scanner)
        if resultats:
            return
        en_attente = [
            mois
            for mois, source in self._fichiers_reference()
            if (self.configuration.dossier_depot / source.name).is_file()
        ]
        if en_attente:
            await asyncio.sleep(
                max(0.0, self.configuration.delai_stabilite_secondes) + 0.15
            )
            await asyncio.to_thread(self.boucle.scanner)

    async def charger_mois_suivant(self) -> dict[str, Any]:
        """Dépose le mois suivant maintenant, ou raccourcit l'attente en cours."""
        if self.en_cours:
            if self._sauter_attente is not None:
                self._sauter_attente.set()
            await self._accelerer_integration()
            await asyncio.sleep(0.05)
            return self.etat()

        restants = [
            (mois, source)
            for mois, source in self._fichiers_reference()
            if mois not in self._mois_integres()
        ]
        if not restants:
            self._message = "Tous les mois de référence sont déjà intégrés."
            return self.etat()

        mois, source = restants[0]
        cible = self.configuration.dossier_depot / source.name
        if cible.exists():
            self._message = f"{mois} est déjà en attente d'intégration."
        else:
            shutil.copy2(source, cible)
            self._message = (
                f"{mois} déposé immédiatement. La boucle automatique le "
                f"prendra au prochain passage (toutes les "
                f"{self.configuration.intervalle_secondes:g} s)."
            )
        await self._accelerer_integration()
        restants_apres = [
            mois_suivant
            for mois_suivant, _ in self._fichiers_reference()
            if mois_suivant not in self._mois_integres()
        ]
        if mois in self._mois_integres():
            if restants_apres:
                self._message = (
                    f"{mois} intégré. Mois suivant prêt à être chargé : "
                    f"{restants_apres[0]}."
                )
            else:
                self._message = (
                    "Terminé : tous les mois de référence sont intégrés."
                )
        elif cible.exists():
            self._message = (
                f"{mois} est en attente d'intégration ; la boucle automatique "
                f"passe toutes les {self.configuration.intervalle_secondes:g} s."
            )
        return self.etat()

    async def _derouler(self, arret: asyncio.Event) -> None:
        try:
            while not arret.is_set():
                restants = [
                    (mois, source)
                    for mois, source in self._fichiers_reference()
                    if mois not in self._mois_integres()
                ]
                if not restants:
                    self._message = (
                        "Terminé : tous les mois de référence sont intégrés."
                    )
                    return
                mois, source = restants[0]
                cible = self.configuration.dossier_depot / source.name
                self._prochaine_charge_a = None
                if not cible.exists():
                    self._message = f"Dépôt de {source.name}."
                    shutil.copy2(source, cible)
                self._message = (
                    f"En attente de l'intégration de {mois} "
                    f"(boucle automatique : toutes les "
                    f"{self.configuration.intervalle_secondes:g} s, "
                    f"stabilité {self.configuration.delai_stabilite_secondes:g} s)."
                )

                while not arret.is_set():
                    if mois in self._mois_integres():
                        break
                    if (
                        not cible.exists()
                        and (
                            self.configuration.dossier_rejets / source.name
                        ).exists()
                    ):
                        raise RuntimeError(
                            f"le fichier {source.name} a été rejeté"
                        )
                    await asyncio.sleep(0.25)
                if arret.is_set():
                    return

                restants_apres = [
                    mois_suivant
                    for mois_suivant, _ in self._fichiers_reference()
                    if mois_suivant not in self._mois_integres()
                ]
                if not restants_apres:
                    self._message = (
                        "Terminé : tous les mois de référence sont intégrés."
                    )
                    return

                self._prochaine_charge_a = (
                    time.monotonic() + self._delai_minutes * 60
                )
                self._message = (
                    f"{mois} intégré. Prochain mois : {restants_apres[0]} "
                    f"dans {self._delai_minutes:g} minute(s)."
                )
                try:
                    await asyncio.wait_for(
                        self._sauter_attente.wait(),
                        timeout=self._delai_minutes * 60,
                    )
                except TimeoutError:
                    pass
                else:
                    if arret.is_set():
                        return
                    self._sauter_attente.clear()
                    self._message = (
                        f"Délai raccourci : chargement immédiat de "
                        f"{restants_apres[0]}."
                    )
                self._prochaine_charge_a = None
        except asyncio.CancelledError:
            self._message = "Chargement interrompu."
            raise
        except Exception as exc:
            logger.exception("Échec du chargement simulé")
            self._message = f"Erreur pendant le chargement : {exc}"
        finally:
            self._prochaine_charge_a = None
