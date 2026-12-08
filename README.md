# Backend — Inscription-univ

API REST Django pour la plateforme **GestionScolaire**, dédiée à la gestion des inscriptions scolaires :
authentification (Djoser + SimpleJWT + Google OAuth2), gestion des élèves et des tuteurs, années scolaires,
classes et tarifs, dossiers d'inscription, paiements, notifications, FAQ et audit.

## Sommaire

- [Stack technique](#stack-technique)
- [Prérequis](#prérequis)
- [Installation](#installation)
- [Configuration](#configuration)
- [Base de données](#base-de-données)
- [Lancement](#lancement)
- [Structure du projet](#structure-du-projet)
- [Applications Django](#applications-django)
- [Endpoints API](#endpoints-api)
- [Authentification et rôles](#authentification-et-rôles)
- [Administration](#administration)
- [Variables d'environnement](#variables-denvironnement)
- [Notes techniques](#notes-techniques)

## Stack technique

- **Python 3.14**
- **Django 6.1**
- **Django REST Framework 3.18**
- **SimpleJWT** (JWT access / refresh)
- **Djoser** (inscription, activation, reset password, profil)
- **social-auth-app-django** (Google OAuth2)
- **django-cors-headers**
- **django-filter**
- **drf-spectacular** (schéma OpenAPI)
- **Pillow** (images)
- **psycopg2-binary** (PostgreSQL)
- **uv** (gestion des dépendances et de l'environnement virtuel)

## Prérequis

- **Python 3.14**
- **uv** (recommandé) — sinon `pip` + `venv`
- (Optionnel) une base **PostgreSQL** (ex. Neon) pour la production ; **SQLite** est utilisé par défaut en développement.

## Installation

```bash
cd inscription-univ

# Avec uv (recommandé)
uv sync

# Alternative : environnement virtuel classique
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

Le projet est installé en mode éditable (`inscription-univ`), ce qui rend le module
`inscription_univ` importable.

## Configuration

Créer un fichier `.env` à la racine du dossier `inscription-univ` :

```env
SECRET_KEY="votre-cle-secrete-django"
CODE_SECRET="votre-google-client-secret"
CLIENT_ID="votre-google-client-id.apps.googleusercontent.com"
# Optionnel : base PostgreSQL (sinon SQLite local)
DATABASE_URL="postgresql://user:password@host:5432/dbname?sslmode=require"
```

> `.env` est ignoré par Git (voir `.gitignore`). Ne jamais commiter de secrets.

## Base de données

Appliquer les migrations :

```bash
cd inscription-univ
.venv/bin/python manage.py migrate
```

Créer un super-utilisateur (accès à l'admin Django) :

```bash
.venv/bin/python manage.py createsuperuser
```

## Lancement

```bash
cd inscription-univ
.venv/bin/python manage.py runserver 0.0.0.0:8000
```

L'API est alors disponible sur `http://localhost:8000`.
L'interface d'administration Django est accessible sur `http://localhost:8000/admin/`.

> Un script `start` est également présent à la racine du dossier ; il régénère les fichiers
> `apps.py` de certaines applications.

## Structure du projet

```
inscription-univ/
├── config/                  # configuration Django (settings, urls, wsgi, asgi)
├── apps/
│   ├── accounts/            # utilisateurs, rôles, OTP, authentification
│   ├── core/                # BaseModel, soft delete, managers
│   ├── students/            # élèves, tuteurs, contacts d'urgence
│   ├── academics/           # années scolaires, niveaux, classes, tarifs, tranches, options
│   ├── enrollment/          # inscriptions, pièces justificatives, historique de statut
│   ├── payments/            # paiements, reçus, webhooks
│   ├── notifications/       # notifications et envois
│   ├── faq/                 # catégories et questions FAQ
│   ├── audit/               # journaux de connexion/activité, sauvegardes
│   ├── user/                # (réservé)
│   └── Inscription/         # (réservé)
├── src/inscription_univ/   # point d'entrée du package
├── manage.py
├── pyproject.toml
├── .env
└── db.sqlite3               # base SQLite (dev)
```

## Applications Django

| Application | Rôle |
|-------------|------|
| `accounts` | Modèle `Utilisateur` (UUID, email, nom, prénom, rôle, OAuth), `CodeOtp`, authentification JWT + Google OAuth2 |
| `core` | `BaseModel` (soft delete, `created_at`/`updated_at`), managers `SoftDeleteManager` / `AllObjectsManager`, helper `montant_field` |
| `students` | `Eleve`, `Tuteur`, `TuteurEleve`, `ContactUrgence` |
| `academics` | `AnneeScolaire`, `Niveau`, `Classe`, `Tarif`, `OptionAnnexe`, `Tranche` |
| `enrollment` | `Inscription` (workflow de statut), `PieceJustificative`, `HistoriqueStatut`, `InscriptionOption` |
| `payments` | `Paiement`, `Recu`, `JournalWebhookPaiement` |
| `notifications` | `Notification`, `EnvoiNotification` (SMS, WhatsApp, Email) |
| `faq` | `CategorieFaq`, `Faq` |
| `audit` | `JournalConnexion`, `JournalActivite`, `Sauvegarde` |

## Endpoints API

Les routes sont montées sous `/account/` (voir `config/urls.py`).
Les endpoints d'authentification sont montés sous `/account/auth/` (Djoser + JWT + social-auth / Google OAuth2).

| Méthode | Endpoint | Rôle |
|---------|----------|------|
| `POST` | `/account/auth/users/` | Inscription (`email, password, re_password, nom, prenom`) |
| `POST` | `/account/auth/jwt/create/` | Connexion email/mot de passe → `{ access, refresh }` |
| `POST` | `/account/auth/jwt/refresh/` | Rafraîchir le access token |
| `POST` | `/account/auth/jwt/verify/` | Vérifier un access token |
| `GET` | `/account/auth/users/me/` | Profil connecté (JWT requis) |
| `GET` | `/account/auth/o/google-oauth2/?redirect_uri=…` | URL d'autorisation Google (`authorization_url`) |
| `POST` | `/account/auth/o/google-oauth2/` | Échange code + state (form-urlencoded) → `{ access, refresh, user }` |

Djoser expose également les endpoints d'activation, de réinitialisation de mot de passe, etc.
L'interface d'administration est disponible sur `/admin/`.

### API métier (inscriptions, réinscriptions, pièces, paiements)

Toutes les routes ci-dessous sont montées sous `/api/` et exigent un JWT
(`Authorization: Bearer <access>`). Les routes « parent » ne renvoient que les
dossiers du tuteur connecté (404 pour un dossier d'un autre parent).

| Méthode | Endpoint | Rôles | Description |
|---------|----------|-------|-------------|
| `GET` | `/api/classes/` | Tous | Classes de l'année (ou `?annee_scolaire=<uuid>`) avec places restantes, tarif et options |
| `GET` | `/api/inscriptions/` | Tous | Liste des dossiers visibles (filtres `statut`, `type_inscription`, `annee_scolaire`) |
| `POST` | `/api/inscriptions/` | Parent / staff | Créer une inscription (élève imbriqué + classe + options) |
| `GET` | `/api/inscriptions/<uuid>/` | Tous | Détail : pièces, options, historique, montants |
| `PATCH` | `/api/inscriptions/<uuid>/` | Tous | Modifier l'élève / les options en `EN_COURS_SAISIE` |
| `POST` | `/api/inscriptions/<uuid>/soumettre/` | Tous | `EN_COURS_SAISIE` → `EN_ATTENTE_PIECES` |
| `POST` | `/api/inscriptions/<uuid>/verifier/` | Secrétariat | Contrôle des pièces → `EN_ATTENTE_PAIEMENT` |
| `POST` | `/api/inscriptions/<uuid>/refuser/` | Secrétariat | Refus avec `motif` obligatoire |
| `POST` | `/api/inscriptions/<uuid>/liste-attente/` | Tous | Placer le dossier en liste d'attente |
| `POST` | `/api/inscriptions/<uuid>/promouvoir/` | Secrétariat | Attribuer une place libérée |
| `GET` | `/api/inscriptions/<uuid>/pieces/` | Tous | Lister les pièces déposées |
| `POST` | `/api/inscriptions/<uuid>/pieces/` | Tous | Déposer une pièce (`type_document` + `fichier`, PDF/JPEG/PNG ≤ 5 Mo) |
| `POST` | `/api/pieces/<uuid>/verifier/` | Secrétariat | Valider (`VALIDEE`) ou rejeter (`REJETEE` + `motif`) une pièce |
| `POST` | `/api/reinscriptions/rechercher/` | Tous | Recherche par `matricule` : préremplissage, `deja_inscrit`, `solde_anterieur`, classes |
| `POST` | `/api/reinscriptions/` | Tous | Créer une réinscription (`matricule`, nouvelle `classe`, options, infos mises à jour) |
| `GET` | `/api/paiements/` | Tous | Paiements visibles (filtres `statut`, `inscription`) |
| `POST` | `/api/paiements/initier/` | Parent / staff | Paiement en ligne : crée un `Paiement` `EN_ATTENTE` + instructions |
| `POST` | `/api/paiements/webhook/` | Public (simulation) | Confirme/échoue un paiement par `reference_transaction` (idempotent) |
| `POST` | `/api/paiements/guichet/` | Caisse | Paiement immédiat `REUSSI` + reçu |
| `GET` | `/api/recus/<uuid>/` | Tous | Détail d'un reçu |
| `GET` | `/api/recus/verifier/<jeton>/` | Public | Vérification du reçu via le jeton du QR code |

Règles principales :

- **Classe pleine** : sans `accepter_liste_attente=true`, la création renvoie
  `409 CLASSE_PLEINE` ; avec l'accord du parent, le dossier passe en
  `LISTE_ATTENTE` avec un `rang_liste_attente`.
- **Pièces obligatoires** : nouvelle inscription = acte de naissance, certificat
  médical, carnet de vaccination, photo ; réinscription = acte de naissance.
- **Paiement** : un paiement en ligne valide le dossier dès que
  `solde_restant == 0` (matricule attribué automatiquement, reçu créé,
  notification envoyée). Le paiement au guichet produit immédiatement le reçu.
- **Réinscription** : recherche par matricule + lien tuteur, blocage si décision
  de fin d'année `REFUSE`, détection de doublon (`DEJA_INSCRIT`), affichage des
  arriérés (`solde_anterieur`) sans blocage du parcours.
- Le webhook est une **simulation de développement** : en production, validez la
  signature de l'opérateur avant de traiter le paiement.

## Authentification et rôles

- **Authentification** : JWT Bearer (`Authorization: Bearer <access>`), access token valable 30 minutes,
  refresh token 7 jours avec rotation (`ROTATE_REFRESH_TOKENS = True`).
- **CORS** : origine autorisée `http://localhost:5173` avec credentials.
- **Rôles** (`Role`) : `PARENT`, `SECRETARIAT`, `CAISSE`, `ADMINISTRATEUR`.
- Le modèle utilisateur (`Utilisateur`) est le modèle d'authentification Django (`AUTH_USER_MODEL = "accounts.Utilisateur"`).
- **Google OAuth2** : endpoints Djoser (`djoser.social.urls`) sous `/account/auth/o/google-oauth2/`.
  Le `GET` construit l'URL d'autorisation et conserve le `state` + `redirect_uri` en session ; le `POST`
  (form-urlencoded) échange le code via social-auth, crée le compte ou l'associe par email, puis génère les JWT.
  La configuration (scopes, pipeline, mapping `first_name → prenom`, `last_name → nom`) est dans
  `config/settings.py` ; le champ `fournisseur_oauth` est renseigné par `apps/accounts/pipeline.py`.

### Workflow d'inscription (`Inscription`)

Statuts : `EN_COURS_SAISIE` → `EN_ATTENTE_PIECES` → `EN_ATTENTE_PAIEMENT` → `VALIDE` / `REFUSE` / `LISTE_ATTENTE`.
Les transitions sont contrôlées (`TRANSITIONS` dans `apps/enrollment/models.py`) et historisées (`HistoriqueStatut`).

## Modèle utilisateur

`Utilisateur` (`apps/accounts/models.py`) : `id (UUID), email, telephone, nom, prenom, role, is_active,
a2fa_active, fournisseur_oauth, created_at, updated_at, is_deleted` (soft delete).

## Administration

L'admin Django est configuré pour `Utilisateur` (voir `apps/accounts/admin.py`).
Les autres applications ne sont pas encore enregistrées dans l'admin.

## Variables d'environnement

| Variable | Requise | Description |
|----------|---------|-------------|
| `SECRET_KEY` | Oui | Clé secrète Django |
| `CODE_SECRET` | Oui | Secret client Google OAuth2 |
| `CLIENT_ID` | Oui | Client ID Google OAuth2 |
| `DATABASE_URL` | Non | URL PostgreSQL (production). À défaut, SQLite local |
| `GOOGLE_REDIRECT_URI` | Non | URI de redirection Google (défaut `http://localhost:8000/account/auth/o/google-oauth2/`) |

## Notes techniques

- **Soft delete** : tous les modèles héritent de `BaseModel` et sont supprimés logiquement (`is_deleted`).
  Le manager par défaut exclut les lignes supprimées ; `all_objects` les inclut.
- **Base de données** : SQLite par défaut (`db.sqlite3`), PostgreSQL via `DATABASE_URL` (config `production`).
- **JWT** : `ACCESS_TOKEN_LIFETIME = 30 min`, `REFRESH_TOKEN_LIFETIME = 7 jours`.
- **Migrations** : présentes pour `accounts, students, academics, enrollment, payments, notifications, faq, audit`.
  La migration `enrollment.0003` ajoute `decision_fin_annee` et `motif_decision`.
- **Médias** : pièces justificatives stockées dans `media/pieces/<numero_dossier>/`
  (`MEDIA_ROOT`), servies par Django en développement.
- **Tests** : logique métier (`apps/*/tests.py`) + API REST
  (`apps/enrollment/tests_api.py`, `apps/payments/tests_api.py`).

```bash
.venv/bin/python manage.py test apps.enrollment.tests
.venv/bin/python manage.py test apps.enrollment.tests_api
.venv/bin/python manage.py test apps.payments.tests
.venv/bin/python manage.py test apps.payments.tests_api
.venv/bin/python manage.py test apps.accounts
```

- **Frontend associé** : `../frontend` (Vite + React + TypeScript).

## Liens utiles

- Frontend associé : `../frontend`
- README général du projet : `../README.md`
