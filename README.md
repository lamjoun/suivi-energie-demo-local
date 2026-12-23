# Suivi énergie — démonstrateur local

**Des fichiers CSV mensuels à un tableau de bord.** Déposez les relevés électriques du mois : l'application les contrôle, calcule un bilan par site, range le fichier, puis répond à 11 questions en SQL depuis une API et une page web. Tout tient dans **un seul conteneur Docker**.

![Page d'accueil après le dépôt du fichier de mars : 5 bilans, un par site](docs/captures/page-accueil.png)

---

**Sommaire**

*Découvrir* — [Ce que montre la démo](#ce-que-montre-la-démo) · [Le parcours en images](#le-parcours-en-images)
*Utiliser* — [Démarrage rapide](#démarrage-rapide) · [Le scénario de démonstration](#le-scénario-de-démonstration) · [La page web](#la-page-web) · [L'API et les 11 questions](#lapi-et-les-11-questions) · [Postman](#postman)
*Comprendre* — [Comment ça marche](#comment-ça-marche) · [Les données](#les-données) · [Architecture](#architecture) · [Réglages](#réglages) · [Organisation du code](#organisation-du-code)
*Vérifier* — [Tests](#tests) · [Accès depuis un autre poste](#accès-depuis-un-autre-poste) · [En cas de problème](#en-cas-de-problème)

---

## Ce que montre la démo

C'est une chaîne de traitement complète, miniature mais réaliste :

- **Dépôt de fichiers** — il suffit de copier un CSV `releves-AAAA-MM.csv` dans `data/depot/`. Aucune interface d'import, aucun formulaire : le dossier *est* l'interface.
- **Contrôles stricts** — un fichier erroné est rejeté **en entier**, avec la liste complète des erreurs. Aucun bilan n'est jamais calculé sur des données douteuses.
- **Bilans par site** — consommation totale, objectif, dépassement, compteur le plus consommateur, et compteur le plus consommateur en heures creuses.
- **Pas de doublon** — redéposer le même mois remplace ses données au lieu de les additionner.
- **11 questions** résolues en SQL sur DuckDB, exposées par une API et une page web qui se rafraîchit seule.
- **Chargement simulé** — les douze mois s'intègrent un par un, à un rythme réglable, pour une démonstration guidée.

## Le parcours en images

| Mars 2025 chargé | Année 2025 complète |
|---|---|
| ![Bilans de mars 2025](docs/captures/page-accueil.png) | ![Bilans de décembre 2025, 12 mois intégrés](docs/captures/page-12-mois.png) |

Un mois déposé, puis les douze mois de 2025 : **60 bilans** et **4 380 relevés** dans DuckDB.

![Animation : passage de mars 2025 à l'année complète](docs/captures/demo.gif)

L'API expose aussi sa documentation interactive, générée automatiquement :

![Documentation interactive de l'API (Swagger)](docs/captures/api-docs.png)

## Démarrage rapide

**Prérequis :** Docker Desktop en marche. Python n'est **pas nécessaire** pour lancer la démo — les CSV de référence sont déjà dans le dépôt. Il ne sert qu'aux tests et à la régénération des données.

Dans PowerShell, à la racine du dépôt :

```powershell
# 1. Démarrer l'application (http://localhost:8000)
Copy-Item .env.example .env
docker compose up --build -d
Invoke-RestMethod http://localhost:8000/sante   # {"statut":"ok"}

# 2. Déposer un mois…
Copy-Item data\reference\releves-2025-03.csv data\depot\

# 3. Ouvrir le tableau de bord
Start-Process http://localhost:8000
```

Quelques secondes plus tard, le fichier a quitté `data\depot\` pour `data\traites\` et la page affiche **5 bilans**, un par site. La documentation interactive est sur `http://localhost:8000/docs`.

Pour arrêter : `docker compose down` (les données de `data\` et l'image restent). Pour supprimer aussi l'image : `docker compose down --rmi local`.

### Sans Docker

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
uvicorn suivi_energie.api.app:application --host 127.0.0.1 --port 8000
```

## Le scénario de démonstration

Les quatre temps qui montrent l'essentiel. Chaque bloc est à taper à la racine du dépôt, sur la machine où tourne Docker.

### 1. Une année entière

```powershell
Copy-Item data\reference\releves-2025-*.csv data\depot\
Start-Sleep -Seconds 20
Get-ChildItem data\depot, data\traites
@((Invoke-RestMethod "http://localhost:8000/bilans?mois=2025-03").bilans).Count          # 5
@((Invoke-RestMethod "http://localhost:8000/questions/9?site=LYO").resultat).Count       # 12
Invoke-RestMethod "http://localhost:8000/questions/6?annee=2025"
```

Les douze fichiers passent dans `data\traites\` ; la base contient 60 bilans et 4 380 relevés. La question 6 classe les cinq sites sur l'année.

### 2. Un fichier invalide est rejeté en entier

```powershell
@"
compteur_id,date,kwh,kwh_heures_creuses
CH-01,2025-03-01,-5,0
CH-01,2025-02-28,10,1
"@ | Set-Content -Encoding utf8 data\depot\releves-2025-03.csv
Start-Sleep -Seconds 8
Get-Content data\rejets\releves-2025-03.erreurs.json -Raw
```

Le fichier part dans `data\rejets\` avec son compte rendu, qui liste **toutes** les erreurs d'un coup — ici la consommation négative, la date hors du mois, et les quatre sites restés sans aucun compteur :

```json
"erreur": "donnees_invalides",
"details": [
  "ligne 2 — Lyon / CH-01 : kWh négatif",
  "ligne 3 — Lyon / CH-01 : date 2025-02-28 hors du mois 2025-03",
  "Brest : aucun compteur", "Lille : aucun compteur",
  "Montpellier : aucun compteur", "Nantes : aucun compteur"
]
```

**Les bilans précédents sont intacts** : c'est tout l'intérêt du rejet atomique.

### 3. Le même mois deux fois ne duplique rien

```powershell
Copy-Item data\reference\releves-2025-03.csv data\depot\
Start-Sleep -Seconds 8
@((Invoke-RestMethod "http://localhost:8000/bilans?mois=2025-03").bilans).Count   # toujours 5
```

Les relevés et les bilans du mois sont remplacés ; seule la date d'ingestion change.

### 4. Le chargement guidé

Sur la page, le bouton **Lancer le chargement** dépose les mois restants un par un, en attendant le *temps de rotation* choisi entre chacun (1 minute par défaut, jusqu'à 1 440). **Mois suivant maintenant** raccourcit l'attente, **Réinitialiser** remet tout à zéro. C'est la version « spectacle » du scénario 1.

## La page web

`http://localhost:8000` vérifie l'état des données toutes les 2 secondes et se recharge dès qu'un bilan, un fichier en attente ou une archive change — avec un rechargement de secours toutes les 30 secondes si JavaScript est désactivé. Le bouton **↻ Recharger** force l'actualisation.

| Bouton | Ce qu'il fait |
|---|---|
| **Lancer l'intégration** | demande à la boucle un passage immédiat. **Il n'envoie aucun fichier** : le CSV doit déjà être dans `data/depot/`. Juste après une copie, il peut répondre « aucun fichier prêt », le temps que la taille se stabilise. |
| **Lancer le chargement** | dépose les mois de référence restants un par un, avec le temps de rotation choisi. |
| **Mois suivant maintenant** | dépose immédiatement le mois suivant. |
| **Réinitialiser** | vide relevés, bilans, base et dossiers de travail, et interrompt un chargement. Les CSV de `data/reference/` sont conservés. |

La page affiche aussi le rythme de la boucle automatique : un passage toutes les 5 secondes, après 2 secondes de taille stable.

## L'API et les 11 questions

| Appel | Réponse |
|---|---|
| `GET /sante` | vérifie que le service et DuckDB répondent |
| `GET /bilans?mois=2025-03` | les bilans d'un mois |
| `GET /questions` | la liste des 11 questions et de leurs paramètres |
| `GET /questions/{n}?…` | la réponse à la question `n`, en JSON |
| `POST /integration` | demande un passage immédiat de la boucle |
| `GET /` · `GET /docs` | la page web · la documentation interactive |
| `GET /simulation` · `POST /simulation/demarrer` · `POST /simulation/mois-suivant` | le chargement guidé |
| `POST /reinitialiser` | vide les données et les fichiers d'exécution |
| `GET /version-donnees` | empreinte légère de l'état, lue toutes les 2 s par la page |

Un mois sans données répond `404`, un paramètre manquant ou invalide `422`, une question inconnue `404`.

Les sites sont `LYO`, `NAN`, `LIL`, `BRE`, `MPL` ; les compteurs viennent de `compteurs.csv`.

| N° | Question | Paramètres | Exemple |
|---|---|---|---|
| 1 | Consommation totale d'un site sur un mois | `site`, `mois` | `/questions/1?site=LYO&mois=2025-03` |
| 2 | Compteur qui consomme le plus sur un site | `site`, `mois` | `/questions/2?site=LYO&mois=2025-03` |
| 3 | Compteur qui consomme le plus en heures creuses | `site`, `mois` | `/questions/3?site=LYO&mois=2025-03` |
| 4 | Consommation moyenne par jour d'un compteur | `compteur`, `mois` | `/questions/4?compteur=CH-01&mois=2025-03` |
| 5 | Sites qui ont dépassé leur objectif mensuel | `mois` | `/questions/5?mois=2025-03` |
| 6 | Classement des sites sur l'année | `annee` | `/questions/6?annee=2025` |
| 7 | Consommation au m² de chaque site | `mois` | `/questions/7?mois=2025-03` |
| 8 | Part des heures creuses par site | `mois` | `/questions/8?mois=2025-03` |
| 9 | Évolution d'un site, mois par mois | `site`, `annee` facultative | `/questions/9?site=LYO` |
| 10 | Répartition par usage | `mois`, `site` facultatif | `/questions/10?mois=2025-03` |
| 11 | Les 5 jours de plus forte consommation | `annee` **ou** `mois`, `site` facultatif | `/questions/11?annee=2025` |

Sans `annee` ni `mois`, la question 11 répond `422`.

## Postman

Importer [`postman/suivi-energie-demo.postman_collection.json`](postman/suivi-energie-demo.postman_collection.json). La collection couvre la santé, les bilans, l'intégration, **les 11 questions** et la simulation, **sans aucune clé ni authentification** : elle n'utilise que la variable `base_url`, fixée à `http://localhost:8000`.

```powershell
winget install --id Postman.Postman -e --source winget   # si Postman manque
```

Utiliser **Send** requête par requête, ou **Run folder** sur le dossier **Questions (11)**. Ne pas lancer la collection entière d'un bloc : **Réinitialiser** viderait la base avant les questions.

## Comment ça marche

```mermaid
flowchart LR
    A["Fichier CSV du mois"] --> B{"Contrôles"}
    B -->|"valide"| C["Calcul d'un bilan par site"]
    C --> D[("Tables DuckDB")]
    D --> E["API : 11 questions"]
    C --> F["Fichier rangé dans traites/"]
    B -->|"invalide"| G["Fichier rangé dans rejets/<br/>avec la liste des erreurs"]
```

1. On copie un ou plusieurs `releves-AAAA-MM.csv` dans `data/depot/`.
2. La boucle attend que la **taille du fichier soit stable** — sinon elle lirait une copie en cours — puis l'application le lit et le contrôle.
3. **À la moindre erreur, tout le fichier est rejeté** : rien n'est enregistré, et le fichier part dans `data/rejets/` avec un `*.erreurs.json`.
4. Sinon, les relevés sont regroupés par site puis par compteur, les bilans calculés, le tout écrit dans DuckDB, et le fichier rangé dans `data/traites/`.
5. Redéposer le même mois **remplace** ses données.
6. On interroge ensuite par l'API ou par la page.

**Un exemple.** En un mois, le site de Lyon a trois compteurs :

| Compteur | Usage | Total (kWh) | Dont heures creuses (kWh) |
|---|---|---|---|
| CH-01 | chauffage | 1 200 | 500 |
| EC-01 | éclairage | 300 | 40 |
| IT-01 | informatique | 700 | 550 |

Son bilan : **2 200 kWh** pour un objectif de 2 500, donc pas de dépassement. Le chauffage consomme le plus ; l'informatique consomme le plus en heures creuses.

**Ce qui fait rejeter un fichier :** un site sans nom, un site sans compteur, une consommation négative, des heures creuses supérieures au total ou négatives, un compteur inconnu, une date hors du mois, un relevé en double, une valeur non numérique. Toutes les erreurs sont listées avant de conclure.

## Les données

```mermaid
erDiagram
    SITES ||--o{ COMPTEURS : "équipe"
    COMPTEURS ||--o{ RELEVES : "produit"
    SITES ||--o{ BILANS_MENSUELS : "a"
    SITES {
        string site_id PK
        string nom
        string ville
        int surface_m2
        int objectif_mensuel_kwh
    }
    COMPTEURS {
        string compteur_id PK
        string site_id FK
        string usage
        date date_pose
    }
    RELEVES {
        string compteur_id FK
        date date
        float kwh
        float kwh_heures_creuses
    }
    BILANS_MENSUELS {
        string site_id FK
        string mois
        float conso_totale_kwh
        string compteur_max_conso
        string compteur_max_heures_creuses
        string libelle
        datetime date_ingestion
    }
```

| Table | Une ligne représente | Volume |
|---|---|---|
| `sites` | un site, avec sa surface et son objectif mensuel | 5 |
| `compteurs` | un usage dans un site : chauffage, éclairage, informatique… | 12 |
| `releves` | la consommation d'un compteur sur une journée | ~370 par mois |
| `bilans_mensuels` | **le résultat** : un site sur un mois | 5 par mois |

Les relevés déposés ressemblent à ceci :

```csv
compteur_id,date,kwh,kwh_heures_creuses
CH-01,2025-03-14,41.8,17.5
IT-01,2025-03-14,23.1,18.9
```

Toutes les données sont **fictives**, produites par un script à graine fixe : deux générations donnent des fichiers identiques. Le libellé d'un bilan est le `nom` du site dans `sites.csv`.

Le jeu versionné couvre **les douze mois de 2025**. Pour le régénérer :

```powershell
python scripts\generer_donnees.py --annee 2025   # janvier à décembre
python scripts\generer_donnees.py                # mars 2025 seulement
```

## Architecture

```mermaid
flowchart TB
    DET["Détection d'un nouveau fichier"] --> INT["Intégration<br/>lire, regrouper, enregistrer, ranger"]
    INT --> COE["Cœur métier<br/>contrôles et calculs"]
    INT --> STO{{"Accès au stockage"}}
    API["API et page web"] --> STO
    STO --> TAB[("DuckDB")]
```

Le **cœur métier ne connaît ni base de données ni bibliothèque web**. Il reçoit des structures Python, renvoie des lignes ou des erreurs, et se teste seul. Tout le reste — lecture CSV, DuckDB, boucle, API, page — est un adaptateur autour de lui. C'est ce qui rend les contrôles vérifiables sans rien installer.

```mermaid
flowchart LR
    U([Utilisateur]) -->|"copie le CSV"| D["data/depot"]
    U -->|"navigateur ou Postman"| APP
    subgraph DC["Docker Compose"]
        APP["Conteneur app<br/>API + page web + boucle"]
    end
    APP -->|"surveille"| D
    APP -->|"range"| T["data/traites ou data/rejets"]
    APP -->|"écrit et interroge"| DB[("DuckDB<br/>data/energie.duckdb")]
```

La boucle, l'API et la page tournent dans **un seul processus** : DuckDB n'accepte qu'un écrivain, et une connexion unique protégée par un verrou évite tout conflit.

Le [`Dockerfile`](Dockerfile) fabrique l'image : Python 3.13, le code, les dépendances, puis Uvicorn sur `0.0.0.0:8000` **à l'intérieur** du conteneur, avec un `HEALTHCHECK` sur `/sante`. Le [`compose.yaml`](compose.yaml) décrit comment la lancer : variables, montage de `./data` sur `/donnees`, et publication du port :

```yaml
ports:
  - "${IP_ECOUTE:-127.0.0.1}:${PORT:-8000}:8000"
```

`IP_ECOUTE` est l'adresse d'écoute **sur la machine hôte**, `PORT` le port publié, le dernier `8000` celui d'Uvicorn dans le conteneur. Modifier le code impose `--build` ; modifier `.env` impose seulement `--force-recreate app`.

## Réglages

Dans `.env`, copié depuis `.env.example` :

| Variable | Défaut | Rôle |
|---|---|---|
| `DOSSIER_DONNEES` | `./data` | dossier contenant `reference/`, `depot/`, `traites/`, `rejets/` et la base. Compose le fixe à `/donnees`. |
| `INTERVALLE_SECONDES` | `5` | secondes entre deux passages de la boucle |
| `DELAI_STABILITE_SECONDES` | `2` | durée pendant laquelle la taille d'un fichier doit rester stable avant lecture |
| `PORT` | `8000` | port publié sur la machine hôte |
| `IP_ECOUTE` | `127.0.0.1` | adresse d'écoute : `127.0.0.1` pour la machine seule, `0.0.0.0` pour le réseau local |

| Emplacement | Contenu |
|---|---|
| `data/reference/` | les CSV versionnés : `sites.csv`, `compteurs.csv`, `releves-2025-01…12.csv` |
| `data/depot/` | les fichiers en attente de traitement |
| `data/traites/` · `data/rejets/` | les fichiers intégrés · les fichiers refusés et leur `*.erreurs.json` |
| `data/energie.duckdb` | la base, créée au démarrage |

`depot/`, `traites/`, `rejets/`, la base et `.env` ne sont jamais versionnés. Un fichier dont le nom ne commence pas par `releves-`, ou dont le mois est invalide, est ignoré.

## Organisation du code

```text
src/suivi_energie/
├── coeur/          contrôles et calculs, sans dépendance externe
├── adaptateurs/    CSV, boucle, DuckDB et les 11 requêtes SQL
├── api/            API FastAPI et cycle de vie de l'application
└── web/            page web rendue côté serveur
scripts/            générateur de données et lanceur des cas
tests/              tests et oracle indépendant des questions
postman/            collection Postman sans clé
data/reference/     jeu annuel versionné ; le reste de data/ est local
docs/captures/      captures de la page et de l'API
Dockerfile          image de l'application
compose.yaml        lancement local avec le volume ./data
```

## Tests

Avec l'environnement Python installé :

```powershell
pytest
python scripts/lancer_cas.py
```

**69 tests** et **6 cas de référence**. Ce qu'ils couvrent :

- les 6 cas de l'oracle métier (`tests/oracle/cas.json`), sans DuckDB ni API ;
- la pureté du cœur et la liste **complète** des erreurs d'un fichier ;
- l'intégration : 5 bilans et 372 relevés pour mars, déplacement du fichier, rejet atomique, même mois redéposé sans doublon ;
- le jeu annuel : 60 bilans, 4 380 relevés ;
- l'attente de stabilité de taille par la boucle ;
- le chargement guidé : rotation, progression, arrêt après douze mois, refus d'un second démarrage, réinitialisation ;
- les contrôles de la page web ;
- **les 11 questions comparées à un calcul indépendant du SQL** (`tests/oracle/questions.py`), qui relit directement les CSV avec la bibliothèque standard — sur mars puis sur l'année ;
- l'API, la page et la boucle de fond dans le même processus.

Ce dernier point est le garde-fou : si une requête SQL se trompe, la comparaison au calcul indépendant le révèle.

## Accès depuis un autre poste

**`localhost` désigne toujours la machine qui exécute la commande.** Si Docker tourne sur un serveur et votre navigateur sur un autre PC, `http://localhost:8000` vise *votre* PC — et `http://ADRESSE_DU_SERVEUR:8000` échoue aussi, car le port n'est publié que sur `127.0.0.1` du serveur.

**Solution recommandée : un tunnel SSH**, sans ouvrir aucun port. Dans un PowerShell local, à laisser ouvert :

```powershell
ssh -N -L 8000:127.0.0.1:8000 UTILISATEUR@ADRESSE_DU_SERVEUR_DOCKER
```

`http://localhost:8000` fonctionne alors depuis ce PC, navigateur comme Postman. Si le port 8000 est pris localement, utiliser `-L 8080:127.0.0.1:8000` et `http://localhost:8080`.

**Autre solution : ouvrir le port sur le réseau local** — uniquement sur un réseau privé de confiance, car **l'application n'a aucune authentification** et ne doit jamais être exposée sur Internet. Mettre `IP_ECOUTE=0.0.0.0` dans `.env`, recréer le conteneur, puis, dans un PowerShell administrateur :

```powershell
New-NetFirewallRule -DisplayName "Suivi energie demo 8000" `
  -Direction Inbound -Protocol TCP -LocalPort 8000 `
  -Action Allow -Profile Private
```

L'adresse devient `http://ADRESSE_IP_DU_SERVEUR:8000`. Pour refermer : `Remove-NetFirewallRule -DisplayName "Suivi energie demo 8000"`, puis remettre `IP_ECOUTE=127.0.0.1`.

Dans tous les cas, ne pas remplacer `--host 0.0.0.0` par `--host 127.0.0.1` dans le `Dockerfile` : le port ne serait plus joignable depuis l'hôte. L'exposition se règle dans `.env`.

## En cas de problème

| Symptôme | Vérification |
|---|---|
| `docker` n'est pas reconnu | Docker Desktop n'est pas démarré, ou pas installé. |
| Le conteneur n'est pas `healthy` | `docker compose logs --tail 100 app` ; `data\reference\sites.csv` doit exister avant le démarrage. |
| Port 8000 déjà utilisé | mettre `PORT=8001` dans `.env`, puis `docker compose up -d --force-recreate app`. |
| Aucun bilan après le dépôt | vérifier le nom `releves-AAAA-MM.csv`, le contenu de `data\depot`, `data\traites`, `data\rejets`, puis les journaux. |
| « aucun fichier prêt » au clic | la taille du fichier n'est pas encore stable : réessayer quelques secondes plus tard. |
| `compose.yaml` introuvable | se placer à la racine du dépôt. |
| Un autre PC ne joint pas `http://IP:8000` | le port est encore lié à `127.0.0.1`, ou le pare-feu bloque le profil privé — voir [Accès depuis un autre poste](#accès-depuis-un-autre-poste). |

## Licence

Aucune licence n'est accordée : tous droits réservés.
