"""Stockage local DuckDB : schéma, référentiels, bilans et relevés."""

from __future__ import annotations

import csv
import threading
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import duckdb

from ..mois import bornes_mois, valider_mois

COLONNES_SITES_REFERENCE = (
    "site_id",
    "nom",
    "ville",
    "surface_m2",
    "objectif_mensuel_kwh",
)
COLONNES_COMPTEURS_REFERENCE = (
    "compteur_id",
    "site_id",
    "usage",
    "date_pose",
)

_CREATIONS_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS sites (
        site_id VARCHAR PRIMARY KEY,
        nom VARCHAR,
        ville VARCHAR NOT NULL,
        surface_m2 INTEGER NOT NULL,
        objectif_mensuel_kwh INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS compteurs (
        compteur_id VARCHAR PRIMARY KEY,
        site_id VARCHAR NOT NULL,
        usage VARCHAR NOT NULL,
        date_pose DATE NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS releves (
        compteur_id VARCHAR NOT NULL,
        date DATE NOT NULL,
        kwh DOUBLE NOT NULL,
        kwh_heures_creuses DOUBLE NOT NULL,
        PRIMARY KEY (compteur_id, date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bilans_mensuels (
        site_id VARCHAR NOT NULL,
        mois VARCHAR NOT NULL,
        conso_totale_kwh DOUBLE NOT NULL,
        compteur_max_conso VARCHAR NOT NULL,
        compteur_max_heures_creuses VARCHAR NOT NULL,
        libelle VARCHAR NOT NULL,
        date_ingestion TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (site_id, mois)
    )
    """,
)


def _lire_csv_reference(
    chemin: Path, colonnes: Sequence[str]
) -> list[dict[str, str]]:
    if not chemin.exists():
        raise FileNotFoundError(f"fichier de référence introuvable : {chemin}")
    with chemin.open(encoding="utf-8-sig", newline="") as flux:
        lecteur = csv.DictReader(flux)
        if lecteur.fieldnames is None:
            raise ValueError(f"en-tête absent dans {chemin}")
        manquantes = [c for c in colonnes if c not in lecteur.fieldnames]
        if manquantes:
            raise ValueError(
                f"colonnes manquantes dans {chemin.name} : {', '.join(manquantes)}"
            )
        lignes = list(lecteur)
    for indice, ligne in enumerate(lignes, start=2):
        if any(ligne.get(colonne) is None for colonne in colonnes):
            raise ValueError(f"{chemin.name}, ligne {indice} : ligne incomplète")
    return lignes


def _formater_horodatage(valeur: Any) -> str:
    if isinstance(valeur, (int, float)):
        instant = datetime.fromtimestamp(float(valeur), tz=timezone.utc)
        return instant.isoformat(timespec="seconds").replace("+00:00", "Z")
    if isinstance(valeur, str):
        return valeur
    if isinstance(valeur, datetime):
        if valeur.tzinfo is None:
            valeur = valeur.replace(tzinfo=timezone.utc)
        else:
            valeur = valeur.astimezone(timezone.utc)
        return valeur.isoformat(timespec="seconds").replace("+00:00", "Z")
    return str(valeur)


def _colonne(valeurs: Iterable[Any]) -> str:
    """Sérialise une colonne pour un INSERT ensembliste dans DuckDB."""
    return "|".join(str(valeur) for valeur in valeurs)


class StockageDuckDB:
    """Une seule connexion DuckDB par processus, partagée par la boucle et l'API."""

    def __init__(self, chemin: Path | str):
        self.chemin = Path(chemin)
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        self._verrou = threading.RLock()
        self.connexion = duckdb.connect(str(self.chemin))
        self._creer_schema()

    def _creer_schema(self) -> None:
        for instruction in _CREATIONS_TABLES:
            self.connexion.execute(instruction)

    def fermer(self) -> None:
        with self._verrou:
            self.connexion.close()

    def verifier(self) -> None:
        """Vérifie que la base répond, en respectant le verrou de connexion."""
        with self._verrou:
            self.connexion.execute("SELECT 1").fetchone()

    def lire_lignes(
        self, sql: str, parametres: Sequence[Any] | None = None
    ) -> list[tuple[Any, ...]]:
        """Exécute une lecture avec la même connexion que les écritures."""
        with self._verrou:
            return self.connexion.execute(
                sql, list(parametres or [])
            ).fetchall()

    def charger_references(self, dossier_reference: Path) -> None:
        """Recharge les sites et compteurs depuis les CSV de référence."""
        lignes_sites = _lire_csv_reference(
            dossier_reference / "sites.csv", COLONNES_SITES_REFERENCE
        )
        lignes_compteurs = _lire_csv_reference(
            dossier_reference / "compteurs.csv", COLONNES_COMPTEURS_REFERENCE
        )

        sites = [
            (
                ligne["site_id"].strip(),
                ligne["nom"].strip(),
                ligne["ville"].strip(),
                int(ligne["surface_m2"]),
                int(ligne["objectif_mensuel_kwh"]),
            )
            for ligne in lignes_sites
        ]
        compteurs = [
            (
                ligne["compteur_id"].strip(),
                ligne["site_id"].strip(),
                ligne["usage"].strip(),
                date.fromisoformat(ligne["date_pose"].strip()),
            )
            for ligne in lignes_compteurs
        ]
        if any("|" in compteur[0] for compteur in compteurs):
            raise ValueError(
                "compteur_id ne peut pas contenir le séparateur « | »"
            )

        with self._verrou:
            self.connexion.execute("BEGIN TRANSACTION")
            try:
                self.connexion.execute("DELETE FROM compteurs")
                self.connexion.execute("DELETE FROM sites")
                if sites:
                    self.connexion.executemany(
                        "INSERT INTO sites VALUES (?, ?, ?, ?, ?)", sites
                    )
                if compteurs:
                    self.connexion.executemany(
                        "INSERT INTO compteurs VALUES (?, ?, ?, ?)", compteurs
                    )
                self.connexion.execute("COMMIT")
            except Exception:
                self.connexion.execute("ROLLBACK")
                raise

    def lire_sites(self) -> list[dict[str, Any]]:
        lignes = self.lire_lignes(
            """
            SELECT site_id, nom, ville, surface_m2, objectif_mensuel_kwh
            FROM sites ORDER BY site_id
            """
        )
        return [
            {
                "site_id": site_id,
                "nom": nom,
                "ville": ville,
                "surface_m2": surface_m2,
                "objectif_mensuel_kwh": objectif,
            }
            for site_id, nom, ville, surface_m2, objectif in lignes
        ]

    def lire_compteurs(self) -> list[dict[str, Any]]:
        lignes = self.lire_lignes(
            """
            SELECT compteur_id, site_id, usage, date_pose
            FROM compteurs ORDER BY compteur_id
            """
        )
        return [
            {
                "compteur_id": compteur_id,
                "site_id": site_id,
                "usage": usage,
                "date_pose": date_pose,
            }
            for compteur_id, site_id, usage, date_pose in lignes
        ]

    def remplacer_mois(
        self,
        mois: str,
        lignes_releves: Sequence[Mapping[str, Any]],
        lignes_bilans: Sequence[Mapping[str, Any]],
        correspondance_site: Mapping[str, str],
    ) -> None:
        """Remplace en une transaction les relevés et bilans d'un seul mois."""
        mois_valide = valider_mois(mois)
        debut, fin = bornes_mois(mois_valide)

        with self._verrou:
            self.connexion.execute("BEGIN TRANSACTION")
            try:
                self.connexion.execute(
                    "DELETE FROM bilans_mensuels WHERE mois = ?", [mois_valide]
                )
                self.connexion.execute(
                    "DELETE FROM releves WHERE date >= ? AND date < ?",
                    [debut, fin],
                )
                if lignes_releves:
                    self.connexion.execute(
                        """
                        INSERT INTO releves
                            (compteur_id, date, kwh, kwh_heures_creuses)
                        SELECT unnest(string_split(?, '|')),
                               unnest(string_split(?, '|'))::DATE,
                               unnest(string_split(?, '|'))::DOUBLE,
                               unnest(string_split(?, '|'))::DOUBLE
                        """,
                        [
                            _colonne(
                                ligne["compteur_id"] for ligne in lignes_releves
                            ),
                            _colonne(ligne["date"] for ligne in lignes_releves),
                            _colonne(
                                float(ligne["kwh"]) for ligne in lignes_releves
                            ),
                            _colonne(
                                float(ligne["kwh_heures_creuses"])
                                for ligne in lignes_releves
                            ),
                        ],
                    )
                for ligne in lignes_bilans:
                    site_id = correspondance_site[ligne["site"]]
                    date_ingestion = ligne["dateIngestion"]
                    if isinstance(date_ingestion, str):
                        date_ingestion = datetime.fromisoformat(date_ingestion)
                    self.connexion.execute(
                        """
                        INSERT INTO bilans_mensuels
                            (site_id, mois, conso_totale_kwh, compteur_max_conso,
                             compteur_max_heures_creuses, libelle, date_ingestion)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            site_id,
                            mois_valide,
                            float(ligne["consoTotaleKwh"]),
                            ligne["compteurMaxConso"]["compteur"],
                            ligne["compteurMaxHeuresCreuses"]["compteur"],
                            ligne["libelle"],
                            date_ingestion,
                        ],
                    )
                self.connexion.execute("COMMIT")
            except Exception:
                self.connexion.execute("ROLLBACK")
                raise

    def lire_bilans(self, mois: str) -> list[dict[str, Any]]:
        mois_valide = valider_mois(mois)
        lignes = self.lire_lignes(
            """
            SELECT b.site_id, s.ville, b.libelle, s.surface_m2,
                   s.objectif_mensuel_kwh, b.conso_totale_kwh,
                   b.compteur_max_conso, b.compteur_max_heures_creuses,
                   epoch(b.date_ingestion)
            FROM bilans_mensuels b
            JOIN sites s ON s.site_id = b.site_id
            WHERE b.mois = ?
            ORDER BY b.site_id
            """,
            [mois_valide],
        )
        bilans: list[dict[str, Any]] = []
        for (
            site_id,
            ville,
            libelle,
            surface_m2,
            objectif,
            conso,
            compteur_max_conso,
            compteur_max_heures_creuses,
            date_ingestion,
        ) in lignes:
            conso_brute = float(conso)
            objectif_entier = int(objectif)
            bilans.append(
                {
                    "site_id": site_id,
                    "ville": ville,
                    "libelle": libelle,
                    "surface_m2": int(surface_m2),
                    "objectif_mensuel_kwh": objectif_entier,
                    "conso_totale_kwh": round(conso_brute, 2),
                    "depassement_kwh": round(
                        conso_brute - objectif_entier, 2
                    ),
                    "objectif_depasse": conso_brute > objectif_entier,
                    "compteur_max_conso": compteur_max_conso,
                    "compteur_max_heures_creuses": compteur_max_heures_creuses,
                    "date_ingestion": _formater_horodatage(date_ingestion),
                }
            )
        return bilans

    def lire_mois_disponibles(self) -> list[str]:
        lignes = self.lire_lignes(
            "SELECT DISTINCT mois FROM bilans_mensuels ORDER BY mois"
        )
        return [ligne[0] for ligne in lignes]

    def vider_donnees(self) -> None:
        """Supprime relevés et bilans, sans toucher aux référentiels."""
        with self._verrou:
            self.connexion.execute("BEGIN TRANSACTION")
            try:
                self.connexion.execute("DELETE FROM bilans_mensuels")
                self.connexion.execute("DELETE FROM releves")
                self.connexion.execute("COMMIT")
            except Exception:
                self.connexion.execute("ROLLBACK")
                raise
