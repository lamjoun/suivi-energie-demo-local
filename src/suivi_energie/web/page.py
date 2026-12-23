"""Rendu de la page de suivi : état, dépôts, erreurs et bilans."""

from __future__ import annotations

import hashlib
import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..adaptateurs.duckdb_local import StockageDuckDB
from ..config import Configuration
from ..mois import mois_du_nom_de_fichier, valider_mois


def _e(valeur: Any) -> str:
    return html.escape(str(valeur), quote=True)


def _nombre(valeur: Any, decimales: int = 2) -> str:
    if valeur is None:
        return "—"
    texte = f"{float(valeur):,.{decimales}f}"
    return texte.replace(",", " ").replace(".", ",")


def _date_lisible(valeur: str | None) -> str:
    if not valeur:
        return "—"
    try:
        instant = datetime.fromisoformat(valeur.replace("Z", "+00:00"))
    except ValueError:
        return valeur
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")


def _lire_document_erreurs(chemin: Path) -> tuple[str, list[str]]:
    try:
        document = json.loads(chemin.read_text(encoding="utf-8"))
        code = str(document.get("erreur", "erreur_inconnue"))
        details = [str(detail) for detail in document.get("details", [])]
        return code, details
    except (OSError, ValueError, TypeError, AttributeError):
        return "erreurs_illisibles", [
            "Le document d'erreurs n'a pas pu être relu."
        ]


def lister_fichiers_recents(
    configuration: Configuration, limite: int = 10
) -> list[dict[str, Any]]:
    """Liste les archives des dossiers traites/ et rejets/."""
    elements: list[dict[str, Any]] = []
    for dossier, statut in (
        (configuration.dossier_traites, "integre"),
        (configuration.dossier_rejets, "rejete"),
    ):
        if not dossier.exists():
            continue
        for chemin in dossier.glob("*.csv"):
            try:
                stat = chemin.stat()
            except OSError:
                continue
            erreur = None
            details: list[str] = []
            if statut == "rejete":
                erreur, details = _lire_document_erreurs(
                    dossier / f"{chemin.stem}.erreurs.json"
                )
            elements.append(
                {
                    "nom": chemin.name,
                    "statut": statut,
                    "date": datetime.fromtimestamp(
                        stat.st_mtime, tz=timezone.utc
                    ).strftime("%d/%m/%Y %H:%M UTC"),
                    "erreur": erreur,
                    "details": details,
                    "_tri": stat.st_mtime_ns,
                }
            )
    elements.sort(key=lambda element: element["_tri"], reverse=True)
    for element in elements:
        element.pop("_tri", None)
    return elements[:limite]


