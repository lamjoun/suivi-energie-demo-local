from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CHEMIN_COLLECTION = (
    Path(__file__).resolve().parents[1]
    / "postman"
    / "suivi-energie-demo.postman_collection.json"
)


def _charger() -> dict[str, Any]:
    return json.loads(CHEMIN_COLLECTION.read_text(encoding="utf-8"))


def _requetes(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    resultat: list[dict[str, Any]] = []
    for item in items:
        if "request" in item:
            resultat.append(item)
        else:
            resultat.extend(_requetes(item.get("item", [])))
    return resultat


def test_la_collection_postman_est_valide_et_sans_cle() -> None:
    collection = _charger()

    assert collection["info"]["schema"].endswith("/v2.1.0/collection.json")
    assert collection["auth"] == {"type": "noauth"}
    assert [variable["key"] for variable in collection["variable"]] == [
        "base_url"
    ]
    requetes = _requetes(collection["item"])
    assert len(requetes) == 20
    for item in requetes:
        requete = item["request"]
        assert requete["url"]["raw"].startswith("{{base_url}}")
        assert all(
            en_tete["key"].lower()
            not in {"authorization", "x-api-key", "apikey", "cookie"}
            for en_tete in requete["header"]
        )
        assert "auth" not in requete


def test_la_collection_couvre_les_onze_questions_et_les_appels_principaux() -> None:
    requetes = _requetes(_charger()["item"])
    chemins = {
        item["request"]["url"]["path"][-1]: item["request"]
        for item in requetes
        if "path" in item["request"]["url"]
    }

    for numero in range(1, 12):
        requete = next(
            item["request"]
            for item in requetes
            if item["request"]["url"].get("path") == ["questions", str(numero)]
        )
        assert requete["method"] == "GET"
        assert requete["url"]["query"]

    assert chemins["sante"]["method"] == "GET"
    assert chemins["bilans"]["method"] == "GET"
    assert chemins["questions"]["method"] == "GET"
    assert chemins["integration"]["method"] == "POST"
    assert chemins["simulation"]["method"] == "GET"
    lancement = next(
        item["request"]
        for item in requetes
        if item["request"]["url"].get("path") == ["simulation", "demarrer"]
    )
    assert lancement["method"] == "POST"
    assert "delai_minutes" in lancement["body"]["raw"]
    suivant = next(
        item["request"]
        for item in requetes
        if item["request"]["url"].get("path")
        == ["simulation", "mois-suivant"]
    )
    assert suivant["method"] == "POST"
    assert chemins["reinitialiser"]["method"] == "POST"
    assert any(
        item["request"]["url"]["raw"] == "{{base_url}}/" for item in requetes
    )
