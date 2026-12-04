"""
Tests d'authentification pour l'application ``accounts``.

Couvre :
  - Inscription d'un utilisateur (Djoser, ``POST /account/auth/users/``)
  - Connexion email / mot de passe (SimpleJWT, ``POST /account/auth/jwt/create/``)
  - Connexion Google OAuth2 (échange code -> JWT,
    ``POST /account/auth/o/google-oauth2/``)
  - Accès au profil connecté (``GET /account/auth/users/me/``)

Lancement :
    cd inscription-univ
    .venv/bin/python manage.py test apps.accounts

ou avec pytest (si configuré) :
    .venv/bin/python -m pytest apps/accounts/tests.py
"""

from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework import status
from unittest.mock import patch, MagicMock

Utilisateur = get_user_model()

# URLs de l'API (montées sous /account/ dans config/urls.py)
INSCRIPTION_URL = "/account/auth/users/"
CONNEXION_URL = "/account/auth/jwt/create/"
PROFIL_URL = "/account/auth/users/me/"
GOOGLE_URL = "/account/auth/o/google-oauth2/"


class InscriptionUtilisateurTests(TestCase):
    """Tests d'inscription via Djoser."""

    def test_inscription_reussie(self):
        """Un nouvel utilisateur peut s'inscrire avec email, mdp, nom et prénom."""
        payload = {
            "email": "parent@example.com",
            "password": "Motdepasse123!",
            "re_password": "Motdepasse123!",
            "nom": "Dupont",
            "prenom": "Jean",
        }
        response = self.client.post(INSCRIPTION_URL, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(Utilisateur.objects.filter(email="parent@example.com").exists())

        user = Utilisateur.objects.get(email="parent@example.com")
        self.assertEqual(user.nom, "Dupont")
        self.assertEqual(user.prenom, "Jean")
        self.assertEqual(user.role, "PARENT")
        self.assertTrue(user.check_password("Motdepasse123!"))

    def test_inscription_email_deja_utilise(self):
        """L'inscription avec un email existant doit échouer (400)."""
        Utilisateur.objects.create_user(
            email="existant@example.com",
            password="Motdepasse123!",
            nom="Nom",
            prenom="Prenom",
        )
        payload = {
            "email": "existant@example.com",
            "password": "Motdepasse123!",
            "re_password": "Motdepasse123!",
            "nom": "Dupont",
            "prenom": "Jean",
        }
        response = self.client.post(INSCRIPTION_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_inscription_mots_de_passe_differents(self):
        """Si password et re_password diffèrent, l'inscription est refusée."""
        payload = {
            "email": "diff@example.com",
            "password": "Motdepasse123!",
            "re_password": "AutreMdp123!",
            "nom": "Dupont",
            "prenom": "Jean",
        }
        response = self.client.post(INSCRIPTION_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_inscription_champs_obligatoires_manquants(self):
        """L'absence des champs obligatoires retourne une erreur 400."""
        payload = {"email": "manquant@example.com"}
        response = self.client.post(INSCRIPTION_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ConnexionEmailMotDePasseTests(TestCase):
    """Tests de connexion classique email / mot de passe (SimpleJWT)."""

    def setUp(self):
        self.user = Utilisateur.objects.create_user(
            email="user@example.com",
            password="Motdepasse123!",
            nom="Nom",
            prenom="Prenom",
        )

    def test_connexion_reussie_retourne_tokens(self):
        """Une connexion valide retourne access et refresh tokens."""
        payload = {"email": "user@example.com", "password": "Motdepasse123!"}
        response = self.client.post(CONNEXION_URL, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIn("access", data)
        self.assertIn("refresh", data)

    def test_connexion_mauvais_mot_de_passe(self):
        """Un mauvais mot de passe retourne une erreur 401 (non autorisé)."""
        payload = {"email": "user@example.com", "password": "MauvaisMdp123!"}
        response = self.client.post(CONNEXION_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_connexion_utilisateur_inexistant(self):
        """Un email inconnu retourne une erreur 401 (non autorisé)."""
        payload = {"email": "inconnu@example.com", "password": "Motdepasse123!"}
        response = self.client.post(CONNEXION_URL, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_connexion_champs_manquants(self):
        """L'absence de champs retourne une erreur 400."""
        response = self.client.post(CONNEXION_URL, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ConnexionGoogleOAuth2Tests(TestCase):
    """Tests de connexion via Google OAuth2 (échange code d'autorisation -> JWT).

    Les appels vers les APIs Google (oauth2.googleapis.com et
    www.googleapis.com) sont mockés pour ne pas dépendre du réseau ni de
    vrais identifiants Google.
    """

    @patch("apps.accounts.views.requests.post")
    @patch("apps.accounts.views.requests.get")
    def test_connexion_google_reussie_cree_utilisateur(self, mock_get, mock_post):
        """Un code Google valide crée l'utilisateur et retourne les JWT."""
        # 1. Mock : échange code Google -> access token Google
        mock_post.return_value = MagicMock()
        mock_post.return_value.raise_for_status = MagicMock()
        mock_post.return_value.json.return_value = {
            "access_token": "google-access-token",
        }

        # 2. Mock : récupération du profil Google
        mock_get.return_value = MagicMock()
        mock_get.return_value.raise_for_status = MagicMock()
        mock_get.return_value.json.return_value = {
            "email": "google.user@example.com",
            "given_name": "Alice",
            "family_name": "Martin",
        }

        payload = {
            "code": "code-autorisation-google",
            "state": "etat-oauth",
            "redirect_uri": "http://localhost:5173/auth/google/callback",
        }
        response = self.client.post(GOOGLE_URL, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIn("access", data)
        self.assertIn("refresh", data)
        self.assertIn("user", data)
        self.assertEqual(data["user"]["email"], "google.user@example.com")

        # L'utilisateur a bien été créé en base
        self.assertTrue(
            Utilisateur.objects.filter(email="google.user@example.com").exists()
        )
        user = Utilisateur.objects.get(email="google.user@example.com")
        self.assertEqual(user.prenom, "Alice")
        self.assertEqual(user.nom, "Martin")
        self.assertEqual(user.fournisseur_oauth, "google")

    @patch("apps.accounts.views.requests.post")
    @patch("apps.accounts.views.requests.get")
    def test_connexion_google_utilisateur_existant(self, mock_get, mock_post):
        """Si l'utilisateur existe déjà, pas de doublon en base."""
        Utilisateur.objects.create_user(
            email="google.user@example.com",
            password=None,
            nom="Martin",
            prenom="Alice",
            fournisseur_oauth="google",
        )

        mock_post.return_value = MagicMock()
        mock_post.return_value.raise_for_status = MagicMock()
        mock_post.return_value.json.return_value = {
            "access_token": "google-access-token",
        }

        mock_get.return_value = MagicMock()
        mock_get.return_value.raise_for_status = MagicMock()
        mock_get.return_value.json.return_value = {
            "email": "google.user@example.com",
            "given_name": "Alice",
            "family_name": "Martin",
        }

        payload = {
            "code": "code-autorisation-google",
            "state": "etat-oauth",
            "redirect_uri": "http://localhost:5173/auth/google/callback",
        }
        response = self.client.post(GOOGLE_URL, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            Utilisateur.objects.filter(email="google.user@example.com").count(), 1
        )

    def test_connexion_google_code_manquant(self):
        """L'absence du code d'autorisation retourne une erreur 400."""
        response = self.client.post(GOOGLE_URL, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("detail", response.json())


class ProfilConnecteTests(TestCase):
    """Tests d'accès au profil de l'utilisateur connecté (JWT requis)."""

    def setUp(self):
        self.user = Utilisateur.objects.create_user(
            email="profile@example.com",
            password="Motdepasse123!",
            nom="Nom",
            prenom="Prenom",
        )

    def test_acces_profil_sans_token_refuse(self):
        """Sans token, l'accès au profil est refusé (401)."""
        response = self.client.get(PROFIL_URL, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_acces_profil_avec_token(self):
        """Avec un access token valide, le profil est retourné (200)."""
        connexion = self.client.post(
            CONNEXION_URL,
            {"email": "profile@example.com", "password": "Motdepasse123!"},
            format="json",
        )
        access_token = connexion.json()["access"]

        response = self.client.get(
            PROFIL_URL,
            HTTP_AUTHORIZATION=f"Bearer {access_token}",
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["email"], "profile@example.com")