def signature_donnees(
    configuration: Configuration, stockage: StockageDuckDB
) -> dict[str, Any]:
    """Résume l'état affiché pour détecter un changement sans relire la page."""
    nb_bilans, derniere = stockage.lire_lignes(
        "SELECT COUNT(*), MAX(epoch(date_ingestion)) FROM bilans_mensuels"
    )[0]
    derniere_ingestion = (
        datetime.fromtimestamp(float(derniere), tz=timezone.utc).isoformat()
        if derniere is not None
        else None
    )
    fichiers: list[tuple[str, str, int, int]] = []
    for nom_dossier, dossier in (
        ("depot", configuration.dossier_depot),
        ("traites", configuration.dossier_traites),
        ("rejets", configuration.dossier_rejets),
    ):
        try:
            with os.scandir(dossier) as entrees:
                for entree in entrees:
                    if not entree.is_file():
                        continue
                    try:
                        stat = entree.stat()
                    except OSError:
                        continue
                    fichiers.append(
                        (
                            nom_dossier,
                            entree.name,
                            stat.st_size,
                            stat.st_mtime_ns,
                        )
                    )
        except OSError:
            continue
    fichiers.sort()
    version = hashlib.sha256(
        json.dumps(
            {
                "bilans": int(nb_bilans),
                "derniere_ingestion": derniere_ingestion,
                "fichiers": fichiers,
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return {
        "version": version,
        "bilans": int(nb_bilans),
        "derniere_ingestion": derniere_ingestion,
    }


def _html_fichiers(
    fichiers: list[dict[str, Any]], statut: str, vide: str
) -> str:
    selection = [f for f in fichiers if f["statut"] == statut]
    if not selection:
        return f'<p class="vide-petit">{_e(vide)}</p>'
    morceaux = []
    for fichier in selection:
        details = ""
        if statut == "rejete":
            code = _e(fichier.get("erreur") or "erreur_inconnue")
            lignes = "".join(
                f"<li>{_e(detail)}</li>" for detail in fichier["details"]
            )
            details = (
                f'<div class="erreur-detail"><span class="code">{code}</span>'
                f"<ul>{lignes}</ul></div>"
            )
        morceaux.append(
            '<li class="fichier">'
            f'<div><strong>{_e(fichier["nom"])}</strong>'
            f'<time>{_e(fichier["date"])}</time></div>'
            f"{details}</li>"
        )
    return '<ul class="liste-fichiers">' + "".join(morceaux) + "</ul>"


def _ligne_bilan(bilan: dict[str, Any]) -> str:
    objectif = float(bilan["objectif_mensuel_kwh"])
    part = (
        100.0 * float(bilan["conso_totale_kwh"]) / objectif
        if objectif > 0
        else 0.0
    )
    largeur = min(100.0, max(0.0, part))
    if bilan["objectif_depasse"]:
        statut = '<span class="pastille pastille-alerte">Objectif dépassé</span>'
        classe_barre = "barre barre-alerte"
    elif abs(float(bilan["conso_totale_kwh"]) - objectif) < 0.005:
        statut = '<span class="pastille pastille-neutre">À l’objectif</span>'
        classe_barre = "barre"
    else:
        statut = '<span class="pastille pastille-ok">Sous l’objectif</span>'
        classe_barre = "barre barre-ok"
    ecart = float(bilan["depassement_kwh"])
    signe = "+" if ecart > 0 else ""
    classe_ecart = "ecart ecart-haut" if ecart > 0 else "ecart"
    return f"""
      <tr>
        <td>
          <strong>{_e(bilan["libelle"])}</strong>
          <span class="secondaire">{_e(bilan["ville"])} · {_e(bilan["site_id"])}</span>
        </td>
        <td>
          <strong>{_nombre(bilan["conso_totale_kwh"])}</strong> kWh
          <div class="{classe_barre}" title="{part:.0f} % de l’objectif">
            <span style="width: {largeur:.1f}%"></span>
          </div>
          {statut}
        </td>
        <td>{_nombre(bilan["objectif_mensuel_kwh"], 0)} kWh</td>
        <td><span class="{classe_ecart}">{signe}{_nombre(ecart)} kWh</span></td>
        <td><code>{_e(bilan["compteur_max_conso"])}</code></td>
        <td><code>{_e(bilan["compteur_max_heures_creuses"])}</code></td>
        <td class="date">{_e(_date_lisible(bilan["date_ingestion"]))}</td>
      </tr>
    """


_CSS = """
:root {
  --encre: #112b3c;
  --secondaire: #526779;
  --bord: #dbe5ea;
  --fond: #f3f7f7;
  --carte: #ffffff;
  --vert: #087e6a;
  --vert-clair: #e4f4ef;
  --orange: #be5a08;
  --orange-clair: #fff0df;
  --rouge: #b42318;
  --rouge-clair: #fdeceb;
  --ombre: 0 8px 28px rgba(17, 43, 60, 0.07);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  color: var(--encre);
  background: var(--fond);
  font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
  line-height: 1.5;
}
code {
  font-family: Consolas, "Courier New", monospace;
  font-size: 0.9em;
  background: #edf3f4;
  border-radius: 5px;
  padding: 2px 6px;
}
a { color: var(--vert); text-underline-offset: 3px; }
h1, h2, h3, p { margin-top: 0; }
.bandeau {
  color: #fff;
  background:
    radial-gradient(circle at 86% 0%, rgba(76, 201, 180, 0.36), transparent 34%),
    linear-gradient(120deg, #102d40, #0a544e);
}
.enveloppe { width: min(1180px, calc(100% - 36px)); margin: 0 auto; }
.entete {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 38px 0 42px;
}
.surtitre {
  margin-bottom: 6px;
  color: #a9e2d7;
  font-size: 0.77rem;
  font-weight: 700;
  letter-spacing: 0.15em;
  text-transform: uppercase;
}
.entete h1 { margin-bottom: 4px; font-size: clamp(2rem, 4vw, 3rem); line-height: 1.1; }
.entete p { margin-bottom: 0; color: #d3e8e7; }
.statut {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
  padding: 8px 14px;
  border: 1px solid rgba(255, 255, 255, 0.22);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.1);
  font-size: 0.88rem;
}
.entete-outils { display: flex; flex-direction: column; align-items: flex-end; gap: 10px; }
.actualisation { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; color: #d3e8e7; font-size: 0.8rem; }
.bouton-recharger { padding: 6px 11px; color: #fff; background: rgba(255, 255, 255, 0.12); border: 1px solid rgba(255, 255, 255, 0.32); border-radius: 8px; font: inherit; font-size: 0.8rem; font-weight: 700; cursor: pointer; }
.bouton-recharger:hover { background: rgba(255, 255, 255, 0.22); }
.bouton-recharger:focus-visible { outline: 2px solid #a9e2d7; outline-offset: 3px; }
.point { width: 9px; height: 9px; border-radius: 50%; background: #64e8b8; box-shadow: 0 0 0 4px rgba(100, 232, 184, 0.15); }
main { padding: 28px 0 46px; }
.grille-resume { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 22px; }
.resume { padding: 20px 22px; background: var(--carte); border: 1px solid var(--bord); border-radius: 14px; box-shadow: var(--ombre); }
.resume .valeur { display: block; margin: 2px 0; color: var(--encre); font-size: 1.75rem; font-weight: 750; letter-spacing: -0.04em; }
.resume .etiquette { color: var(--secondaire); font-size: 0.82rem; }
.carte { margin-bottom: 22px; padding: 24px; background: var(--carte); border: 1px solid var(--bord); border-radius: 16px; box-shadow: var(--ombre); }
.entete-section { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 18px; }
.entete-section h2 { margin-bottom: 4px; font-size: 1.24rem; letter-spacing: -0.02em; }
.secondaire, .aide { color: var(--secondaire); font-size: 0.87rem; }
.mois { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.mois a { padding: 6px 12px; color: var(--encre); background: #f4f8f8; border: 1px solid var(--bord); border-radius: 999px; font-size: 0.82rem; font-weight: 650; text-decoration: none; }
.mois a.actif { color: #fff; background: var(--vert); border-color: var(--vert); }
.tableau { overflow-x: auto; }
table { width: 100%; min-width: 990px; border-collapse: collapse; font-size: 0.9rem; }
th { padding: 10px 12px; color: var(--secondaire); font-size: 0.7rem; letter-spacing: 0.08em; text-align: left; text-transform: uppercase; border-bottom: 1px solid var(--bord); white-space: nowrap; }
td { padding: 15px 12px; vertical-align: top; border-bottom: 1px solid #edf2f3; }
tbody tr:last-child td { border-bottom: 0; }
td strong { display: block; }
.secondaire { display: block; margin-top: 2px; }
.date { color: var(--secondaire); font-size: 0.8rem; white-space: nowrap; }
.barre { height: 5px; margin: 7px 0 6px; overflow: hidden; background: #e9eff0; border-radius: 99px; }
.barre span { display: block; height: 100%; background: #a66a27; border-radius: inherit; }
.barre-ok span { background: var(--vert); }
.barre-alerte span { background: var(--rouge); }
.pastille { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.7rem; font-weight: 700; }
.pastille-ok { color: #06604f; background: var(--vert-clair); }
.pastille-alerte { color: #98231a; background: var(--rouge-clair); }
.pastille-neutre { color: #82510d; background: var(--orange-clair); }
.ecart { color: var(--vert); white-space: nowrap; font-weight: 650; }
.ecart-haut { color: var(--rouge); }
.deux-colonnes { display: grid; grid-template-columns: 1fr 1fr; gap: 26px; }
.colonne-fichiers h3 { margin-bottom: 12px; font-size: 0.98rem; }
.liste-fichiers { display: grid; gap: 10px; margin: 0; padding: 0; list-style: none; }
.fichier { padding: 12px 14px; background: #f7fafa; border: 1px solid #e6eef0; border-radius: 10px; }
.fichier strong { display: block; font-family: Consolas, "Courier New", monospace; font-size: 0.83rem; overflow-wrap: anywhere; }
.fichier time { color: var(--secondaire); font-size: 0.75rem; }
.erreur-detail { margin-top: 8px; color: #7d241c; font-size: 0.8rem; }
.code { display: inline-block; padding: 2px 7px; background: var(--rouge-clair); border-radius: 5px; font-family: Consolas, monospace; font-weight: 700; }
.erreur-detail ul { margin: 7px 0 0; padding-left: 19px; }
.vide, .vide-petit { color: var(--secondaire); }
.vide { padding: 30px 20px; text-align: center; background: #f7fafa; border: 1px dashed #c8d9dc; border-radius: 12px; }
.vide-petit { margin-bottom: 0; font-size: 0.86rem; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 13px; }
.bouton { padding: 10px 17px;	color: #fff; background: var(--vert); border: 0; border-radius: 9px; font: inherit; font-size: 0.88rem; font-weight: 700; cursor: pointer; box-shadow: 0 5px 12px rgba(8, 126, 106, 0.16); }
.bouton:hover { background: #076b5c; }
.bouton:disabled { cursor: wait; opacity: 0.62; }
.retour { min-height: 21px; margin: 0; color: var(--secondaire); font-size: 0.85rem; }
.avertissement { color: #8a5209; }
.simulation { margin-top: 18px; padding-top: 18px; border-top: 1px solid var(--bord); }
.simulation h3 { margin-bottom: 6px; font-size: 1rem; }
.simulation-actions { margin-top: 14px; }
.champ { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 8px; color: var(--encre); font-size: 0.85rem; font-weight: 650; }
.champ input { width: 78px; padding: 8px 10px; color: var(--encre); background: #fff; border: 1px solid var(--bord); border-radius: 8px; font: inherit; }
.champ input:disabled { color: var(--secondaire); background: #edf3f4; }
.bouton-secondaire { color: #7d241c; background: #fff; border: 1px solid #e4b8b3; box-shadow: none; }
.bouton-secondaire:hover { background: var(--rouge-clair); }
.etat-simulation { margin-top: 12px; margin-bottom: 0; }
.pied { padding-top: 18px; color: var(--secondaire); border-top: 1px solid var(--bord); font-size: 0.8rem; }
.pied a { margin-right: 14px; }
@media (max-width: 850px) {
  .grille-resume { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .deux-colonnes { grid-template-columns: 1fr; }
  .entete { align-items: flex-start; flex-direction: column; padding: 28px 0; }
  .entete-outils { align-items: flex-start; }
  .carte { padding: 18px; }
}
@media (max-width: 480px) {
  .grille-resume { grid-template-columns: 1fr; }
  .enveloppe { width: min(100% - 24px, 1180px); }
}
"""

_SCRIPT = """
(function () {
  const boutonRecharger = document.getElementById("recharger-page");
  if (boutonRecharger) {
    boutonRecharger.addEventListener("click", function () { window.location.reload(); });
  }

  const versionInitiale = document.body.dataset.versionDonnees || "";
  const texteActualisation = document.getElementById("actualisation-texte");
  let verificationEnCours = false;
  let rechargementEnCours = false;

  function uneSaisieEstEnCours() {
    const actif = document.activeElement;
    return Boolean(actif && ["INPUT", "TEXTAREA", "SELECT"].indexOf(actif.tagName) !== -1);
  }

  async function verifierVersionDonnees() {
    if (verificationEnCours || rechargementEnCours || !versionInitiale) return;
    verificationEnCours = true;
    try {
      const reponse = await fetch("/version-donnees", {cache: "no-store"});
      if (!reponse.ok) return;
      const donnees = await reponse.json();
      if (donnees.version === versionInitiale) return;
      if (uneSaisieEstEnCours()) {
        if (texteActualisation) texteActualisation.textContent = "Nouvelles données disponibles — rechargement après la saisie";
        return;
      }
      rechargementEnCours = true;
      if (texteActualisation) texteActualisation.textContent = "Nouvelles données disponibles — actualisation…";
      window.location.reload();
    } catch (erreur) {
      // Réseau momentanément indisponible : nouvel essai dans 2 s.
    } finally {
      verificationEnCours = false;
    }
  }

  window.setInterval(verifierVersionDonnees, 2000);

  const bouton = document.getElementById("lancer-integration");
  const retour = document.getElementById("retour-integration");
  if (bouton && retour) {
    bouton.addEventListener("click", async function () {
      bouton.disabled = true;
      retour.textContent = "Recherche de fichiers prêts…";
      retour.className = "retour";
      try {
        const reponse = await fetch("/integration", {method: "POST"});
        const donnees = await reponse.json();
        if (!reponse.ok) throw new Error(donnees.detail || "Erreur HTTP " + reponse.status);
        const resultats = donnees.resultats || [];
        if (resultats.length === 0) {
          retour.textContent = "Aucun fichier prêt pour le moment (stabilisation en cours ou dépôt vide).";
        } else {
          const resumes = resultats.map(function (r) { return r.fichier + " : " + r.statut; });
          retour.textContent = "Traitement terminé — " + resumes.join(" · ");
        }
        window.setTimeout(function () { window.location.reload(); }, 1200);
      } catch (erreur) {
        bouton.disabled = false;
        retour.className = "retour avertissement";
        retour.textContent = "Le déclenchement a échoué : " + erreur.message;
      }
    });
  }

  const boutonChargement = document.getElementById("lancer-chargement");
  const boutonSuivant = document.getElementById("charger-suivant");
  const boutonReinit = document.getElementById("reinitialiser");
  const champDelai = document.getElementById("delai-minutes");
  const etatSimulation = document.getElementById("etat-simulation");
  if (!boutonChargement || !boutonSuivant || !boutonReinit || !champDelai || !etatSimulation) return;

  let minuterie = null;
  let etaitEnCours = false;

  function formaterDuree(secondes) {
    if (secondes === null || secondes === undefined) return "";
    if (secondes >= 60) {
      const minutes = Math.floor(secondes / 60);
      const reste = Math.round(secondes % 60);
      return minutes + " min" + (reste ? " " + reste + " s" : "");
    }
    return Math.round(secondes) + " s";
  }

  function afficherEtat(etat) {
    const morceaux = [];
    if (etat.message) morceaux.push(etat.message);
    if (etat.mois_reference && etat.mois_reference.length) {
      morceaux.push(etat.mois_integres.length + "/" + etat.mois_reference.length + " mois intégrés");
    }
    if (etat.en_cours) {
      if (etat.mois_en_attente && etat.mois_en_attente.length) {
        morceaux.push("en attente d’intégration : " + etat.mois_en_attente.join(", "));
      } else if (etat.secondes_avant_prochain !== null && etat.secondes_avant_prochain !== undefined) {
        morceaux.push("prochain dépôt dans " + formaterDuree(etat.secondes_avant_prochain));
      }
    }
    if (etat.boucle) {
      let texteBoucle = "Boucle automatique : toutes les " + etat.boucle.intervalle_secondes + " s";
      if (etat.boucle.prochain_passage_secondes !== null && etat.boucle.prochain_passage_secondes !== undefined) {
        texteBoucle += " (prochain passage dans " + formaterDuree(etat.boucle.prochain_passage_secondes) + ")";
      }
      morceaux.push(texteBoucle);
    }
    etatSimulation.textContent = morceaux.join(" · ");
    etatSimulation.className = "retour etat-simulation";
    boutonChargement.disabled = etat.en_cours;
    champDelai.disabled = etat.en_cours;
    boutonSuivant.disabled = !etat.mois_restants || etat.mois_restants.length === 0;
  }

  async function rafraichirSimulation() {
    try {
      const reponse = await fetch("/simulation", {cache: "no-store"});
      const etat = await reponse.json();
      if (!reponse.ok) throw new Error(etat.detail || "Erreur HTTP " + reponse.status);
      const venaitDeFinir = etaitEnCours && !etat.en_cours;
      etaitEnCours = etat.en_cours;
      afficherEtat(etat);
      if (etat.en_cours) {
        if (!minuterie) minuterie = window.setInterval(rafraichirSimulation, 1000);
      } else if (minuterie) {
        window.clearInterval(minuterie);
        minuterie = null;
      }
      if (venaitDeFinir) {
        etatSimulation.textContent += " · rechargement de la page…";
        window.setTimeout(function () { window.location.reload(); }, 1000);
      }
    } catch (erreur) {
      etatSimulation.className = "retour etat-simulation avertissement";
      etatSimulation.textContent = "État du chargement indisponible : " + erreur.message;
    }
  }

  boutonChargement.addEventListener("click", async function () {
    const valeur = Number(String(champDelai.value).replace(",", "."));
    if (!Number.isFinite(valeur) || valeur <= 0 || valeur > 1440) {
      etatSimulation.className = "retour etat-simulation avertissement";
      etatSimulation.textContent = "Le temps de rotation doit être un nombre de minutes entre 1 et 1440.";
      return;
    }
    boutonChargement.disabled = true;
    champDelai.disabled = true;
    etatSimulation.className = "retour etat-simulation";
    etatSimulation.textContent = "Démarrage du chargement…";
    try {
      const reponse = await fetch("/simulation/demarrer", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({delai_minutes: valeur})
      });
      const etat = await reponse.json();
      if (!reponse.ok) throw new Error(typeof etat.detail === "string" ? etat.detail : "Erreur HTTP " + reponse.status);
      etaitEnCours = etat.en_cours;
      afficherEtat(etat);
      if (etat.en_cours && !minuterie) {
        minuterie = window.setInterval(rafraichirSimulation, 1000);
      }
    } catch (erreur) {
      boutonChargement.disabled = false;
      champDelai.disabled = false;
      etatSimulation.className = "retour etat-simulation avertissement";
      etatSimulation.textContent = "Impossible de démarrer le chargement : " + erreur.message;
    }
  });

  boutonSuivant.addEventListener("click", async function () {
    boutonSuivant.disabled = true;
    etatSimulation.className = "retour etat-simulation";
    etatSimulation.textContent = "Chargement du mois suivant…";
    try {
      const reponse = await fetch("/simulation/mois-suivant", {method: "POST"});
      const etat = await reponse.json();
      if (!reponse.ok) throw new Error(typeof etat.detail === "string" ? etat.detail : "Erreur HTTP " + reponse.status);
      etaitEnCours = etat.en_cours;
      afficherEtat(etat);
      if (etat.en_cours && !minuterie) {
        minuterie = window.setInterval(rafraichirSimulation, 1000);
      }
    } catch (erreur) {
      boutonSuivant.disabled = false;
      etatSimulation.className = "retour etat-simulation avertissement";
      etatSimulation.textContent = "Impossible de charger le mois suivant : " + erreur.message;
    }
  });

  boutonReinit.addEventListener("click", async function () {
    if (!window.confirm("Réinitialiser le système ? Tous les relevés, bilans et fichiers déposés, traités ou rejetés seront supprimés. Les références restent.")) return;
    boutonReinit.disabled = true;
    etatSimulation.className = "retour etat-simulation";
    etatSimulation.textContent = "Réinitialisation en cours…";
    try {
      const reponse = await fetch("/reinitialiser", {method: "POST"});
      const donnees = await reponse.json();
      if (!reponse.ok) throw new Error(typeof donnees.detail === "string" ? donnees.detail : "Erreur HTTP " + reponse.status);
      if (minuterie) {
        window.clearInterval(minuterie);
        minuterie = null;
      }
      etaitEnCours = false;
      afficherEtat(donnees.etat);
      etatSimulation.textContent = (donnees.message || "Système réinitialisé.") + " Rechargement de la page…";
      window.setTimeout(function () { window.location.reload(); }, 800);
    } catch (erreur) {
      boutonReinit.disabled = false;
      etatSimulation.className = "retour etat-simulation avertissement";
      etatSimulation.textContent = "La réinitialisation a échoué : " + erreur.message;
    }
  });

  rafraichirSimulation();
})();
"""


def rendre_page(
    configuration: Configuration,
    stockage: StockageDuckDB,
    mois_demande: str | None = None,
) -> str:
    mois_disponibles = stockage.lire_mois_disponibles()
    if mois_demande is not None:
        mois_selectionne: str | None = valider_mois(mois_demande)
    else:
        mois_selectionne = mois_disponibles[-1] if mois_disponibles else None
    bilans = (
        stockage.lire_bilans(mois_selectionne)
        if mois_selectionne is not None
        else []
    )
    recents = lister_fichiers_recents(configuration)
    depot = configuration.dossier_depot
    en_attente = (
        sorted(
            chemin.name
            for chemin in depot.glob("*.csv")
            if mois_du_nom_de_fichier(chemin.name) is not None
        )
        if depot.exists()
        else []
    )

    total_kwh = sum(float(bilan["conso_totale_kwh"]) for bilan in bilans)
    nb_depasses = sum(1 for bilan in bilans if bilan["objectif_depasse"])

    navigation_mois = "".join(
        f'<a class="{"actif" if mois == mois_selectionne else ""}" '
        f'href="/?mois={_e(mois)}">{_e(mois)}</a>'
        for mois in mois_disponibles
    )
    if navigation_mois:
        navigation_mois = (
            '<nav class="mois" aria-label="Mois disponibles">'
            + navigation_mois
            + "</nav>"
        )

    if mois_selectionne and mois_selectionne not in mois_disponibles:
        message_mois = (
            f'<p class="vide">Aucune donnée enregistrée pour {_e(mois_selectionne)}.</p>'
        )
    elif not mois_selectionne:
        message_mois = (
            '<div class="vide"><strong>Aucun bilan pour le moment.</strong>'
            "<p>Déposez un fichier <code>releves-AAAA-MM.csv</code> dans "
            "<code>data/depot</code>, puis actualisez cette page.</p></div>"
        )
    elif not bilans:
        message_mois = '<p class="vide">Aucun bilan pour ce mois.</p>'
    else:
        lignes = "".join(_ligne_bilan(bilan) for bilan in bilans)
        message_mois = (
            '<div class="tableau"><table>'
            "<thead><tr><th>Site</th><th>Consommation</th><th>Objectif</th>"
            "<th>Écart</th><th>Plus fort compteur</th>"
            "<th>Plus fort en heures creuses</th><th>Ingéré le</th></tr></thead>"
            f"<tbody>{lignes}</tbody></table></div>"
        )

    if en_attente:
        texte_attente = (
            f"{len(en_attente)} fichier(s) dans le dépôt, en attente de traitement : "
            + ", ".join(_e(nom) for nom in en_attente)
        )
    else:
        texte_attente = "Aucun fichier en attente dans le dossier de dépôt."

    synthese_mois = (
        f"Bilans de {_e(mois_selectionne)}"
        if mois_selectionne
        else "Bilans mensuels"
    )
    lien_bilans = (
        f'<a href="/bilans?mois={_e(mois_selectionne)}">/bilans?mois={_e(mois_selectionne)}</a>'
        if mois_selectionne
        else ""
    )
    fichiers_traites = _html_fichiers(
        recents, "integre", "Aucun fichier traité pour le moment."
    )
    fichiers_rejetes = _html_fichiers(
        recents, "rejete", "Aucun fichier rejeté."
    )
    if configuration.mode_local:
        actions_integration = """
        <div class="actions">
          <button class="bouton" id="lancer-integration" type="button">Lancer l’intégration</button>
        </div>"""
        simulation_html = f"""
      <div class="simulation">
        <h3>Simulation du chargement mensuel</h3>
        <p class="secondaire">Dépose les mois de référence restants un par un, de janvier à décembre, jusqu’à épuisement. Le bouton « Réinitialiser » vide la base et les dossiers d’exécution, sans supprimer les références.</p>
        <p class="secondaire" id="info-boucle">Boucle automatique : un passage toutes les {configuration.intervalle_secondes:g} s ; un fichier est lu après {configuration.delai_stabilite_secondes:g} s de taille stable.</p>
        <div class="actions simulation-actions">
          <label class="champ" for="delai-minutes">Temps de rotation entre deux mois
            <input id="delai-minutes" type="number" min="1" max="1440" step="1" value="1" inputmode="numeric">
            <span>minute(s)</span>
          </label>
          <button class="bouton" id="lancer-chargement" type="button">Lancer le chargement</button>
          <button class="bouton bouton-secondaire" id="charger-suivant" type="button">Mois suivant maintenant</button>
          <button class="bouton bouton-secondaire" id="reinitialiser" type="button">Réinitialiser</button>
        </div>
        <p id="etat-simulation" class="retour etat-simulation" aria-live="polite">Chargement non lancé.</p>
      </div>"""
    else:
        actions_integration = ""
        simulation_html = ""

    version_donnees = signature_donnees(configuration, stockage)["version"]
    return f"""<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <noscript><meta http-equiv="refresh" content="30"></noscript>
  <title>Suivi énergie — démonstrateur local</title>
  <style>{_CSS}</style>
</head>
<body data-version-donnees="{version_donnees}">
  <header class="bandeau">
    <div class="enveloppe entete">
      <div>
        <p class="surtitre">Démonstrateur local</p>
        <h1>Suivi énergie</h1>
        <p>Relevés mensuels, contrôles automatiques et bilans par site.</p>
      </div>
      <div class="entete-outils">
        <div class="statut"><span class="point"></span> Service en ligne</div>
        <div class="actualisation">
          <span id="actualisation-texte">Actualisation automatique (vérification toutes les 2 s)</span>
          <button class="bouton-recharger" id="recharger-page" type="button">↻ Recharger</button>
        </div>
      </div>
    </div>
  </header>
  <main class="enveloppe">
    <section class="grille-resume" aria-label="Résumé">
      <article class="resume"><span class="etiquette">Mois affiché</span><span class="valeur">{_e(mois_selectionne or "—")}</span><span class="etiquette">{len(bilans)} bilan(s) de site</span></article>
      <article class="resume"><span class="etiquette">Consommation totale</span><span class="valeur">{_nombre(total_kwh)}</span><span class="etiquette">kWh sur le mois</span></article>
      <article class="resume"><span class="etiquette">Sites au-dessus de l’objectif</span><span class="valeur">{nb_depasses}</span><span class="etiquette">sur {len(bilans)} site(s) suivi(s)</span></article>
      <article class="resume"><span class="etiquette">Mois enregistrés</span><span class="valeur">{len(mois_disponibles)}</span><span class="etiquette">dans la base DuckDB</span></article>
    </section>

    <section class="carte">
      <div class="entete-section">
        <div>
          <h2>{synthese_mois}</h2>
          <p class="secondaire">Les données affichées proviennent de la base <code>data/energie.duckdb</code>.</p>
        </div>
        {navigation_mois}
      </div>
      {message_mois}
    </section>

    <section class="carte">
      <div class="entete-section">
        <div>
          <h2>Intégration du dépôt</h2>
          <p class="secondaire">Copiez un fichier <code>releves-AAAA-MM.csv</code> dans <code>data/depot</code>. La boucle attend que sa taille soit stable avant de le traiter.</p>
        </div>
        {actions_integration}
      </div>
      <p id="retour-integration" class="retour" aria-live="polite">{_e(texte_attente)}</p>
      {simulation_html}
    </section>

    <section class="carte">
      <div class="entete-section">
        <div>
          <h2>Derniers fichiers</h2>
          <p class="secondaire">Archives conservées dans <code>data/traites</code> et <code>data/rejets</code>.</p>
        </div>
      </div>
      <div class="deux-colonnes">
        <div class="colonne-fichiers">
          <h3>Intégrés</h3>
          {fichiers_traites}
        </div>
        <div class="colonne-fichiers">
          <h3>Rejetés</h3>
          {fichiers_rejetes}
        </div>
      </div>
    </section>

    <footer class="pied">
      <a href="/sante">/sante</a>
      {lien_bilans}
      <a href="/questions">/questions</a>
      <a href="/docs">Documentation API</a>
      <p>Les 11 questions sont consultables avec Postman ou depuis cette documentation.</p>
    </footer>
  </main>
  <script>{_SCRIPT}</script>
</body>
</html>
"""
