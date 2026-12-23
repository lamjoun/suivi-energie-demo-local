"""Application FastAPI locale : API, page web et boucle dans un seul processus."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from ..adaptateurs.boucle_surveillance import BoucleSurveillance
from ..adaptateurs.duckdb_local import StockageDuckDB
from ..adaptateurs.integration_locale import ServiceIntegration
from ..adaptateurs.questions import (
    ErreurQuestion,
    QuestionsService,
    lister_questions,
)
from ..adaptateurs.simulation import (
    SimulationEnCours,
    SimulateurChargement,
)
from ..config import Configuration
from ..mois import valider_mois
from ..web.page import rendre_page, signature_donnees


class DemandeSimulation(BaseModel):
    delai_minutes: float = Field(
        gt=0,
        le=1440,
        description=(
            "Temps d'attente en minutes entre deux mois chargés "
            "(par exemple 1 ou 2)."
        ),
    )


def creer_application(
    configuration: Configuration | None = None,
) -> FastAPI:
    config = configuration or Configuration.depuis_environnement()

    @asynccontextmanager
    async def cycle_de_vie(application: FastAPI) -> AsyncIterator[None]:
        config.preparer_dossiers()
        stockage = StockageDuckDB(config.chemin_base)
        try:
            stockage.charger_references(config.dossier_reference)
        except Exception:
            stockage.fermer()
            raise
        service = ServiceIntegration(config, stockage)
        boucle = BoucleSurveillance(config, service)
        questions = QuestionsService(stockage)
        simulateur = SimulateurChargement(config, stockage, boucle)
        application.state.stockage = stockage
        application.state.service = service
        application.state.boucle = boucle
        application.state.questions = questions
        application.state.simulateur = simulateur
        arret = asyncio.Event()
        tache: asyncio.Task[Any] | None = None
        if config.demarrer_surveillance:
            tache = asyncio.create_task(boucle.boucle(arret))
        try:
            yield
        finally:
            await simulateur.annuler()
            if tache is not None:
                arret.set()
                await tache
            stockage.fermer()

    application = FastAPI(
        title="Suivi énergie",
        version="0.1.0",
        description=(
            "Démo locale de suivi de la consommation électrique : "
            "dépôt CSV, bilans mensuels et onze questions types."
        ),
        lifespan=cycle_de_vie,
    )
    application.state.configuration = config

    @application.get("/sante", summary="Vérifier que le service répond")
    def sante(request: Request) -> dict[str, str]:
        try:
            request.app.state.stockage.verifier()
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="base DuckDB indisponible"
            ) from exc
        return {"statut": "ok"}

    @application.get(
        "/version-donnees",
        summary="Version légère de l'état affiché par la page",
    )
    def version_donnees(request: Request) -> JSONResponse:
        return JSONResponse(
            signature_donnees(
                request.app.state.configuration, request.app.state.stockage
            ),
            headers={"Cache-Control": "no-store"},
        )

    @application.get("/bilans", summary="Les bilans d'un mois")
    def bilans(
        request: Request,
        mois: str = Query(..., description="Mois au format AAAA-MM"),
    ) -> dict[str, Any]:
        try:
            mois_valide = valider_mois(mois)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "mois": mois_valide,
            "bilans": request.app.state.stockage.lire_bilans(mois_valide),
        }

    @application.get("/questions", summary="La liste des 11 questions types")
    def questions() -> dict[str, Any]:
        return {"questions": lister_questions()}

    @application.get(
        "/questions/{numero}",
        summary="Répondre à une question type",
    )
    def repondre_question(
        numero: int, request: Request
    ) -> dict[str, Any]:
        try:
            return request.app.state.questions.repondre(
                numero, dict(request.query_params)
            )
        except ErreurQuestion as exc:
            raise HTTPException(
                status_code=exc.status_code, detail=str(exc)
            ) from exc

    if config.mode_local:

        @application.post(
            "/integration",
            summary="Lancer immédiatement un passage de la boucle locale",
        )
        def lancer_integration(request: Request) -> dict[str, Any]:
            resultats = request.app.state.boucle.scanner()
            if resultats:
                message = f"{len(resultats)} fichier(s) examiné(s)"
            else:
                message = (
                    "aucun fichier prêt : dépôt vide ou taille encore instable"
                )
            return {"message": message, "resultats": resultats}

        @application.get(
            "/simulation",
            summary="État du chargement mensuel simulé",
        )
        def etat_simulation(request: Request) -> dict[str, Any]:
            return request.app.state.simulateur.etat()

        @application.post(
            "/simulation/demarrer",
            summary="Charger les mois de référence restants un par un",
        )
        async def demarrer_simulation(
            demande: DemandeSimulation, request: Request
        ) -> dict[str, Any]:
            try:
                return await request.app.state.simulateur.demarrer(
                    demande.delai_minutes
                )
            except SimulationEnCours as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        @application.post(
            "/simulation/mois-suivant",
            summary="Charger le mois suivant immédiatement",
        )
        async def charger_mois_suivant(request: Request) -> dict[str, Any]:
            return await request.app.state.simulateur.charger_mois_suivant()

        @application.post(
            "/reinitialiser",
            summary="Vider les données et les fichiers d'exécution locaux",
        )
        async def reinitialiser(request: Request) -> dict[str, Any]:
            etat = await request.app.state.simulateur.reinitialiser()
            return {"message": etat["message"], "etat": etat}

    @application.get(
        "/",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    def page(
        request: Request,
        mois: str | None = Query(
            default=None, description="Mois à afficher au format AAAA-MM"
        ),
    ) -> HTMLResponse:
        try:
            contenu = rendre_page(
                request.app.state.configuration,
                request.app.state.stockage,
                mois,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return HTMLResponse(content=contenu)

    return application


application = creer_application()
